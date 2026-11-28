"""Construct a local NF application runtime from a private operator-provisioned binding."""
import json
from pathlib import Path
from uuid import UUID

from novel_factory.application.authorization import Principal
from novel_factory.application.kernel import Kernel
from novel_factory.application.library import LibraryBinding, LibraryWork
from novel_factory.application.mcp_runtime import (
    AuthorDeskBinding,
    CreativeControllerBinding,
    McpRuntime,
    ProjectBinding,
    TaskBinding,
)
from novel_factory.application.workspace_backup import WorkspaceBackupBinding
from novel_factory.infrastructure.database import Database
from novel_factory.infrastructure.objects import ObjectStore


def read_private_config(path, max_bytes=16384):
    from novel_factory.infrastructure.private_files import read_private_bytes

    return json.loads(read_private_bytes(path, max_bytes))


def activity_label(config):
    label = config.get("agent_label")
    if label is not None and (not isinstance(label, str) or not 1 <= len(label.strip()) <= 80 or not label.isprintable()):
        raise ValueError("Invalid author activity label")
    return label.strip() if label else None


def library_binding(config):
    def identifier(value):
        return str(UUID(value))

    required = {"anchor_work_id", "anchor_branch_id", "works"}
    if (not required <= config.keys() or set(config) - required - {"readable_universes", "writable", "agent_label"}
            or type(config.get("writable", False)) is not bool
            or not isinstance(config["works"], list) or len(config["works"]) > 500):
        raise ValueError("Invalid library binding")
    works = []
    scopes = set()
    for entry in config["works"]:
        if set(entry) != {"work_id", "branch_id", "grant_id", "principal_id"}:
            raise ValueError("Invalid library work grant")
        scope = identifier(entry["work_id"]), identifier(entry["branch_id"])
        if scope in scopes:
            raise ValueError("Duplicate library work scope")
        scopes.add(scope)
        principal = Principal(identifier(entry["grant_id"]), identifier(entry["principal_id"]))
        works.append(LibraryWork(*scope, principal))
    return LibraryBinding(
        identifier(config["anchor_work_id"]), identifier(config["anchor_branch_id"]), tuple(works),
        tuple(identifier(item) for item in config.get("readable_universes", [])), config.get("writable", False),
        activity_label(config),
    )


def read_library_bindings(path):
    entries = read_private_config(path, 262144)
    bindings = {}
    for entry in entries:
        actor = Principal(str(UUID(entry["grant_id"])), str(UUID(entry["principal_id"])))
        if actor in bindings:
            raise ValueError("Duplicate library identity")
        bindings[actor] = library_binding(entry["binding"])
    return bindings


def workspace_backup_binding(config):
    required = {"grant_id", "principal_id", "work_id", "branch_id", "root"}
    if not required <= config.keys() or set(config) - required - {"pg_bin", "restore_database_url"}:
        raise ValueError("Invalid workspace backup binding")
    root = Path(config["root"])
    pg_bin = Path(config["pg_bin"]) if config.get("pg_bin") else None
    if not root.is_absolute() or (pg_bin and not pg_bin.is_absolute()):
        raise ValueError("Workspace backup paths must be absolute")
    principal = Principal(str(UUID(config["grant_id"])), str(UUID(config["principal_id"])))
    return WorkspaceBackupBinding(principal, str(UUID(config["work_id"])), str(UUID(config["branch_id"])),
                                  root, pg_bin, config.get("restore_database_url"))


def read_workspace_backup_binding(path):
    return workspace_backup_binding(read_private_config(path))


def runtime_from_config(config, *, pool_size=2):
    required = {"token", "database_url", "object_root", "binding"}
    if set(config) != required or not Path(config["object_root"]).is_absolute():
        raise ValueError("Invalid server configuration")
    binding = config["binding"]
    if set(binding) == {"work_id", "branch_id"}:
        bound = ProjectBinding(**binding)
    elif binding.get("mode") == "author_desk":
        required_keys = {"mode", "work_id", "branch_id"}
        if not required_keys <= binding.keys() or set(binding) - required_keys - {"agent_label", "history_works"}:
            raise ValueError("Invalid author binding")
        work, branch = binding["work_id"], binding["branch_id"]
        historical = library_binding({"anchor_work_id": work, "anchor_branch_id": branch,
                                      "works": binding["history_works"]}).works if "history_works" in binding else ()
        bound = AuthorDeskBinding(work, branch, activity_label(binding), historical)
    elif set(binding) == {"mode", "work_id", "branch_id"} and binding["mode"] == "creative_controller":
        bound = CreativeControllerBinding(binding["work_id"], binding["branch_id"])
    elif binding.get("mode") == "library":
        bound = library_binding({key: value for key, value in binding.items() if key != "mode"})
    elif binding.get("mode") == "workspace_backup":
        bound = workspace_backup_binding({key: value for key, value in binding.items() if key != "mode"})
    elif set(binding) == {"task_id", "generation", "worker_id"} and type(binding["generation"]) is int:
        bound = TaskBinding(**binding)
    else:
        raise ValueError("Invalid binding")
    database = Database(config["database_url"], pool_size=pool_size)
    try:
        kernel = Kernel(database, ObjectStore(config["object_root"]))
        return McpRuntime(kernel, kernel.authenticate(config["token"]), bound)
    except BaseException:
        database.close()
        raise
