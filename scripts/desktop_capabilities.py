"""Build and check the versioned desktop-to-MCP capability map."""

import re

from novel_factory.application.tool_catalog import (
    AUTHOR_DRAFT_OPERATIONS, LIBRARY_OPERATIONS, PROJECT_HTTP_TOOLS, WORKSPACE_BACKUP_OPERATIONS, _TOOLS,
)
from novel_factory.domain.canonical import fingerprint


BRANCH = "/api/v1/works/{work_id}/branches/{branch_id}"
HTTP_ACTIONS = {
    f"{BRANCH}/{namespace}-draft/{{action}}": {
        tool.removeprefix(f"nf_{namespace}_draft_"): tool for tool in AUTHOR_DRAFT_OPERATIONS
        if tool.startswith(f"nf_{namespace}_draft_")
    }
    for namespace in ("world", "scene")
} | {
    f"{BRANCH}/production/{{action}}": PROJECT_HTTP_TOOLS,
    "/api/v1/library/{action}": {tool.removeprefix("nf_library_"): tool for tool in LIBRARY_OPERATIONS},
    "/api/v1/workspace-backup/{action}": {
        tool.removeprefix("nf_workspace_backup_"): tool for tool in WORKSPACE_BACKUP_OPERATIONS
    },
}

_TABLE = re.compile(r'\b(serviceRoutes|operatorRoutes)\[\]\s*=\s*\{(.*?)\n\s*\};', re.S)
_ENTRY = re.compile(r'\{\s*"([\w.]+)"\s*,\s*L"([/\w-]+)"\s*\}')
_UI_OPERATION = re.compile(r'[\'"]((?:world|scene|library|production|backup)\.[\w_]+)[\'"]')
_LIBRARY_CALL = re.compile(r'\b(?:api|writeSettingImpact)\(\s*[\'"](\w+)[\'"]')
_LIBRARY_ALIASES = re.compile(r'const aliases\s*=\s*\{([^}]+)\};')


def desktop_manifest(root, registered_http_paths):
    native_file = root / "desktop/src/webview_main.cpp"
    source = native_file.read_text(encoding="utf-8")
    tables = dict(_TABLE.findall(source))
    if set(tables) != {"serviceRoutes", "operatorRoutes"}:
        raise ValueError("Desktop service and operator route tables must both be checked")
    if set(HTTP_ACTIONS) - registered_http_paths:
        raise ValueError("A workspace action route is missing from the HTTP server")
    operations = {}
    for table, body in tables.items():
        if _ENTRY.sub("", body).strip(" \t\n\r,"):
            raise ValueError(f"Unrecognized entry in the native {table} table")
        for operation, path in _ENTRY.findall(body):
            if operation in operations:
                raise ValueError(f"Duplicate desktop operation: {operation}")
            endpoint = path if path.startswith("/api/v1/") else BRANCH + path
            namespace, action = endpoint.rsplit("/", 1)
            tool = HTTP_ACTIONS.get(namespace + "/{action}", {}).get(action)
            if tool not in _TOOLS:
                raise ValueError(f"Missing MCP contract for {operation} ({endpoint})")
            scope = ("library" if namespace.endswith("/library") else
                     "workspace_backup" if namespace.endswith("/workspace-backup") else
                     "project" if namespace.endswith("/production") else "author_desk")
            operations[operation] = {"http": endpoint, "mcp": tool, "binding": scope,
                                     "credential": "operator" if table == "operatorRoutes" else "session",
                                     "input_schema_sha256": fingerprint(_TOOLS[tool][1])}
    ui_calls = set()
    for source_path in (root / "desktop/ui").glob("*.js"):
        ui_calls.update(_UI_OPERATION.findall(source_path.read_text(encoding="utf-8")))
    missing = ui_calls - operations.keys() - {"library.html"}
    if missing:
        raise ValueError("Desktop UI calls missing from the bridge: " + ", ".join(sorted(missing)))
    library = (root / "src/novel_factory/interfaces/library.html").read_text(encoding="utf-8")
    alias_table = _LIBRARY_ALIASES.search(library)
    aliases = dict(re.findall(r'(\w+)\s*:\s*"(\w+)"', alias_table[1])) if alias_table else {}
    for action in set(_LIBRARY_CALL.findall(library)):
        operation = "library." + aliases.get(action, action)
        if operations.get(operation, {}).get("http") != f"/api/v1/library/{action}":
            raise ValueError(f"The bundled library page cannot send {action} through the desktop bridge")
    if ('candidate.authorPath(L"/world-draft/read")' not in source
            or operations.get("world.read", {}).get("mcp") != "nf_world_draft_read"):
        raise ValueError("The desktop connection must use the scoped author desk read")
    return {"schema_version": 1, "operations": dict(sorted(operations.items())),
            "session_operations": {"connect": "world.read"}}
