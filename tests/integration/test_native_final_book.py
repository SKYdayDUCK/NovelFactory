"""Native protocol fixtures, real PG/MCP and final book gates; every live send is forbidden."""
import json
from decimal import Decimal

import pytest
from native_review_helpers import materialize_review_input, run_review_mcp
from test_p6_rolling_production import answer
from test_production_strategy import synthetic_production

from agent_runtime.protocol import ModelResponse
from novel_factory.application import (
    book_review,
    final_book_automation,
    frozen_editing,
    model_routing,
    production_pipeline,
    rolling_production,
)
from novel_factory.application.rolling_production import rolling_status
from novel_factory.application.supervisor import RuntimeSupervisor
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.domain.book_review import RUBRIC
from novel_factory.infrastructure.runtime_providers import RuntimeModelAdapter

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def _editorial(phase, text):
    if phase in {"SCENE", "CHAPTER", "VOLUME"}:
        return {"summary": "Synthetic independent reading.", "issues": [], "counterinterpretations": [], "evidence_refs": []}
    if phase == "APPROVAL":
        return {"decision": "APPROVED", "reason": "Synthetic frozen edition checked.",
                "deferred_questions": [], "evidence_refs": []}
    return {"decision": "APPROVED", "summary": "Synthetic editorial disposition.",
        "scene_functions": [{"scene": 1, "function": "Synthetic scene.", "quote": text}] if phase == "STRUCTURE" else [],
        "considered_options": [{"summary": "Retain", "disposition": "SELECTED", "reason": "Synthetic choice.",
                                "benefits": ["Continuity"], "costs": ["No variation"]},
                               {"summary": "Reorder", "disposition": "REJECTED", "reason": "One scene.",
                                "benefits": ["Variation"], "costs": ["Continuity"]}] if phase == "STRUCTURE" else [],
        "issue_decisions": []}


@pytest.mark.parametrize("missing_first", [False, True, "book_rework", "format_error", "policy", "story_continuation", "rework_then_continue"])
def test_native_editing_blind_reading_restart_and_final_freeze(kernel_env, monkeypatch, missing_first):
    k = kernel_env["kernel"]
    rework_then_continue = missing_first == "rework_then_continue"
    continuation = missing_first == "story_continuation" or rework_then_continue
    if rework_then_continue:
        from novel_factory.application import story_completion

        monkeypatch.setattr(story_completion, "INLINE_PRIOR_MAX_BYTES", 1)
    gateway, owner, wr, _, _ = synthetic_production(k, monkeypatch, lengths=[7], target=(6, 10),
                                                    harness=missing_first == "story_continuation")
    work, branch = wr["work_id"], wr["branch_id"]
    if continuation:
        with k.objects.lock(), k.db.uow() as repo:
            cursor = rolling_production._load(k, repo, work, branch)
            cursor["target_chapters"] = 1
            rolling_production._save(k, repo, owner, cursor)
            design_ref = production_pipeline._artifact(k, repo, work, owner, "INITIAL_STORY_DESIGN", {
                "storyline": "Synthetic core choice must produce its final consequence.",
                "chapter_goals": ["Synthetic first choice."], "world_rules": ["Synthetic registered world rule."]})
            k._receipt(repo, owner, wr, "P6_IDEA_PROVENANCE", "initial", {}, {
                "design_ref": design_ref, "subject_ids": cursor["allowance"]["subject_ids"],
                "creative_input": {"idea": "Synthetic story continuation.", "genre": "测试",
                                   "length": {"preset": "short", "unit": "chapters", "min": 1, "max": 1}}})
    if missing_first == "policy":
        model_routing.activate(k, owner, wr, model_routing.idea_policy(wr, {"creative": "creative", "review": "review"}),
                               gateway.adapters, expected_revision=0)
        with k.db.uow() as repo:
            cursor = rolling_production._load(k, repo, work, branch)
            cursor["allowance"]["routes"] = dict.fromkeys(("draft", "review", "plan"), "@policy")
            rolling_production._save(k, repo, owner, cursor)
            board = production_pipeline._load(k, repo, work, branch)
            if board:
                board["routes"] = dict(cursor["allowance"]["routes"])
                production_pipeline._save(k, repo, owner, board)
    for _ in range(60):
        RuntimeSupervisor(k, gateway).run_once(owner, work, branch)
        if rolling_status(k, owner, work, branch)["state"] == "FROZEN":
            break
    assert rolling_status(k, owner, work, branch)["state"] == "FROZEN"
    sent, native_sent, blind_seen, missing, scored, malformed = [], [], [], [], [], []

    def generate(adapter, request):
        identity = json.loads(request.messages[-1]["content"].split("\nIdentity: ", 1)[1].splitlines()[0])
        tid = identity["task_id"]
        with k.db.uow(write=False) as repo:
            job = repo.one("supervisor_jobs", {"task_id": tid})["config"]
        native = adapter.profile.kind == "codex-cli"
        if native and identity["role_id"] != "volume_director":
            assert job.get("required_review_mcp")
        if not native:
            assert adapter.profile.model == "deepseek-flash"
        adapter.journal.authorize_send(request.attempt_id)
        thread, turn = "final-thread-" + request.attempt_id, "final-turn-" + request.attempt_id
        if native:
            adapter.journal.record(request.attempt_id, thread, None, "THREAD_STARTED")
            adapter.journal.record(request.attempt_id, thread, turn, "TURN_STARTED")
        if missing_first is True and not missing:
            refs = []
            missing.append(tid)
        else:
            refs = run_review_mcp(k, request, thread, turn) if native and job.get("required_review_mcp") else []
        if native:
            adapter.journal.record(request.attempt_id, thread, turn, "COMPLETED")
            native_sent.append(request.attempt_id)
        user = json.loads(request.messages[1]["content"])
        if job.get("review_mcp_blind"):
            assert set(user) == {"packet_ref", "instruction"} and "no tools" not in request.messages[0]["content"].lower()
            with k.db.uow(write=False) as repo:
                receipts = [k.artifact(repo, ref, work)["payload"] for ref in refs]
                packet = next(r["result"]["structuredContent"] for r in receipts if r["tool"] == "nf_review_material")
            assert all(r["tool"] != "nf_query_batch" for r in receipts)
            context = next(r["result"]["structuredContent"] for r in receipts if r["tool"] == "nf_context_get")
            assert context["blind_review"] and not (set(context) & {"facts", "beliefs", "reviews", "scores"})
            blind_seen.append(tid)
            if "passages" in packet:
                summary = [{"scene": p["scene"], "start": p["start"], "quote": p["text"][:1],
                            "observation": "Synthetic reading note."} for p in packet["passages"]]
            else:
                citation = {key: packet["observations"][0][key] for key in ("scene", "start", "quote")}
                low = (missing_first == "book_rework" or rework_then_continue) and len(scored) < 2
                scored.append(tid)
                summary = {"scores": {key: {**citation, "score": maximum // 2 if low else maximum,
                                           "reason": "Synthetic assessment.", "improvement": "Synthetic precise revision."}
                                      for key, maximum in RUBRIC.items()}, "vetoes": []}
            payload = {"summary": json.dumps(summary), "issues": [], "counterinterpretations": [], "evidence_refs": []}
        elif continuation and not job.get("frozen_editing") and not job.get("returned_edition"):
            if job.get("production_node"):
                view = materialize_review_input(k, user, refs) if refs else user
                view["context"] = identity
                payload = answer(view)
            else:
                assignment = json.loads(user["assignment"])
                if identity["role_id"] == "volume_director":
                    assert assignment["unfinished_story"] and assignment["extent_policy"]
                    payload = {"volume_brief": "Synthetic required final consequence.",
                               "chapter_goals": ["Synthetic final consequence follows the prior choice."]}
                elif assignment.get("operation") == "review_serial_continuity":
                    assert assignment["source_text"]
                    payload = {"decision": "APPROVED", "reason": "Synthetic exact released text and reader disclosure checked.",
                               "deferred_questions": [], "evidence_refs": []}
                else:
                    assert assignment["unfinished_story"] and assignment["candidate_ref"]
                    payload = {"summary": "Synthetic independent continuation-plan review.", "issues": [],
                               "counterinterpretations": [], "evidence_refs": []}
        elif job.get("returned_edition"):
            if not native:
                if "creative_materials" in user:
                    before = user["creative_materials"]["prose"][-1]
                else:
                    before = next(json.loads(row["content"])["text"] for row in user["authorized_materials"]
                                  if "text" in json.loads(row["content"]))
                payload = {"text": before + "字", "important_deltas": [], "event_refs": [], "evidence_refs": []}
            else:
                user = materialize_review_input(k, user, refs)
                user["context"] = identity
                payload = answer(user)
        else:
            if refs:
                with k.db.uow(write=False) as repo:
                    readings = [k.artifact(repo, ref, work)["payload"] for ref in refs]
                material = next(r["result"]["structuredContent"] for r in readings if r["tool"] == "nf_review_material")
            else:
                # This deliberately deficient return is saved and rejected; no private file/model fallback.
                material = {"text": "Synthetic missing evidence."}
            phase = json.loads(user["assignment"])["phase"]
            if continuation and phase == "STORY_COMPLETION":
                with k.db.uow(write=False) as repo:
                    sources = next(k.artifact(repo, ref, work)["payload"]["result"]["structuredContent"]
                                   for ref in refs if k.artifact(repo, ref, work)["payload"]["tool"] == "nf_review_material"
                                   and "commitments" in k.artifact(repo, ref, work)["payload"]["result"]["structuredContent"])
                earlier = sources["previous_passages"]
                previous_readings = sources.get("previous_volume_readings", [])
                if previous_readings:
                    assert rework_then_continue and sources["version"] == 2 and not earlier
                    (reading,) = previous_readings
                    assert reading["scene_count"] == 1
                    with k.db.uow(write=False) as repo:
                        report = k.artifact(repo, reading["report_ref"], work, kind="REVIEW_REPORT")["payload"]
                        assert report["coverage_complete"] and report["submission"]["coverage_refs"]
                if earlier or previous_readings or (rework_then_continue and not scored):
                    if earlier:
                        assert len(earlier) == 1 and earlier[0]["text"] == "字" * 7
                    payload = {"decision": "COMPLETE", "reason": "Synthetic core choice has its visible final consequence.",
                               "unfulfilled_commitments": []}
                else:
                    payload = {"decision": "CONTINUE", "reason": "Synthetic final consequence has not occurred.",
                        "unfulfilled_commitments": [{**sources["commitments"][0], "draft_ref": material["draft_ref"],
                            "quote": material["text"], "missing_outcome": "Synthetic choice still needs its consequence.",
                            "continuation_goal": "Show the necessary final consequence."}]}
            else:
                payload = ({"decision": "RETURNED", "reason": "Synthetic bounded correction of the quoted blind-review finding.",
                        "deferred_questions": [], "evidence_refs": []} if phase == "BOOK_REWORK"
                       else _editorial(phase, material["text"]))
        sent.append(request.attempt_id)
        rendered = json.dumps({**identity, "status": "SUCCEEDED", "payload": payload, "unresolved_questions": []})
        if missing_first == "format_error" and not malformed:
            rendered = "{"
            malformed.append(tid)
        return ModelResponse(text=rendered,
            provider_receipt=turn, request_sha256=request.request_sha256, input_tokens=25, output_tokens=50,
            cached_input_tokens=0, actual_amount=None if native else Decimal(0), currency=None if native else "USD",
            raw_response={"model": adapter.profile.model, **({"auth_mode": "host-login", "billing": "SUBSCRIPTION_AMOUNT_UNKNOWN",
                          "codex_thread_id": thread, "codex_turn_id": turn, "review_mcp_receipt_refs": refs} if native else {})})

    monkeypatch.setattr(RuntimeModelAdapter, "generate", generate)
    frozen_editing.start(k, owner, work, branch)
    for _ in range(200 if continuation else 100):
        # Fresh supervisor each tick reproduces Host/process reconstruction.
        RuntimeSupervisor(k, gateway).run_once(owner, work, branch)
        edit = frozen_editing.status(k, owner, work, branch)
        assert edit["status"] != "EDITING_BLOCKED", edit
        if continuation and not rework_then_continue:
            cursor = rolling_status(k, owner, work, branch)
            with k.db.uow(write=False) as repo:
                full = rolling_production._load(k, repo, work, branch)
                editing = frozen_editing._state(k, repo, work, branch)
                volume = rolling_production._window(k, repo, full)["volume_id"]
            if cursor["state"] == "FROZEN" and editing["volume"] != volume:
                frozen_editing.start(k, owner, work, branch)
                continue
            if cursor["frozen_chapters"] != 2 or editing["volume"] != cursor["final_volume_id"]:
                continue
        if edit["status"] == "EDITORIAL_APPROVED":
            break
    assert edit["status"] == "EDITORIAL_APPROVED", edit
    # A tiny fixture proves routing/identity, not the production prose length target.
    monkeypatch.setattr("novel_factory.application.production_extent.measure_submission", lambda *args: {"source": "TEST_FIXTURE"})
    started = final_book_automation.advance(k, gateway, owner, work, branch)
    assert started["status"] == "FINAL_BOOK_REVIEW_ENROLLED"
    for _ in range(70):
        RuntimeSupervisor(k, gateway).run_once(owner, work, branch)
        state = book_review.review_status(k, owner, work, branch)
        assert state["state"] != "BLOCKED", state
        if state["state"] == "ASSESSED":
            break
    assert state["state"] == "ASSESSED", state
    assert len(blind_seen) == len(set(blind_seen)) == 4
    if missing_first == "book_rework" or rework_then_continue:
        assert state["result"]["status"] == "P6_QUALITY_NOT_MET"
        assert final_book_automation.advance(k, gateway, owner, work, branch)["status"] == "BOOK_REWORK_ENROLLED"
        turns = []
        for _ in range(240 if rework_then_continue else 150):
            result = RuntimeSupervisor(k, gateway).run_once(owner, work, branch)
            tick = (result.get("status"), result.get("state"), result.get("reason"))
            if not turns or turns[-1] != tick:
                turns.append(tick)
            edit = frozen_editing.status(k, owner, work, branch)
            assert edit["status"] not in {"EDITING_BLOCKED", "EDITION_REVISION_BLOCKED"}, edit
            if rework_then_continue:
                with k.db.uow(write=False) as repo:
                    cursor = rolling_production._load(k, repo, work, branch)
                    editing = frozen_editing._state(k, repo, work, branch)
                    volume = rolling_production._window(k, repo, cursor)["volume_id"]
                if cursor["state"] == "FROZEN" and editing["volume"] != volume:
                    frozen_editing.start(k, owner, work, branch)
                    continue
                if cursor["frozen_chapters"] != 2 or editing["volume"] != cursor["final_volume_id"]:
                    continue
            if edit["status"] == "EDITORIAL_APPROVED":
                break
        if rework_then_continue:
            assert (cursor["state"], cursor["frozen_chapters"], cursor["chapter_count"]) == ("FROZEN", 2, 2), (
                cursor.get("reason"), turns[-12:], editing["status"], editing["volume"], cursor["final_volume_id"])
        assert edit["status"] == "EDITORIAL_APPROVED", edit
        assert final_book_automation.advance(k, gateway, owner, work, branch)["status"] == "FINAL_BOOK_REVIEW_ENROLLED"
        for _ in range(70):
            RuntimeSupervisor(k, gateway).run_once(owner, work, branch)
            state = book_review.review_status(k, owner, work, branch)
            assert state["state"] != "BLOCKED", state
            if state["state"] == "ASSESSED":
                break
        assert state["state"] == "ASSESSED" and state["round"] == 2
        assert state["result"]["status"] == "QUALITY_TARGET_MET" and len(blind_seen) == 8
    frozen = final_book_automation.advance(k, gateway, owner, work, branch)
    assert frozen["status"] == "BOOK_RELEASE_FROZEN"
    before = list(sent)
    assert final_book_automation.advance(k, gateway, owner, work, branch) == frozen
    assert sent == before

    editor = k.issue_grant(
        owner, work, role_id="human_editor", branch_ids=[branch],
        capabilities=["READ", "PLAN_READ"], planes=["PLAN", "WORLD"], max_story_time=FULL_STORY,
    )["principal"]
    desk = WorldDraftService(k, editor, work, branch)
    with k.db.uow(write=False) as repo:
        log = repo.author_history_page(
            work, branch, ["literary.review.changed", "story.completion.decided", "release.frozen"], None, 100
        )
    review_event = next(row for row in log if row["payload"].get("round_ref") == state["round_ref"])
    review = desk.evidence(review_event["outbox_id"])["content"]
    assert review["result"] == state["result"] and len(review["score_refs"]) == 2
    assert review["text_sha256"] == state["text_sha256"]
    assert {"readers", "authorization", "budget_id", "packets"}.isdisjoint(review)
    earlier_review = next(row for row in log if row["payload"].get("review_state") == "READING")
    assert desk.evidence(earlier_review["outbox_id"])["content"]["result"] is None
    release_event = next(row for row in log if row["payload"].get("release_ref") == frozen["release_ref"])
    assert desk.evidence(release_event["outbox_id"])["artifact_ref"] == frozen["release_ref"]
    if continuation:
        for decision in ("CONTINUE", "COMPLETE"):
            decided = next(row for row in log if row["payload"].get("decision") == decision)
            story = desk.evidence(decided["outbox_id"])["content"]
            assert story["decision"] == decision and story["reason"] and story["sources_ref"]
            assert bool(story["unfulfilled_commitments"]) == (decision == "CONTINUE")

    with k.db.uow(write=False) as repo:
        if continuation:
            from novel_factory.application import story_completion

            cursor = rolling_production._load(k, repo, work, branch)
            assert cursor["frozen_chapters"] == cursor["chapter_count"] == 2 and cursor["target_chapters"] == 1
            assert len(cursor["release_refs"]) == 1 and cursor["continuity_ref"]
            assert story_completion.current_decision(k, repo, cursor)["advice"]["decision"] == "COMPLETE"
            assert any(row["topic"] == "story.completion.decided" and
                       row["payload"]["decision"] == "COMPLETE" for row in log)
            assert len(repo.many("receipts", {"work_id": work, "command_type": "STORY_COMPLETION"})) == (3 if rework_then_continue else 2)
            assert len(repo.many("receipts", {"work_id": work, "command_type": "P6_NEXT_PLAN_ACCEPT"})) == 1
        assert all(repo.one("call_attempts", {"attempt_id": attempt})["state"] == "UNKNOWN" for attempt in native_sent)
        if missing_first is True:
            assert repo.one("tasks", {"task_id": missing[0]})["state"] == "WAITING_REVIEW"
