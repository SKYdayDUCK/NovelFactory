"""Register or decide a frozen edition using its original external review."""

import argparse
import json
from pathlib import Path

from novel_factory.application.external_story_completion import MAX_REPORT_BYTES, decide, prepare
from novel_factory.domain.errors import DomainError
from novel_factory.interfaces.bindings import read_private_config, runtime_from_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control-binding", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("prepare", help="Prepare all frozen volumes in their reading order")
    plan.add_argument("--releases", type=Path, required=True, help="JSON array of current release references")
    plan.add_argument("--continuity-ref", type=Path, help="JSON reference to the reviewed series edition for historical volumes")
    plan.add_argument("--world-revision", help="Pin the authoritative world revision when replaying a request")
    plan.add_argument("--output", type=Path, required=True, help="Write the frozen edition assignment to a new JSON file")
    conclude = commands.add_parser("decide", help="Import the original external review output for that assignment")
    conclude.add_argument("--assignment", type=Path, required=True)
    conclude.add_argument("--review", type=Path, required=True, help="UTF-8 JSON or fenced JSON from the review")
    conclude.add_argument("--reviewer", required=True)
    for command in (plan, conclude):
        command.add_argument("--idempotency-key", required=True)
    args = parser.parse_args()
    config = read_private_config(args.control_binding)
    binding = config["binding"]
    if set(binding) != {"work_id", "branch_id"}:
        parser.error("Use a private control binding for the work and branch")
    runtime = runtime_from_config(config)
    kernel, owner = runtime.kernel, runtime.principal
    try:
        if args.command == "prepare":
            with kernel.db.uow(write=False) as repo:
                world = kernel.head(repo, binding["work_id"], binding["branch_id"])
            if args.world_revision:
                world["world_revision_id"] = args.world_revision
            refs = json.loads(args.releases.read_text(encoding="utf-8-sig"))
            continuity_ref = (json.loads(args.continuity_ref.read_text(encoding="utf-8-sig"))
                              if args.continuity_ref else None)
            if args.output.exists():
                parser.error("Choose a new assignment output file")
            assignment = prepare(kernel, owner, world, refs, args.idempotency_key, continuity_ref=continuity_ref)
            with args.output.open("x", encoding="utf-8") as output:
                json.dump(assignment, output, ensure_ascii=False, indent=2)
            print(json.dumps({"assignment_ref": assignment["assignment_ref"], "scenes": len(assignment["edition"]["passages"])}))
        else:
            assignment = json.loads(args.assignment.read_text(encoding="utf-8-sig"))
            world = assignment["edition"]["world_ref"]
            if any(world[key] != value for key, value in binding.items()):
                parser.error("The assignment is outside the control binding")
            with args.review.open("rb") as stream:
                report = stream.read(MAX_REPORT_BYTES + 1)
            print(json.dumps(decide(kernel, owner, world, assignment["assignment_ref"], report,
                                    args.reviewer, args.idempotency_key)))
    except DomainError as error:
        parser.exit(2, f"{error.code}: {error.safe_message}\n")
    finally:
        kernel.db.close()


if __name__ == "__main__":
    main()
