"""The author desk opens only the formal artifact named by a visible log event."""

import json

import pytest
from editorial_helpers import approve_binding, binding_for
from test_release import accept_draft, release_request, setup_batch, write_scene

from novel_factory.application.external_story_completion import decide, prepare
from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.mcp_runtime import AuthorDeskBinding, McpRuntime
from novel_factory.application.release import ReleaseService
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.domain.errors import DomainError
from novel_factory.domain.reconciliation import span_for
from novel_factory.fixtures import load_fixture, point, run_command

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def _desk(kernel, owner, world, *, planes=("PLAN", "WORLD", "BELIEF"), plan_read=True, actor_id=None):
    work, branch = world["work_id"], world["branch_id"]
    principal = kernel.issue_grant(
        owner,
        work,
        role_id="human_editor",
        actor_id=actor_id,
        branch_ids=[branch],
        capabilities=["READ", "PLAN_READ"] if plan_read else ["READ"],
        planes=list(planes),
        max_story_time=FULL_STORY,
    )["principal"]
    return WorldDraftService(kernel, principal, work, branch)


def test_channel_publication_preserves_exact_text_and_separate_receipts(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = setup_batch(kernel)
    owner, world = fixture["principal"], fixture["world_ref"]
    texts = ["只发布这一场。", "另一个渠道之后再排这场。"]
    accepted = [accept_draft(kernel, fixture, write_scene(kernel, fixture, index, text))
                for index, text in enumerate(texts)]
    binding = binding_for(fixture, accepted)
    approval = approve_binding(kernel, fixture, binding)
    release = ReleaseService(kernel).freeze(
        owner, release_request(fixture, binding, approval["approval_ref"]), "channel-release"
    )
    editor = kernel.issue_grant(owner, world["work_id"], role_id="human_editor", branch_ids=[world["branch_id"]],
                               capabilities=["READ", "PLAN_READ", "ARTIFACT_WRITE"], planes=["PLAN", "WORLD"],
                               max_story_time=FULL_STORY)["principal"]
    runtime = McpRuntime(kernel, editor, AuthorDeskBinding(world["work_id"], world["branch_id"]))

    def invoke(action, args):
        return invoke_bound_tool(runtime, "nf_world_draft_publication_" + action, args)

    schedule = {"channel": "甲站", "unit": "第41章", "planned_at": "2026-11-28T20:00:00+08:00",
                "release_ref": release["release_ref"], "scene_indices": [0],
                "expected_epoch": 0, "idempotency_key": "channel-first"}
    first = invoke("schedule", schedule)
    assert invoke("schedule", schedule) == first
    second = invoke("schedule", {**schedule, "channel": "乙站", "idempotency_key": "channel-second"})
    assert first["entry_id"] != second["entry_id"]
    exact = {key: first[key] for key in ("entry_id", "revision_ref")}
    output = invoke("export", {**exact, "format": "TXT"})
    assert output["text"] == texts[0]
    receipt = {**exact, "expected_epoch": 1, "external_id": "ext-41", "published_at": "2026-11-27T19:00:00+08:00",
               "evidence": "人工核对：站点编辑后台显示第41章已发布。", "format": "TXT", "idempotency_key": "channel-report"}
    with pytest.raises(DomainError) as mismatch:
        invoke("record", {**receipt, "export_sha256": "0" * 64})
    assert mismatch.value.code == "PUBLICATION_VERSION_CONFLICT"
    reported = invoke("record", {**receipt, "export_sha256": output["sha256"]})
    assert reported["status"] == "REPORTED" and reported["prior_ref"] == first["revision_ref"]
    assert invoke("read", exact)["status"] == "SCHEDULED"
    status = {item["channel"]: item["status"] for item in invoke("list", {})["entries"]}
    assert status == {"甲站": "REPORTED", "乙站": "SCHEDULED"}


def test_author_reads_exact_formal_passages_and_a_bounded_release_directory(kernel_env, monkeypatch):
    kernel = kernel_env["kernel"]
    fixture = setup_batch(kernel)
    owner, world = fixture["principal"], fixture["world_ref"]
    texts = ["廊下𠮷字旁的灯亮了。哈哈哈哈。", "雨声从南岸传来。"]
    accepted = [
        accept_draft(kernel, fixture, write_scene(kernel, fixture, index, text))
        for index, text in enumerate(texts)
    ]
    binding = binding_for(fixture, accepted)
    approval = approve_binding(kernel, fixture, binding)
    release = ReleaseService(kernel).freeze(
        owner, release_request(fixture, binding, approval["approval_ref"]), "author-history-release"
    )
    desk = _desk(kernel, owner, world)
    entries = desk.history()["entries"]
    draft_event, accepted_event, release_event = (
        next(entry for entry in entries if entry.get("revision_ref") == ref)
        for ref in (accepted[0]["draft_ref"], accepted[0]["acceptance_ref"], release["release_ref"])
    )
    assert all(entry["can_read_evidence"] for entry in (draft_event, accepted_event, release_event))
    for topic, kind in {
        "release.batch_planned": "WRITING_BATCH",
        "narrative.scene_planned": "SCENE_PLAN",
        "narrative.assertions_extracted": "ASSERTION_EXTRACTION",
        "narrative.reconciled": "RECONCILIATION_REPORT",
        "editorial.review_submitted": "REVIEW_REPORT",
        "editorial.session_started": "EDITORIAL_SESSION",
        "editorial.decision_recorded": "EDITORIAL_DECISION",
        "editorial.approved": "EDITORIAL_APPROVAL",
    }.items():
        event = next(entry for entry in entries if entry["topic"] == topic)
        assert desk.evidence(event["event_id"])["kind"] == kind
    reconciliation = next(entry for entry in entries if entry["topic"] == "narrative.reconciled")
    assert reconciliation["status"] == "CLEAR"
    extracted = next(entry for entry in entries if entry["topic"] == "narrative.assertions_extracted")
    page = desk.evidence(extracted["event_id"], offset=0, limit=1)["content"]
    assert page["total_items"] == 1 and len(page["items"]) == 1 and page["next_offset"] is None
    limited = _desk(kernel, owner, world, planes=("PLAN", "WORLD"))
    limited_entry = next(entry for entry in limited.history()["entries"] if entry["event_id"] == reconciliation["event_id"])
    assert "status" not in limited_entry and "can_read_evidence" not in limited_entry
    with pytest.raises(DomainError) as denied:
        limited.evidence(reconciliation["event_id"])
    assert denied.value.code == "VIEW_DENIED"
    formal_review = next(entry for entry in entries if entry["topic"] == "editorial.review_submitted")
    assert desk.evidence(formal_review["event_id"])["content"]["outcome"] == "PASS"
    structural = next(entry for entry in entries if entry.get("revision_ref") == approval["edit_decision_refs"][0])
    options = desk.evidence(structural["event_id"], offset=2, limit=1)["content"]
    assert options["items"][0]["section"] == "considered_options"
    assert options["next_offset"] == 3 and options["items"][0]["record"]["reason"]
    approval_event = next(entry for entry in entries if entry.get("revision_ref") == approval["approval_ref"])
    approved = desk.evidence(approval_event["event_id"])["content"]
    assert approved["disposition"] == "ACCEPTED" and len(approved["subject_sha256"]) == 64
    assert approved["recorded_at"] and approved["scene_count"] == 2
    with pytest.raises(DomainError) as denied:
        limited.evidence(formal_review["event_id"])
    assert denied.value.code == "VIEW_DENIED"

    draft = desk.evidence(draft_event["event_id"], offset=2, limit=2)
    assert draft["kind"] == "NARRATIVE_DRAFT" and draft["artifact_ref"] == accepted[0]["draft_ref"]
    assert draft["content"]["text"] == "𠮷字"
    assert draft["content"]["span"] == span_for(texts[0], 2, 4)
    assert draft["content"]["next_offset"] == 4
    adopted = desk.evidence(accepted_event["event_id"])
    assert adopted["kind"] == "NARRATIVE_ACCEPTANCE"
    assert adopted["content"]["text"] == texts[0]
    assert adopted["content"]["reconciliation_ref"] == accepted[0]["reconciliation_ref"]

    read_bytes = kernel.objects.read
    object_reads = []

    def track_read(digest):
        object_reads.append(digest)
        return read_bytes(digest)

    monkeypatch.setattr(kernel.objects, "read", track_read)
    event_id = release_event["event_id"]
    directory = desk.evidence(event_id, limit=1)["content"]
    assert directory["total_scenes"] == 2 and directory["next_offset"] == 1
    assert directory["manifest_ref"] == release["manifest_ref"]
    assert directory["delivery_status"] == "INTERNAL_ONLY"
    assert "text" not in directory and not object_reads
    item = desk.evidence(event_id, offset=1, limit=1)["content"]["scenes"][0]
    assert item["scene_index"] == 1 and item["acceptance_ref"] == accepted[1]["acceptance_ref"]
    assert not object_reads
    scene = desk.evidence(event_id, scene_index=item["scene_index"], offset=1, limit=3)["content"]
    assert scene["text"] == texts[1][1:4] and scene["span"] == span_for(texts[1], 1, 4)
    assert object_reads == [item["text_ref"]["sha256"]]
    with pytest.raises(DomainError) as bad_scene:
        desk.evidence(event_id, scene_index=directory["total_scenes"])
    assert bad_scene.value.code == "INVALID_ARGUMENT"

    fork = kernel.fork(owner, world, "CANDIDATE", "author-evidence-fork")
    other = load_fixture(kernel, "white_bridge")
    for restricted in (
        _desk(kernel, owner, world, planes=("PLAN",)),
        _desk(kernel, owner, world, plan_read=False),
        _desk(kernel, owner, world, actor_id=fixture["ids"]["protagonist"]),
        _desk(kernel, owner, fork),
        _desk(kernel, other["principal"], other["world_ref"]),
    ):
        assert not any(entry["event_id"] == event_id and entry.get("can_read_evidence")
                       for entry in restricted.history()["entries"])
        with pytest.raises(DomainError) as denied:
            restricted.evidence(event_id)
        assert denied.value.code == "VIEW_DENIED"
    with pytest.raises(DomainError) as ref_is_not_an_event:
        desk.evidence(release["release_ref"]["artifact_revision_id"])
    assert ref_is_not_an_event.value.code == "VIEW_DENIED"

    assignment = prepare(kernel, owner, world, [release["release_ref"]], "completion-assignment")
    report = {
        "assignment_id": assignment["assignment_id"], "edition_sha256": assignment["edition_sha256"],
        "advice": {"decision": "COMPLETE", "reason": "The two frozen passages fulfill the fixture's ending.",
                   "unfulfilled_commitments": []},
        "readings": [{"scene_id": item["scene_id"], "text_sha256": item["text_ref"]["sha256"], "quote": text}
                     for item, text in zip(assignment["edition"]["passages"], texts, strict=True)],
    }
    invalid = {**report, "readings": [{**report["readings"][0], "quote": "哈哈哈"}, report["readings"][1]]}
    with pytest.raises(DomainError) as fabricated:
        decide(kernel, owner, world, assignment["assignment_ref"], json.dumps(invalid).encode(),
               "Test reader", "completion-bad")
    assert fabricated.value.code == "INVALID_EVIDENCE"
    original = json.dumps(report, ensure_ascii=False).encode("utf-8")
    completed = decide(kernel, owner, world, assignment["assignment_ref"], original, "Test reader", "completion-decision")
    assert decide(kernel, owner, world, assignment["assignment_ref"], original, "Test reader", "completion-decision") == completed
    outcome = next(entry for entry in desk.history()["entries"] if entry.get("revision_ref") == completed["decision_ref"])
    summary = desk.evidence(outcome["event_id"], limit=1)["content"]
    assert summary["advice"]["decision"] == "COMPLETE" and summary["next_offset"] == 1
    assert summary["items"][0]["quote"] == texts[0]
    assert read_bytes(summary["stdout_ref"]["sha256"]) == original
    raw = desk.evidence(outcome["event_id"], view="original_review", limit=100)["content"]
    assert raw["text"] == original.decode("utf-8")[:100] and raw["next_offset"] == 100
    run_command(kernel, owner, world, "DESTROY_ITEM", {"item_id": fixture["ids"]["sword"], "at": point(90)})
    assert decide(kernel, owner, world, assignment["assignment_ref"], original, "Test reader", "completion-decision") == completed
    with pytest.raises(DomainError) as stale:
        decide(kernel, owner, world, assignment["assignment_ref"], original, "Test reader", "completion-stale")
    assert stale.value.code == "HEAD_CONFLICT"
