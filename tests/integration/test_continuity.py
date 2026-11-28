"""P4-01 real release/approval/Retcon integration; prose is TEST_FIXTURE only."""
import asyncio
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from uuid import uuid4

import pytest
from editorial_helpers import approve_binding, binding_for
from fastapi.testclient import TestClient
from test_history_repair import _reviewed_gift_repair
from test_p5_mcp import config as mcp_config, exercise as mcp_session
from test_release import accept_draft, release_request, setup_batch, write_scene

from novel_factory.application.continuity import ContinuityService
from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.external_story_completion import decide, prepare
from novel_factory.application.library import LibraryBinding, LibraryWork
from novel_factory.application.mcp_runtime import AuthorDeskBinding, McpRuntime, ProjectBinding
from novel_factory.application.release import ReleaseService
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.domain.canonical import fingerprint
from novel_factory.domain.editorial import text_span
from novel_factory.domain.errors import DomainError
from novel_factory.fixtures import point, run_command
from novel_factory.interfaces.http import create_app

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def uid():
    return str(uuid4())


def volume(k, fixture=None):
    f = setup_batch(k, fixture=fixture)
    accepted = [accept_draft(k, f, write_scene(k, f, i, text)) for i, text in
                enumerate(["北窗的雨声很轻。", "南岸的水声很远。"])]
    binding = binding_for(f, accepted)
    proof = approve_binding(k, f, binding)
    request = release_request(f, binding, proof["approval_ref"])
    frozen = ReleaseService(k).freeze(f["principal"], request, "volume:" + uid())
    return f, frozen, request


def reviewer(k, f, *, branch_ids=None):
    return k.issue_grant(f["principal"], f["world_ref"]["work_id"], role_id="volume_director",
        branch_ids=branch_ids, capabilities=["READ", "ARTIFACT_WRITE", "APPROVE", "PLAN_READ"],
        planes=["WORLD", "PLAN"], max_story_time=point(1000))["principal"]


@pytest.fixture(scope="module")
def book(kernel_env):
    k = kernel_env["kernel"]
    f, first, first_request = volume(k)
    _, second, _ = volume(k, f)
    return {"kernel": k, "f": f, "first": first, "second": second,
            "first_request": first_request, "reviewer": reviewer(k, f)}


def entry(f, release, ordinal, *, prior=None, kind="CHARACTER_GROWTH"):
    original = "北窗的雨声很轻。"
    return {"entry_id": uid(), "thread_id": prior["thread_id"] if prior else uid(),
        "volume_ordinal": ordinal, "kind": kind, "plane": "LITERARY", "status": "DEVELOPING",
        "entity_ids": [f["ids"]["protagonist"]], "story_interval": {"start": point(1), "end": point(1, 1), "bounds": "[)"},
        "interpretation": "工程夹具：人物观察的距离可能变化；这不是心理事实或文学质量判断。",
        "epistemic_status": "LITERARY_INTERPRETATION", "source_events": [],
        "source_texts": [{"release_ref": release["release_ref"],
            "text_ref": release["manifest"]["ordered_artifacts"][0]["artifact_ref"], "span": text_span(original, 0, len(original))}],
        "supersedes_entry_ids": [prior["entry_id"]] if prior else [], "planned_payoff_at": None}


def request(f, releases, entries=(), *, series_id=None, prior=None, operation="APPEND", reason=None):
    return {"schema_version": "2.3", "series_id": series_id or uid(), "operation": operation,
        "world_ref": f["world_ref"], "expected_prior_ref": prior,
        "ordered_release_refs": [r["release_ref"] for r in releases], "entries": list(entries),
        "revision_reason": reason, "idempotency_key": "prepare:" + uid()}


def qualify(service, p, reviewer_id, wid, body, *, acknowledge=None, attach_original=False):
    candidate = service.prepare(p, body)
    delivered = service.read_candidate(reviewer_id, wid, candidate, "read:" + uid())
    affected = [v["ordinal"] for v in delivered["candidate"]["impact"]["affected_volumes"]]
    review_payload = {"schema_version": "2.3", "candidate_ref": candidate,
        "reading_ref": delivered["reading_ref"], "decision": "APPROVED",
        "reason": "独立身份的确定性审核夹具；原文实际交付，未宣称文学评价。",
        "acknowledged_affected_ordinals": affected if acknowledge is None else acknowledge,
        "idempotency_key": "review:" + uid()}
    if attach_original:
        report = {"candidate_sha256": candidate["sha256"], "verdict": "PASS", "reason": review_payload["reason"],
                  "readings": [{"text_sha256": item["text_ref"]["sha256"], "quote": item["text"]}
                               for item in delivered["original_texts"]]}
        wrong = service.kernel.put_artifact(reviewer_id, wid, json.dumps(
            {**report, "candidate_sha256": "0" * 64}).encode("utf-8"), "EVIDENCE")
        with pytest.raises(DomainError) as stale_original:
            service.review(reviewer_id, wid, {**review_payload, "original_review_ref": wrong})
        assert stale_original.value.code == "INVALID_EVIDENCE"
        wrong_reason = service.kernel.put_artifact(reviewer_id, wid, json.dumps(
            {**report, "reason": "A different opinion."}).encode("utf-8"), "EVIDENCE")
        with pytest.raises(DomainError) as wrong_opinion:
            service.review(reviewer_id, wid, {**review_payload, "original_review_ref": wrong_reason})
        assert wrong_opinion.value.code == "INVALID_EVIDENCE"
        review_payload["original_review_ref"] = service.kernel.put_artifact(
            reviewer_id, wid, json.dumps(report, ensure_ascii=False).encode("utf-8"), "EVIDENCE")
    approved = service.review(reviewer_id, wid, review_payload)
    publish = {"schema_version": "2.3", "candidate_ref": candidate, "review_ref": approved,
               "idempotency_key": "publish:" + uid()}
    return publish, delivered, review_payload


def completion_report(kernel, assignment):
    report = {
        "assignment_id": assignment["assignment_id"],
        "edition_sha256": assignment["edition_sha256"],
        "advice": {"decision": "COMPLETE", "reason": "Deterministic reading fixture.", "unfulfilled_commitments": []},
        "readings": [
            {"scene_id": passage["scene_id"], "text_sha256": passage["text_ref"]["sha256"],
             "quote": kernel.objects.read(passage["text_ref"]["sha256"]).decode("utf-8")}
            for passage in assignment["edition"]["passages"]
        ],
    }
    return json.dumps(report, ensure_ascii=False).encode("utf-8")


def test_completion_http_and_mcp_share_exact_receipts_and_original_bytes(kernel_env, monkeypatch, tmp_path):
    k = kernel_env["kernel"]
    f, frozen, _ = volume(k)
    world = f["world_ref"]
    work, branch = world["work_id"], world["branch_id"]
    control = k.issue_grant(f["principal"], work, role_id="control_operator", branch_ids=[branch],
        capabilities=["ADMIN", "READ", "APPROVE", "PLAN_READ"], planes=["PLAN", "WORLD", "BELIEF"], max_story_time=FULL_STORY)
    editor = k.issue_grant(f["principal"], work, role_id="human_editor", branch_ids=[branch],
        capabilities=["READ", "APPROVE", "PLAN_READ"], planes=["PLAN", "WORLD", "BELIEF"], max_story_time=FULL_STORY)
    binding = ProjectBinding(work, branch)
    runtime = McpRuntime(k, control["principal"], binding)
    editor_runtime = McpRuntime(k, editor["principal"], binding)
    assert "nf_project_completion_prepare" not in editor_runtime.available_tools()
    assert {"nf_project_completion_prepare", "nf_project_completion_decide"} <= set(runtime.available_tools())
    base = f"/api/v1/works/{work}/branches/{branch}"
    headers = {"Authorization": "Bearer " + control["token"]}
    editor_headers = {"Authorization": "Bearer " + editor["token"]}
    prepare_args = {"world_ref": world, "release_refs": [frozen["release_ref"]], "idempotency_key": uid()}
    with TestClient(create_app(k)) as api:
        assert api.post(base + "/production/completion_prepare", json=prepare_args, headers=editor_headers).status_code == 403
        other_scope = {**prepare_args, "world_ref": {**world, "branch_id": uid()}}
        assert api.post(base + "/production/completion_prepare", json=other_scope, headers=headers).status_code == 403
        with pytest.raises(DomainError) as outside:
            invoke_bound_tool(runtime, "nf_project_completion_prepare", other_scope)
        assert outside.value.code == "VIEW_DENIED"
        assigned = api.post(base + "/production/completion_prepare", json=prepare_args, headers=headers)
        assert assigned.status_code == 200, assigned.json()
        assignment = assigned.json()
        assert invoke_bound_tool(runtime, "nf_project_completion_prepare", prepare_args) == assignment
        summary = api.post(base + "/production/completion_prepare", json={**prepare_args, "summary_only": True}, headers=headers)
        assert summary.status_code == 200
        assert summary.json()["assignment_ref"] == assignment["assignment_ref"] and summary.json()["scene_count"] == 2

        monkeypatch.setattr("novel_factory.application.author_manuscripts.ASSIGNMENT_PAGE_BYTES", 1000)
        evidence_args = {"event_id": assignment["event_id"], "view": "assignment_manifest"}
        desk_runtime = McpRuntime(k, editor["principal"], AuthorDeskBinding(work, branch))
        first = api.post(base + "/world-draft/evidence", json=evidence_args, headers=editor_headers).json()
        assert first == invoke_bound_tool(desk_runtime, "nf_world_draft_evidence", evidence_args)
        assert first["content"]["next_offset"] == 1
        edition = deepcopy(first["content"]["manifest"]["edition"])
        offset = first["content"]["next_offset"]
        while offset is not None:
            page = api.post(base + "/world-draft/evidence", json={**evidence_args, "offset": offset}, headers=editor_headers).json()["content"]
            for key in ("passages", "commitments"):
                edition[key].extend(page["manifest"]["edition"][key])
            offset = page["next_offset"]
        assert edition == assignment["edition"] and fingerprint(edition) == assignment["edition_sha256"]

        raw = b"\xef\xbb\xbf```json\r\n" + completion_report(k, assignment) + b"\r\n```\r\n" + b" " * 280000
        decide_args = {"world_ref": world, "assignment_ref": assignment["assignment_ref"], "reviewer": "独立评审测试",
                       "report_base64": b64encode(raw).decode("ascii"), "idempotency_key": uid()}
        broken = {**decide_args, "report_base64": "????"}
        response = api.post(base + "/production/completion_decide", json=broken, headers=headers)
        assert response.status_code == 422
        with pytest.raises(DomainError) as invalid:
            invoke_bound_tool(runtime, "nf_project_completion_decide", broken)
        assert invalid.value.code == "INVALID_ARGUMENT"
        unfenced = b64encode(b"```json " + b" " * 300000 + b"{").decode("ascii")
        assert api.post(base + "/production/completion_decide", json={**decide_args, "report_base64": unfenced},
                        headers=headers).status_code == 422
        assert api.post(base + "/production/completion_decide", json=decide_args, headers=editor_headers).status_code == 403
        async def apply_report(session):
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert {"nf_project_completion_prepare", "nf_project_completion_decide"} <= names
            replay = await session.call_tool("nf_project_completion_prepare", prepare_args)
            assert not replay.isError and replay.structuredContent == assignment
            result = await session.call_tool("nf_project_completion_decide", decide_args)
            assert not result.isError
            return result.structuredContent

        params = mcp_config(tmp_path / "project.json", kernel_env, control["token"], {"work_id": work, "branch_id": branch})
        decision = asyncio.run(mcp_session(params, apply_report))
        assert api.post(base + "/production/completion_decide", json=decide_args, headers=headers).json() == decision

        desk = WorldDraftService(k, editor["principal"], work, branch)
        assigned_event, = desk.history(topic="story.external_completion.assigned")["entries"]
        decided_event, = desk.history(topic="story.external_completion.decided")["entries"]
        assert assigned_event["revision_ref"] == assignment["assignment_ref"]
        assert decided_event["revision_ref"] == decision["decision_ref"]
        proof = desk.evidence(event_id=decided_event["event_id"])["content"]
        assert k.objects.read(proof["stdout_sha256"]) == raw


def test_retired_frozen_text_remains_evidence_for_the_unchanged_entry(kernel_env, monkeypatch):
    k = kernel_env["kernel"]
    history = _reviewed_gift_repair(k)
    f, retired, _ = volume(k, history)
    p, old = f["principal"], history["old"]
    wid = old["work_id"]
    s = ContinuityService(k)
    _, previous_second, _ = volume(k, f)
    inherited = entry(f, retired, 2)
    initial = request(f, [retired, previous_second], [inherited])
    publication, _, _ = qualify(s, p, reviewer(k, f), wid, initial)
    selected = s.publish(p, wid, publication)
    current = k.promote(p, old, history["repair"]["world_ref"], "retire:" + uid())
    latest, first, _ = volume(k, {**f, "world_ref": current})
    _, second, _ = volume(k, latest)
    editor = reviewer(k, latest, branch_ids=[old["branch_id"], current["branch_id"]])
    edition = request(latest, [first, second], [inherited], series_id=initial["series_id"],
                      prior=selected["snapshot_ref"], operation="REVISE", reason="首卷采用新版，保留旧条目的原文出处。")
    publication, _, _ = qualify(s, p, editor, wid, edition)
    revised = s.publish(p, wid, publication)
    _, next_volume, _ = volume(k, latest)
    appended = request(latest, [first, second, next_volume], [inherited], series_id=initial["series_id"],
                       prior=revised["snapshot_ref"])
    invented = {**inherited, "entry_id": uid(), "thread_id": uid()}
    with pytest.raises(DomainError) as new_use:
        s.prepare(p, {**appended, "entries": [inherited, invented]})
    assert new_use.value.code == "INVALID_EVIDENCE"
    publication, delivery, _ = qualify(s, p, editor, wid, appended)
    historical = [item for item in delivery["original_texts"] if item["edition_role"] == "HISTORICAL_EDITION"]
    assert len(historical) == 2
    assert all(item["release_ref"] == retired["release_ref"] and item["volume_ordinal"] == 1 for item in historical)
    snapshot = s.publish(p, wid, publication)["snapshot_ref"]
    assert s.inspect(p, wid, snapshot)["snapshot"]["request"]["entries"] == [inherited]
    current_only = reviewer(k, latest, branch_ids=[current["branch_id"]])
    with pytest.raises(DomainError) as retired_origin:
        s.inspect(current_only, wid, snapshot)
    assert retired_origin.value.code == "VIEW_DENIED"
    refs = appended["ordered_release_refs"]
    prepare_key, decide_key = uid(), uid()
    assignment = prepare(k, p, current, refs, prepare_key, continuity_ref=snapshot)
    edition = assignment["edition"]
    assert [item["release_ref"] for item in edition["volumes"]] == refs
    assert {item["release_ref"]["artifact_revision_id"] for item in edition["passages"]} == {
        ref["artifact_revision_id"] for ref in refs
    }
    assert len(edition["passages"]) == 6
    assert {item["release_ref"]["artifact_revision_id"] for item in edition["retired_volumes"]} == {
        item["release_ref"]["artifact_revision_id"] for item in (retired, previous_second)
    }
    assert all(item["retired_by"] == revised["snapshot_ref"] for item in edition["retired_volumes"])
    assert len(edition["historical_sources"]) == 1 and edition["historical_sources"][0]["world_ref"] == old
    raw = completion_report(k, assignment)
    result = decide(k, p, current, assignment["assignment_ref"], raw, "Test reader", decide_key)
    assert prepare(k, p, current, refs, prepare_key, continuity_ref=snapshot) == assignment
    assert decide(k, p, current, assignment["assignment_ref"], raw, "Test reader", decide_key) == result
    historical_access = k.issue_grant(p, wid, role_id="human_editor", branch_ids=[old["branch_id"]],
        capabilities=["READ", "PLAN_READ"], planes=["PLAN", "WORLD", "BELIEF"], max_story_time=FULL_STORY)
    current_access = k.issue_grant(p, wid, role_id="human_editor", branch_ids=[current["branch_id"]],
        capabilities=["READ", "PLAN_READ"], planes=["PLAN", "WORLD", "BELIEF"], max_story_time=FULL_STORY)
    scoped = (LibraryWork(wid, old["branch_id"], historical_access["principal"]),)
    binding = AuthorDeskBinding(wid, current["branch_id"], history_works=scoped)
    runtime = McpRuntime(k, current_access["principal"], binding)
    event, = runtime.author_desk().history(topic="story.external_completion.assigned")["entries"]
    assert event["can_read_evidence"]
    args = {"event_id": event["event_id"]}
    proof = invoke_bound_tool(runtime, "nf_world_draft_evidence", args)
    assert proof["content"]["retired_volumes"] == edition["retired_volumes"]
    assert proof["content"]["scene_count"] == 6
    path = f"/api/v1/works/{wid}/branches/{current['branch_id']}/world-draft/evidence"
    library = LibraryBinding(wid, current["branch_id"], scoped)
    headers = {"Authorization": "Bearer " + current_access["token"]}
    with TestClient(create_app(k, library_bindings={current_access["principal"]: library})) as api:
        assert api.post(path, json=args, headers=headers).json() == proof
        k.revoke_grant(p, historical_access["principal"].grant_id)
        assert api.post(path, json=args, headers=headers).status_code == 403

    original_authorize = ReleaseService._authorize

    def no_historical_read(service, repo, principal, world, capability="READ"):
        if principal == p and world == old:
            raise DomainError("VIEW_DENIED", "Historical source permission removed")
        return original_authorize(service, repo, principal, world, capability)

    monkeypatch.setattr(ReleaseService, "_authorize", no_historical_read)
    with pytest.raises(DomainError) as denied_prepare:
        prepare(k, p, current, refs, prepare_key, continuity_ref=snapshot)
    assert denied_prepare.value.code == "VIEW_DENIED"
    with pytest.raises(DomainError) as denied_decide:
        decide(k, p, current, assignment["assignment_ref"], raw, "Test reader", decide_key)
    assert denied_decide.value.code == "VIEW_DENIED"


def test_same_branch_retirement_needs_one_reviewed_current_edition(kernel_env):
    k = kernel_env["kernel"]
    f, old_release, _ = volume(k)
    p, world = f["principal"], f["world_ref"]
    wid = world["work_id"]
    service = ContinuityService(k)
    editor = reviewer(k, f)
    first = request(f, [old_release])
    publication, _, _ = qualify(service, p, editor, wid, first)
    old_snapshot = service.publish(p, wid, publication)["snapshot_ref"]
    _, replacement, _ = volume(k, f)
    revised = request(f, [replacement], series_id=first["series_id"], prior=old_snapshot,
                      operation="REVISE", reason="采用同分支重新写作的新卷。")
    publication, _, _ = qualify(service, p, editor, wid, revised)
    snapshot = service.publish(p, wid, publication)["snapshot_ref"]
    a, b = old_release["release_ref"], replacement["release_ref"]
    with pytest.raises(DomainError) as stitched:
        prepare(k, p, world, [a, b], uid())
    assert stitched.value.code == "CONTINUITY_CONFLICT"
    assignment = prepare(k, p, world, [b], uid(), continuity_ref=snapshot)
    assert [item["release_ref"] for item in assignment["edition"]["volumes"]] == [b]
    assert [item["release_ref"] for item in assignment["edition"]["retired_volumes"]] == [a]
    assert {item["release_ref"]["artifact_revision_id"] for item in assignment["edition"]["passages"]} == {
        b["artifact_revision_id"]
    }
    competing = request(f, [old_release])
    publication, _, _ = qualify(service, p, editor, wid, competing)
    competing_snapshot = service.publish(p, wid, publication)["snapshot_ref"]
    with pytest.raises(DomainError) as unreviewed_retirement:
        prepare(k, p, world, [a], uid(), continuity_ref=competing_snapshot)
    assert unreviewed_retirement.value.code == "RELEASE_INCOMPLETE"
    competing = request(f, [old_release, replacement], series_id=competing["series_id"], prior=competing_snapshot)
    publication, _, _ = qualify(service, p, editor, wid, competing)
    competing_snapshot = service.publish(p, wid, publication)["snapshot_ref"]
    with pytest.raises(DomainError) as conflicting:
        prepare(k, p, world, [b], uid(), continuity_ref=snapshot)
    assert conflicting.value.code == "CONTINUITY_CONFLICT"
    with pytest.raises(DomainError) as competing_conflict:
        prepare(k, p, world, [a, b], uid(), continuity_ref=competing_snapshot)
    assert competing_conflict.value.code == "CONTINUITY_CONFLICT"
    reintroduced = request(f, [old_release, replacement], series_id=first["series_id"], prior=snapshot,
                           operation="REVISE", reason="从历史版本重新纳入第一卷，再保留替代卷。")
    publication, _, _ = qualify(service, p, editor, wid, reintroduced)
    reintroduced_ref = service.publish(p, wid, publication)["snapshot_ref"]
    reopened = prepare(k, p, world, [a, b], uid(), continuity_ref=reintroduced_ref)
    assert "retired_volumes" not in reopened["edition"]
    assert [item["release_ref"] for item in reopened["edition"]["volumes"]] == [a, b]
    with pytest.raises(DomainError) as reversed_order:
        prepare(k, p, world, [b, a], uid())
    assert reversed_order.value.code == "CONTINUITY_CONFLICT"
    implicit = prepare(k, p, world, [a, b], uid())
    assert implicit["edition"]["passages"] == reopened["edition"]["passages"]
    assert implicit["edition"]["reviewed_order_refs"] == sorted(
        [reintroduced_ref, competing_snapshot], key=lambda ref: ref["artifact_revision_id"]
    )
    interpretation = request(f, [old_release, replacement], [entry(f, old_release, 1)],
        series_id=first["series_id"], prior=reintroduced_ref, operation="REVISE", reason="保持卷序，更新连续性说明。")
    publication, _, _ = qualify(service, p, editor, wid, interpretation)
    service.publish(p, wid, publication)
    with pytest.raises(DomainError) as superseded_assignment:
        decide(k, p, world, implicit["assignment_ref"], completion_report(k, implicit), "Test reader", uid())
    assert superseded_assignment.value.code == "RELEASE_SELECTION_CONFLICT"
    _, next_release, _ = volume(k, f)
    c = next_release["release_ref"]
    with pytest.raises(DomainError) as reordered_prefix:
        prepare(k, p, world, [b, a, c], uid())
    assert reordered_prefix.value.code == "CONTINUITY_CONFLICT"
    assert [item["release_ref"] for item in prepare(k, p, world, [a, b, c], uid())["edition"]["volumes"]] == [a, b, c]
    assert ReleaseService(k).export_release(p, wid, a)


def test_completion_requires_branch_that_certified_retirement(kernel_env):
    k = kernel_env["kernel"]
    history = _reviewed_gift_repair(k)
    f, retired, _ = volume(k, history)
    _, kept, _ = volume(k, f)
    p, original = f["principal"], history["old"]
    wid = original["work_id"]
    service = ContinuityService(k)
    first = request(f, [retired, kept])
    publication, _, _ = qualify(service, p, reviewer(k, f), wid, first)
    former_edition = service.publish(p, wid, publication)["snapshot_ref"]

    middle = k.promote(p, original, history["repair"]["world_ref"], "middle:" + uid())
    middle_fixture = {**f, "world_ref": middle}
    revised = request(middle_fixture, [kept], series_id=first["series_id"], prior=former_edition,
                      operation="REVISE", reason="移出已完成的旧卷。")
    editor = reviewer(k, middle_fixture, branch_ids=[original["branch_id"], middle["branch_id"]])
    publication, _, _ = qualify(service, p, editor, wid, revised)
    retired_at = service.publish(p, wid, publication)["snapshot_ref"]

    branch = k.fork(p, middle, "REPAIR", "later:" + uid())
    approver = k.issue_grant(p, wid, role_id="control_operator", branch_ids=[branch["branch_id"]],
        capabilities=["READ", "APPROVE", "REPAIR"], planes=["WORLD"], max_story_time=point(100))["principal"]
    event = {**deepcopy(history["old_loan_event"]), "event_version_id": uid(), "representation_id": uid()}
    repaired = run_command(k, p, branch, "REPAIR_EVENT",
        {"occurrence_id": event["occurrence_id"], "replacement_event": event, "reason": "Restore the earlier loan."},
        reviewer=approver, key="loan-rod:" + uid())
    final = k.promote(p, middle, repaired["world_ref"], "final:" + uid())
    latest, final_volume, _ = volume(k, {**f, "world_ref": final})
    body = request(latest, [kept, final_volume], series_id=first["series_id"], prior=retired_at,
                   operation="REVISE", reason="在现行正史中审读保留卷和收束卷。")
    branches = [wr["branch_id"] for wr in (original, middle, final)]
    publication, _, _ = qualify(service, p, reviewer(k, latest, branch_ids=branches), wid, body)
    live = service.publish(p, wid, publication)["snapshot_ref"]
    missing_decision = k.issue_grant(p, wid, role_id="control_operator", branch_ids=[branches[0], branches[2]],
        capabilities=["READ", "APPROVE", "PLAN_READ"], planes=["PLAN", "WORLD"],
        max_story_time=FULL_STORY)["principal"]
    with pytest.raises(DomainError) as denied:
        prepare(k, missing_decision, final, body["ordered_release_refs"], uid(), continuity_ref=live)
    assert denied.value.code == "VIEW_DENIED"
    edition = prepare(k, p, final, body["ordered_release_refs"], uid(), continuity_ref=live)["edition"]
    proof, = edition["retired_volumes"]
    assert proof["world_ref"] == original
    assert proof["retired_by_world_ref"] == middle and proof["retired_by"] == retired_at
    assert {item["world_ref"]["branch_id"] for item in edition["historical_sources"]} == set(branches[:2])
    assert [item["release_ref"] for item in edition["volumes"]] == body["ordered_release_refs"]


def test_cross_volume_growth_disclosure_and_foreshadow_keep_original_history(book):
    k, f = book["kernel"], book["f"]
    p, wid = f["principal"], f["world_ref"]["work_id"]
    s = ContinuityService(k)
    first = entry(f, book["first"], 1)
    foreshadow = entry(f, book["first"], 1, kind="FORESHADOW")
    foreshadow.update(status="OPEN", planned_payoff_at=point(40))
    initial = request(f, [book["first"]], [first, foreshadow])
    pub, _, _ = qualify(s, p, book["reviewer"], wid, initial)
    a = s.publish(p, wid, pub)
    before = s.inspect(p, wid, a["snapshot_ref"])["snapshot"]
    evolution = entry(f, book["second"], 2, prior=first)
    resolved = entry(f, book["second"], 2, prior=foreshadow, kind="FORESHADOW")
    resolved.update(status="RESOLVED")
    reader_entry = entry(f, book["second"], 2, kind="READER_DISCLOSURE")
    reader_entry.update(plane="READER", epistemic_status="TEXT_ASSERTION_NOT_WORLD_FACT")
    next_request = request(f, [book["first"], book["second"]], [first, foreshadow, evolution, resolved, reader_entry],
        series_id=initial["series_id"], prior=a["snapshot_ref"])
    pub, _, _ = qualify(s, p, book["reviewer"], wid, next_request)
    b = s.publish(p, wid, pub)
    current = s.inspect(p, wid, b["snapshot_ref"])
    assert current["snapshot"]["active_thread_entries"][first["thread_id"]] == evolution["entry_id"]
    assert current["snapshot"]["active_thread_entries"][foreshadow["thread_id"]] == resolved["entry_id"]
    assert current["snapshot"]["request"]["entries"][-1]["epistemic_status"] == "TEXT_ASSERTION_NOT_WORLD_FACT"
    assert current["qualification"] == "NO_NEW_IMPACT_SINCE_REVIEW"
    assert s.inspect(p, wid, a["snapshot_ref"])["snapshot"] == before
    with k.db.uow(write=False) as repo:
        assert k.head(repo, wid) == f["world_ref"]
        assert not repo.many("events", {"work_id": wid})
    assert b["world_effects_applied"] == 0


def test_serial_prefix_is_protected_and_reordered_edition_requires_explicit_review(book):
    k, f = book["kernel"], book["f"]
    p, wid, s = f["principal"], f["world_ref"]["work_id"], ContinuityService(k)
    initial = request(f, [book["first"], book["second"]])
    pub, _, _ = qualify(s, p, book["reviewer"], wid, initial)
    frozen = s.publish(p, wid, pub)
    with pytest.raises(DomainError) as protected:
        ReleaseService(k).freeze(p, {**book["first_request"], "prior_release_ref": book["first"]["release_ref"],
            "revision_reason": "Attempt to advance a protected volume"}, "protected:" + uid())
    assert protected.value.code == "SERIAL_PREFIX_PROTECTED"
    changed = request(f, [book["second"], book["first"]], series_id=initial["series_id"], prior=frozen["snapshot_ref"])
    with pytest.raises(DomainError) as reordered:
        s.prepare(p, changed)
    assert reordered.value.code == "SERIAL_PREFIX_PROTECTED"
    changed.update(operation="REVISE", revision_reason="显式重排新版，旧版保留且独立审核全部后续卷。")
    candidate = s.prepare(p, changed)
    reading = s.read_candidate(book["reviewer"], wid, candidate, "read:" + uid())
    bad = {"schema_version": "2.3", "candidate_ref": candidate, "reading_ref": reading["reading_ref"],
        "decision": "APPROVED", "reason": "漏审第二卷", "acknowledged_affected_ordinals": [1], "idempotency_key": uid()}
    with pytest.raises(DomainError) as missing:
        s.review(book["reviewer"], wid, bad)
    assert missing.value.code == "CONTINUITY_IMPACT_UNREVIEWED"
    good = {**bad, "acknowledged_affected_ordinals": [1, 2], "idempotency_key": uid()}
    approved = s.review(book["reviewer"], wid, good)
    newer = s.publish(p, wid, {"schema_version": "2.3", "candidate_ref": candidate,
        "review_ref": approved, "idempotency_key": uid()})
    assert s.inspect(p, wid, frozen["snapshot_ref"])["snapshot"]["request"]["ordered_release_refs"] == initial["ordered_release_refs"]
    assert s.inspect(p, wid, newer["snapshot_ref"])["snapshot"]["request"]["operation"] == "REVISE"


def test_distinct_review_delivery_and_live_authorization_are_required(book):
    k, f = book["kernel"], book["f"]
    p, wid, s = f["principal"], f["world_ref"]["work_id"], ContinuityService(k)
    candidate = s.prepare(p, request(f, [book["first"]]))
    reading = s.read_candidate(p, wid, candidate, uid())
    own = {"schema_version": "2.3", "candidate_ref": candidate, "reading_ref": reading["reading_ref"],
        "decision": "APPROVED", "reason": "Self review", "acknowledged_affected_ordinals": [], "idempotency_key": uid()}
    with pytest.raises(DomainError) as self_review:
        s.review(p, wid, own)
    assert self_review.value.code == "SELF_APPROVAL_DENIED"
    other = reviewer(k, f)
    with pytest.raises(DomainError) as stolen_read:
        s.review(other, wid, {**own, "idempotency_key": uid()})
    assert stolen_read.value.code == "INVALID_READING_COVERAGE"
    pub, _, _ = qualify(s, p, other, wid, request(f, [book["first"]]))
    k.revoke_grant(p, other.grant_id)
    with pytest.raises(DomainError) as revoked:
        s.publish(p, wid, pub)
    assert revoked.value.code in {"VIEW_DENIED", "APPROVAL_REVOKED"}


def test_actor_and_restricted_horizon_cannot_use_series_artifact_as_a_read_bypass(book):
    k, f = book["kernel"], book["f"]
    p, wid, s = f["principal"], f["world_ref"]["work_id"], ContinuityService(k)
    content = entry(f, book["first"], 1, kind="FORESHADOW")
    content.update(status="OPEN", planned_payoff_at=point(40))
    pub, _, _ = qualify(s, p, book["reviewer"], wid, request(f, [book["first"]], [content]))
    result = s.publish(p, wid, pub)
    actor = k.issue_grant(p, wid, role_id="character_simulator", actor_id=f["ids"]["protagonist"],
        capabilities=["READ"], planes=["BELIEF"], max_story_time=point(100))["principal"]
    with pytest.raises(DomainError) as denied:
        s.inspect(actor, wid, result["snapshot_ref"])
    assert denied.value.code == "VIEW_DENIED"
    bounded = k.issue_grant(p, wid, role_id="volume_director",
        capabilities=["READ", "PLAN_READ"], planes=["WORLD", "PLAN"], max_story_time=point(10))["principal"]
    with pytest.raises(DomainError) as future:
        s.inspect(bounded, wid, result["snapshot_ref"])
    assert future.value.code == "VIEW_DENIED"


@pytest.mark.concurrency
def test_same_series_concurrent_publish_has_one_winner_and_no_world_effect(book):
    k, f = book["kernel"], book["f"]
    p, wid, s = f["principal"], f["world_ref"]["work_id"], ContinuityService(k)
    sid = uid()
    first, _, _ = qualify(s, p, book["reviewer"], wid, request(f, [book["first"]], series_id=sid))
    second, _, _ = qualify(s, p, book["reviewer"], wid, request(f, [book["first"], book["second"]], series_id=sid))
    def publish(payload):
        try:
            return s.publish(p, wid, payload)
        except DomainError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, [first, second]))
    assert sum(isinstance(item, dict) for item in results) == 1
    assert "CONTINUITY_CONFLICT" in results


@pytest.mark.fault
def test_publish_rollback_and_lost_reply_recover_exact_receipt(book):
    k, f = book["kernel"], book["f"]
    p, wid, s = f["principal"], f["world_ref"]["work_id"], ContinuityService(k)
    body = request(f, [book["first"]])
    pub, _, _ = qualify(s, p, book["reviewer"], wid, body)
    def crash_before(stage):
        if stage == "before_commit":
            raise RuntimeError("before series commit")
    with pytest.raises(RuntimeError, match="before"):
        s.publish(p, wid, pub, fault=crash_before)
    with k.db.uow(write=False) as repo:
        assert repo.one("selections", {"work_id": wid, "selection_kind": "CONTINUITY:" + body["series_id"]}) is None
    def lose_response(stage):
        if stage == "after_commit":
            raise RuntimeError("lost series response")
    with pytest.raises(RuntimeError, match="lost"):
        s.publish(p, wid, pub, fault=lose_response)
    recovered = s.publish(p, wid, pub)
    assert recovered == s.publish(p, wid, pub)
    assert recovered["selection_epoch"] == 1
    with k.db.uow(write=False) as repo:
        rows = repo.many("artifacts", {"work_id": wid, "kind": "CONTINUITY_SNAPSHOT"})
        assert sum(row["payload"]["request"]["series_id"] == body["series_id"] for row in rows) == 1


def test_retcon_propagates_to_later_volumes_and_requires_fresh_evidence(kernel_env):
    k = kernel_env["kernel"]
    history = _reviewed_gift_repair(k)
    f, first, _ = volume(k, history)
    _, second, _ = volume(k, history)
    p, wid, old = f["principal"], f["world_ref"]["work_id"], history["old"]
    s = ContinuityService(k)
    old_event = history["loan"]["receipt"]["accepted_event_refs"][0]
    resource = entry(f, first, 1, kind="RESOURCE_HISTORY")
    resource.update(plane="WORLD_EVIDENCE", epistemic_status="EVENT_REFERENCE",
        source_events=[{"world_ref": old, "event_ref": old_event}],
        story_interval={"start": point(20), "end": point(21), "bounds": "[)"})
    initial = request(f, [first, second], [resource])
    pub, _, _ = qualify(s, p, reviewer(k, f), wid, initial)
    initial_receipt = s.publish(p, wid, pub)
    old_export = ReleaseService(k).export_release(p, wid, first["release_ref"])
    writer = k.issue_grant(p, wid, role_id="author_agent", branch_ids=[old["branch_id"]],
        capabilities=["READ", "ARTIFACT_WRITE"], planes=["PLAN"], max_story_time=FULL_STORY)["principal"]
    old_desk = WorldDraftService(k, writer, wid, old["branch_id"])
    passage = "修复前的原稿。"
    draft = old_desk.submit(old, None, {"premise": passage}, "固定旧世界编辑内容", "saved:" + uid())
    new = k.promote(p, old, history["repair"]["world_ref"], "continuity-retcon:" + uid())
    old_desk.submit(old, draft["revision_ref"], {"premise": "旧线在晋升之后的试写。"}, "留在旧线", "after:" + uid())
    impact = s.inspect(p, wid, initial_receipt["snapshot_ref"])
    assert impact["qualification"] == "HISTORICAL_EDITION_REVIEW_REQUIRED"
    assert [v["ordinal"] for v in impact["current_impact"]["affected_volumes"]] == [1, 2]
    assert old_event["occurrence_id"] in impact["current_impact"]["changed_occurrence_ids"]
    new_f, third, _ = volume(k, {**f, "world_ref": new})
    evolved = entry(new_f, third, 3, prior=resource, kind="RESOURCE_HISTORY")
    evolved.update(plane="WORLD_EVIDENCE", epistemic_status="EVENT_REFERENCE",
        source_events=[{"world_ref": new, "event_ref": history["repair"]["receipt"]["accepted_event_refs"][0]}],
        story_interval={"start": point(20), "end": point(21), "bounds": "[)"})
    successor = request(new_f, [first, second, third], [resource, evolved],
        series_id=initial["series_id"], prior=initial_receipt["snapshot_ref"])
    with pytest.raises(DomainError) as stale:
        s.prepare(p, successor)
    assert stale.value.code == "CONTINUITY_REVISION_REQUIRED"
    successor.update(operation="REVISE", revision_reason="借用修订为赠与，旧版只作历史来源，新版重审后续卷。")
    candidate = s.prepare(p, successor)
    with pytest.raises(DomainError) as insufficient_history_scope:
        s.read_candidate(reviewer(k, new_f), wid, candidate, uid())
    assert insufficient_history_scope.value.code == "VIEW_DENIED"
    scoped_reviewer = reviewer(k, new_f, branch_ids=[old["branch_id"], new["branch_id"]])
    pub, delivery, review_request = qualify(s, p, scoped_reviewer, wid, successor, attach_original=True)
    assert len(delivery["original_texts"]) == 6
    rewritten = s.publish(p, wid, pub)
    branch_admin = k.issue_grant(p, wid, role_id="control_operator", branch_ids=[new["branch_id"]],
                               capabilities=["READ", "ADMIN"], planes=["PLAN", "WORLD"],
                               max_story_time=FULL_STORY)["principal"]
    for ref in (pub["candidate_ref"], pub["review_ref"], rewritten["snapshot_ref"],
                review_request["reading_ref"], review_request["original_review_ref"]):
        with pytest.raises(DomainError) as generic_read:
            k.get_artifact(branch_admin, wid, ref)
        assert generic_read.value.code == "VIEW_DENIED"
    current = s.inspect(p, wid, rewritten["snapshot_ref"])
    assert current["qualification"] == "NO_NEW_IMPACT_SINCE_REVIEW"
    assert current["snapshot"]["entry_evidence_status"][resource["entry_id"]] == "HISTORICAL_SOURCE_ONLY"
    assert current["snapshot"]["entry_evidence_status"][evolved["entry_id"]] == "CURRENT_SOURCE_BOUND"
    assert current["snapshot"]["historical_release_ordinals"] == [1, 2]
    assert ReleaseService(k).export_release(p, wid, first["release_ref"]) == old_export
    assert s.publish(p, wid, pub) == rewritten
    releases = successor["ordered_release_refs"]
    with pytest.raises(DomainError) as unreviewed:
        prepare(k, p, new, releases, uid(), continuity_ref=initial_receipt["snapshot_ref"])
    assert unreviewed.value.code == "CONTINUITY_CONFLICT"
    with pytest.raises(DomainError) as reordered:
        prepare(k, p, new, list(reversed(releases)), uid(), continuity_ref=rewritten["snapshot_ref"])
    assert reordered.value.code == "CONTINUITY_CONFLICT"
    with pytest.raises(DomainError) as no_continuity:
        prepare(k, p, new, releases, uid())
    assert no_continuity.value.code == "INVALID_EVIDENCE"
    with pytest.raises(DomainError) as omitted_prefix:
        prepare(k, p, new, [third["release_ref"]], uid())
    assert omitted_prefix.value.code == "RELEASE_INCOMPLETE"

    assignment = prepare(k, p, new, releases, uid(), continuity_ref=rewritten["snapshot_ref"])
    edition = assignment["edition"]
    assert [item["release_ref"] for item in edition["volumes"]] == releases
    stdout = completion_report(k, assignment)
    completion = decide(k, p, new, assignment["assignment_ref"], stdout, "Test reader", uid())
    assert len(edition["passages"]) == 6

    def author_reader(branch):
        return k.issue_grant(p, wid, role_id="human_editor", branch_ids=[branch],
            capabilities=["READ", "PLAN_READ"], planes=["PLAN", "WORLD", "BELIEF"],
            max_story_time=FULL_STORY)

    old_access, new_access = (author_reader(wr["branch_id"]) for wr in (old, new))
    old_reader, new_reader = old_access["principal"], new_access["principal"]
    limited = WorldDraftService(k, new_reader, wid, new["branch_id"])
    prepare_log = limited.history(section="MANUSCRIPT", topic="continuity.prepared")["entries"]
    assert next(row for row in prepare_log if row["revision_ref"] == pub["candidate_ref"])["operation"] == "REVISE"
    review_log = limited.history(section="MANUSCRIPT", topic="continuity.reviewed")["entries"]
    assert next(row for row in review_log if row["revision_ref"] == pub["review_ref"])["decision"] == "APPROVED"
    published_log = limited.history(section="MANUSCRIPT", topic="continuity.published")["entries"]
    assert [row["volume_count"] for row in published_log] == [3]
    assert published_log[0]["revision_ref"] == rewritten["snapshot_ref"]
    assert "can_read_evidence" not in published_log[0]
    with pytest.raises(DomainError) as hidden_continuity:
        limited.evidence(published_log[0]["event_id"], view="original_review")
    assert hidden_continuity.value.code == "VIEW_DENIED"
    assert len(limited.history(section="MANUSCRIPT", topic="canon.promoted")["entries"]) == 1
    event = next(item for item in limited.history(topic="story.external_completion.decided")["entries"]
                 if item["revision_ref"] == completion["decision_ref"])
    assert "can_read_evidence" not in event
    with pytest.raises(DomainError) as denied:
        limited.evidence(event["event_id"], view="original_review")
    assert denied.value.code == "VIEW_DENIED"
    history = (LibraryWork(wid, old["branch_id"], old_reader),)
    binding = AuthorDeskBinding(wid, new["branch_id"], history_works=history)
    runtime = McpRuntime(k, new_reader, binding)
    allowed = runtime.author_desk()
    assert allowed.history(topic="story.external_completion.decided")["entries"][0]["can_read_evidence"]
    raw = allowed.evidence(event["event_id"], view="original_review")
    assert raw["content"]["text"] == stdout.decode()
    path = f"/api/v1/works/{wid}/branches/{new['branch_id']}/world-draft/evidence"
    credentials = {"Authorization": f"Bearer {new_access['token']}"}
    request_body = {"event_id": event["event_id"], "view": "original_review"}
    library = LibraryBinding(wid, new["branch_id"], history)
    with TestClient(create_app(k, library_bindings={new_reader: library})) as desktop:
        assert desktop.post(path, headers=credentials, json=request_body).json() == raw
        continuity_args = {"event_id": published_log[0]["event_id"], "view": "original_review"}
        original_review = invoke_bound_tool(runtime, "nf_world_draft_evidence", continuity_args)
        assert original_review["content"]["original_review_ref"] == review_request["original_review_ref"]
        assert json.loads(original_review["content"]["text"])["candidate_sha256"] == pub["candidate_ref"]["sha256"]
        assert desktop.post(path, headers=credentials, json=continuity_args).json() == original_review
        history_path = path.rsplit("/", 1)[0] + "/history"
        lineage = {"scope": "CANON_LINEAGE"}
        args = {**lineage, "topic": "release.frozen", "section": "MANUSCRIPT", "limit": 1}
        pages = []
        for expected in (third, second, first):
            page = invoke_bound_tool(runtime, "nf_world_draft_history", args)
            web = desktop.post(history_path, headers=credentials, json=args)
            assert web.status_code == 200, web.text
            assert web.json() == page
            item, = page["entries"]
            assert item["revision_ref"] == expected["release_ref"]
            pages.append(item)
            args["cursor"] = page["next_cursor"]
        assert args["cursor"] is None
        assert not pages[0].get("historical_canon")
        assert all(item["historical_canon"] for item in pages[1:])
        assert limited.history(topic="release.frozen", **lineage)["entries"] == pages[:1]
        leaf = {"event_id": pages[-1]["event_id"], "scene_index": 0, **lineage}
        assert desktop.post(path, headers=credentials, json={k: v for k, v in leaf.items() if k != "scope"}).status_code == 403
        evidence = invoke_bound_tool(runtime, "nf_world_draft_evidence", leaf)
        assert desktop.post(path, headers=credentials, json=leaf).json() == evidence
        assert evidence["content"]["text"] == "北窗的雨声很轻。"
        assert evidence["artifact_ref"] == first["release_ref"]
        drafts = allowed.history(topic="author.draft_submitted", **lineage)["entries"]
        saved, = [item for item in drafts if item.get("historical_canon")]
        assert saved["revision_ref"] == draft["revision_ref"]
        assert allowed.evidence(saved["event_id"], **lineage)["content"]["fields"]["premise"] == passage
        plans = allowed.history(section="MANUSCRIPT", topic="narrative.scene_planned", **lineage)["entries"]
        assert {item.get("historical_canon", False) for item in plans} == {True, False}
        k.revoke_grant(p, old_reader.grant_id)
        assert desktop.post(path, headers=credentials, json=request_body).status_code == 403
        assert desktop.post(path, headers=credentials, json=continuity_args).status_code == 403
        assert desktop.post(path, headers=credentials, json=leaf).status_code == 403
        assert allowed.history(topic="release.frozen", **lineage)["entries"] == pages[:1]
    with pytest.raises(DomainError) as revoked:
        allowed.evidence(event["event_id"], view="original_review")
    assert revoked.value.code == "VIEW_DENIED"
    with k.db.uow(write=False) as repo:
        assert k.head(repo, wid) == new
        assert k.revision(repo, old)["selection"][old_event["occurrence_id"]] == old_event["event_version_id"]
    # Once the changed history has been explicitly reviewed, later volumes can
    # append while keeping the superseded old evidence as immutable history.
    _, fourth, _ = volume(k, new_f)
    resumed = request(new_f, [first, second, third, fourth], [resource, evolved],
        series_id=initial["series_id"], prior=rewritten["snapshot_ref"])
    pub, _, _ = qualify(s, p, scoped_reviewer, wid, resumed)
    appended = s.publish(p, wid, pub)
    with pytest.raises(DomainError) as superseded:
        decide(k, p, new, assignment["assignment_ref"], stdout, "Test reader", uid())
    assert superseded.value.code == "CONTINUITY_CONFLICT"
    continued = s.inspect(p, wid, appended["snapshot_ref"])
    assert continued["qualification"] == "NO_NEW_IMPACT_SINCE_REVIEW"
    assert continued["snapshot"]["entry_evidence_status"][resource["entry_id"]] == "HISTORICAL_SOURCE_ONLY"
    assert len(continued["snapshot"]["volumes"]) == 4


def test_task_delivery_is_generation_bound_and_never_exposes_future_plan_fields(book):
    from editorial_helpers import make_review_task
    k, f = book["kernel"], book["f"]
    p, wid, s = f["principal"], f["world_ref"]["work_id"], ContinuityService(k)
    content = entry(f, book["first"], 1, kind="FORESHADOW")
    content.update(status="OPEN", planned_payoff_at=point(40))
    pub, _, _ = qualify(s, p, book["reviewer"], wid, request(f, [book["first"]], [content]))
    frozen = s.publish(p, wid, pub)
    with k.db.uow(write=False) as repo:
        binding = deepcopy(k.artifact(repo, book["first_request"]["editorial_approval_ref"], wid)["payload"]["binding"])
    binding["literary_refs"] = [frozen["snapshot_ref"]]
    writer, task = make_review_task(k, f, binding, "scene_draft", role="writer")
    delivered = s.read_for_task(writer, task["task_id"], task["generation"], frozen["snapshot_ref"])
    assert delivered["entries"][0]["entry_id"] == content["entry_id"]
    assert "planned_payoff_at" not in delivered["entries"][0]
    with pytest.raises(DomainError) as raw:
        k.get_artifact(writer, wid, frozen["snapshot_ref"], task_id=task["task_id"],
            generation=task["generation"], context_bundle_id=task["context_bundle_id"],
            world_ref=f["world_ref"], story_time=point(1000), knowledge_cut={"plane": "WORLD"})
    assert raw.value.code == "VIEW_DENIED"
    with pytest.raises(DomainError) as budget:
        s.read_for_task(writer, task["task_id"], task["generation"], frozen["snapshot_ref"], budget_bytes=1)
    assert budget.value.code == "CONTEXT_BUDGET_EXCEEDED"
    k.cancel_task(writer, task["task_id"], task["generation"], "cancel-continuity:" + uid())
    with pytest.raises(DomainError) as cancelled:
        s.read_for_task(writer, task["task_id"], task["generation"], frozen["snapshot_ref"])
    assert cancelled.value.code in {"STALE_GENERATION", "TASK_NOT_ACCEPTABLE", "TASK_CANCELLED"}


def test_event_added_after_release_still_invalidates_derived_volume_memory(kernel_env):
    k = kernel_env["kernel"]
    published_fixture, first, _ = volume(k)
    history = _reviewed_gift_repair(k, fixture=published_fixture)
    f, old = history, history["old"]
    p, wid, s = f["principal"], old["work_id"], ContinuityService(k)
    old_event = history["loan"]["receipt"]["accepted_event_refs"][0]
    with k.db.uow(write=False) as repo:
        release_cut = k.revision(repo, first["manifest"]["world_ref"])
        assert old_event["occurrence_id"] not in release_cut["selection"]
    resource = entry(f, first, 1, kind="RESOURCE_HISTORY")
    resource.update(plane="WORLD_EVIDENCE", epistemic_status="EVENT_REFERENCE",
        source_events=[{"world_ref": old, "event_ref": old_event}],
        story_interval={"start": point(20), "end": point(21), "bounds": "[)"})
    future_source = deepcopy(resource)
    future_source["story_interval"] = {"start": point(1), "end": point(2), "bounds": "[)"}
    with pytest.raises(DomainError) as time_leak:
        s.prepare(p, request(f, [first], [future_source]))
    assert time_leak.value.code == "INVALID_EVIDENCE"
    pub, _, _ = qualify(s, p, reviewer(k, f), wid, request(f, [first], [resource]))
    initial = s.publish(p, wid, pub)
    k.promote(p, old, history["repair"]["world_ref"], "memory-after-release:" + uid())
    impact = s.inspect(p, wid, initial["snapshot_ref"])["current_impact"]
    assert impact["changed_occurrence_ids"] == [old_event["occurrence_id"]]
    assert "SELECTED_EVENT_CHANGED" in impact["affected_volumes"][0]["reasons"]
