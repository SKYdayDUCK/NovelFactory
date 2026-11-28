"""Stage a versioned author manuscript in its assigned writer task."""

import argparse
import json
from pathlib import Path

from novel_factory.application.mcp_runtime import TaskBinding
from novel_factory.application.narrative import NarrativeService
from novel_factory.domain.errors import DomainError
from novel_factory.interfaces.bindings import read_private_config, runtime_from_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", required=True, type=Path)
    parser.add_argument("--request", required=True, type=Path)
    args = parser.parse_args()
    required = {"scene_ref", "author_draft_ref", "idempotency_key"}
    optional = {"prior_draft_ref", "handoff_refs", "declared_important_deltas"}
    try:
        request = json.loads(args.request.read_text(encoding="utf-8"))
        if not isinstance(request, dict) or not required <= request.keys() <= required | optional:
            raise ValueError("Invalid staging request")
        runtime = runtime_from_config(read_private_config(args.binding))
        try:
            binding = runtime.binding
            if not isinstance(binding, TaskBinding):
                raise ValueError("A writer task binding is required")
            ref = NarrativeService(runtime.kernel).store_author_draft(
                runtime.principal, binding.task_id, binding.generation, **request,
            )
            print(json.dumps({"draft_ref": ref}))
        finally:
            runtime.kernel.db.close()
    except DomainError as error:
        parser.exit(2, error.code + "\n")
    except (OSError, ValueError, TypeError):
        parser.exit(2, "Check the private task binding and staging request.\n")


if __name__ == "__main__":
    main()
