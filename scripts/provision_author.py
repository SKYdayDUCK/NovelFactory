"""Issue one branch-bound author or editor binding from a private control binding."""

import argparse
import json
import os
from pathlib import Path

from novel_factory.application.kernel import Kernel
from novel_factory.application.world_drafts import FULL_STORY
from novel_factory.infrastructure.database import Database
from novel_factory.infrastructure.objects import ObjectStore
from novel_factory.infrastructure.private_files import create_private_file
from novel_factory.interfaces.bindings import read_private_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--admin-binding", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--role", choices=("author_agent", "human_editor"), required=True)
    parser.add_argument("--agent-label", help="Operator-assigned label for an authoring or editorial Agent")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--world", action="store_true", help="Include full-branch WORLD and graph access")
    parser.add_argument("--belief", action="store_true", help="Include character belief timeline access")
    args = parser.parse_args()
    label = args.agent_label
    if label is not None and (not label.isprintable() or not 1 <= len(label.strip()) <= 80):
        parser.error("--agent-label requires 1 to 80 printable characters")
    config = read_private_config(args.admin_binding)
    binding = config["binding"]
    if set(binding) != {"work_id", "branch_id"}:
        parser.error("Use a private control binding for the intended work and branch")
    work, branch = binding["work_id"], binding["branch_id"]
    planes, capabilities = ["PLAN"], ["READ", "PLAN_READ"]
    if args.world:
        planes.append("WORLD")
        capabilities.append("GRAPH_READ")
    if args.belief:
        planes.append("BELIEF")
    if args.write:
        capabilities.append("ARTIFACT_WRITE")
    database = Database(config["database_url"])
    try:
        kernel = Kernel(database, ObjectStore(config["object_root"]))
        admin = kernel.authenticate(config["token"])
        fd = create_private_file(args.output)
        issued = None
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                issued = kernel.issue_grant(admin, work, role_id=args.role, branch_ids=[branch],
                                            planes=planes, capabilities=capabilities, max_story_time=FULL_STORY)
                desk_binding = {"mode": "author_desk", **binding}
                if label is not None:
                    desk_binding["agent_label"] = label.strip()
                json.dump({**config, "binding": desk_binding, "token": issued["token"]}, stream)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            if issued:
                kernel.revoke_grant(admin, issued["principal"].grant_id)
            args.output.unlink(missing_ok=True)
            raise
        print(json.dumps({"grant_id": issued["principal"].grant_id, "role": args.role,
                          "work_id": work, "branch_id": branch, "binding_path": str(args.output.resolve())}))
    finally:
        database.close()


if __name__ == "__main__":
    main()
