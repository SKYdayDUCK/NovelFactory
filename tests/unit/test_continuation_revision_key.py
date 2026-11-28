from types import SimpleNamespace

from novel_factory.application.rolling_production import continuation_key
from novel_factory.application.scene_revision import editorial_blockers


def test_continuation_reuses_only_matching_legacy_planner_and_pins_all_inputs():
    head = {"work_id": "book", "branch_id": "main"}
    cursor = {"run_id": "run", "chapter_count": 8, "last_checkpoint": "checkpoint"}
    old = {"work_head": head, "checkpoint": "checkpoint", "story_completion_ref": "decision", "plan_ref": "plan"}
    kernel = SimpleNamespace(_prior=lambda *args: old)
    def key(checkpoint="checkpoint", decision="decision", plan="plan"):
        return continuation_key(kernel, None, None, head, {**cursor, "last_checkpoint": checkpoint}, decision, plan)

    assert key() == "run:8"
    revised = [key(checkpoint="new"), key(decision="new"), key(plan="new")]
    assert len(set(revised + [key()])) == 4
    assert key(decision="new") == revised[1]
    old.clear()
    assert key() != "run:8"


def test_editorial_reader_blocks_unresolved_hard_conflict_even_if_advisory_severity():
    hard = {"disposition": "OPEN", "category": "HARD_CONSISTENCY",
            "severity": "SUGGESTION", "issue_kind": "HARD_CONFLICT"}
    suggestion = {**hard, "category": "CHARACTER", "issue_kind": "SUGGESTION"}
    assert editorial_blockers([hard, {**hard, "disposition": "RESOLVED"}, suggestion]) == [hard]
