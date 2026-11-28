"""P2-01 and R1-A planning over real immutable PostgreSQL world revisions."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.mcp_runtime import AuthorDeskBinding, McpRuntime, ProjectBinding
from novel_factory.application.planning import PlanningService, validate_task_plan_binding
from novel_factory.application.queries import WorldQueryService
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.contracts.registry import validate_contract
from novel_factory.domain.canonical import fingerprint
from novel_factory.domain.errors import DomainError
from novel_factory.fixtures import create_bound_task, entity_value, fixture_definition, load_fixture, point, run_command
from novel_factory.interfaces.http import create_app

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def uid():
    return str(uuid4())


def volume_payload(fixture):
    return {"schema_version": "2.0", "volume_id": uid(), "contract_revision_id": uid(),
            "input_world_ref": fixture["world_ref"], "creative_brief": "保留损失后寻找合作出路",
            "focus_subject_ids": [fixture["ids"]["protagonist"]], "narrative_intents": ["尊重双方独立动机"],
            "protected_commitments": [], "open_choices": ["救济是否按时成功尚未确定"],
            "completion_or_stop_conditions": ["整卷编辑完成或授权预算耗尽"],
            "budget": {"max_semantic_calls": 24, "max_candidate_branches": 2},
            "upstream_literary_refs": [], "dependency_fingerprint": fingerprint(fixture["world_ref"])}


def make_node(subject, *, condition=None, goal="携带完整青霜剑抵达山门"):
    return {"node_id": uid(), "goal": goal, "status": "VIABLE", "target_time": {"kind": "EXACT", "at": point(50)},
            "subject_ids": [subject], "hard_preconditions": [condition] if condition else [],
            "risk_notes": ["未来结果仍需世界裁决"], "failure_exit": "承担失去旧路的代价", "fulfillment_event_refs": []}


def make_plan(service, fixture):
    volume = volume_payload(fixture)
    contract = service.save_volume_contract(fixture["principal"], volume, "volume:" + volume["volume_id"])
    first = make_node(fixture["ids"]["sword"], condition={"kind": "ENTITY_ACTIVE", "subject_id": fixture["ids"]["sword"]})
    successor = make_node(fixture["ids"]["protagonist"], goal="凭剑求见旧友")
    independent = make_node(fixture["ids"]["friend"], goal="友人继续独立清点仓库")
    plan = {"schema_version": "2.1", "plan_id": uid(), "plan_revision_id": uid(), "volume_id": volume["volume_id"],
            "input_world_ref": fixture["world_ref"], "volume_contract_ref": contract, "prior_plan_ref": None,
            "nodes": [first, successor, independent], "published_prefix_node_ids": [],
            "dependencies": [{"source_node_id": first["node_id"], "target_node_id": successor["node_id"],
                              "kind": "HARD_PREREQUISITE", "reason": "求见路线依赖完整剑作为凭证"}],
            "decision": {"reason": "选择保留不确定性的路径", "considered_options": [
                {"option_id": uid(), "summary": "持剑求见", "disposition": "SELECTED", "reason": "当前前提可行"},
                {"option_id": uid(), "summary": "强行闯入", "disposition": "REJECTED", "reason": "无正当动机"}]}}
    ref = service.save_plan(fixture["principal"], plan, "plan:" + plan["plan_revision_id"])
    return plan, ref


def task_with_plan(kernel, fixture, plan_ref):
    principal, wr = fixture["principal"], fixture["world_ref"]
    manifest = kernel.put_artifact(principal, wr["work_id"], {"subject_ids": [fixture["ids"]["sword"]], "predicates": ["lifecycle"]}, "INPUT_MANIFEST")
    task_id = uid()
    spec = {"schema_version": "2.0", "task_id": task_id, "generation": 0, "role_id": "control_operator", "task_kind": "scene_plan",
            "state": "READY", "world_ref": wr, "story_time": point(1), "context_bundle_id": None,
            "policy_version": "nf-policy-1", "dependency_fingerprint": None, "runtime_contract_version": fingerprint("planning-test"),
            "capability_grant_id": principal.grant_id, "input_artifacts": [manifest, plan_ref],
            "budget": {"currency": "USD", "max_amount": "1", "token_budget": 50000},
            "wall_deadline": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
    kernel.create_task(principal, spec, "plan-task:" + task_id)
    task = kernel.claim_task(principal, "writer:" + task_id, lease_seconds=3600, task_id=task_id)
    WorldQueryService(kernel).context_compile(principal, {"schema_version": "2.1", "task_id": task_id, "generation": task["generation"],
        "recipe_id": "ADJUDICATOR", "input_manifest_ref": manifest, "read_contract": {"revision": {"mode": "FIXED", "world_ref": wr},
        "process_policy": "ALLOW_PARTIAL", "index_policy": "AUTHORITATIVE", "max_wait_ms": 0},
        "knowledge_cut": {"plane": "WORLD"}, "subject_time": {"kind": "POINT", "at": point(1)},
        "token_budget": 50000, "idempotency_key": "compile:" + task_id})
    return task


def test_world_dossier_preserves_offstage_entities_and_requires_review(kernel_env):
    k = kernel_env["kernel"]; fixture = load_fixture(k, "white_bridge"); s = PlanningService(k)
    wr, ids = fixture["world_ref"], fixture["ids"]
    designer = k.issue_grant(fixture["principal"], wr["work_id"], role_id="world_designer",
        capabilities=["READ", "ARTIFACT_WRITE"], planes=["WORLD"], max_story_time=point(100))["principal"]
    with k.db.uow(write=False) as r:
        work = r.one("works", {"work_id": wr["work_id"]})
        setup = r.one("artifacts", {"work_id": wr["work_id"], "kind": "INITIAL_SETUP"})
        setup_ref = {field: setup[field] for field in ("artifact_id", "artifact_revision_id", "sha256")}
    dossier = {"schema_version": "2.1", "dossier_id": uid(), "input_world_ref": wr, "ruleset_ref": work["rules_ref"],
        "initial_setup_ref": setup_ref, "background_entity_ids": [ids["smith2"], ids["sword2"]],
        "factions": [{"entity_id": ids["sect"], "decision_maker_id": ids["master"],
                      "independent_goal": "保住冬季粮路", "without_protagonist_action": "照常检查桥梁并安排仓储", "constraints": ["资源守恒"]}],
        "sections": {name: "既有底稿的解释性摘要" for name in ("geography", "history", "institutions", "resources", "powers")},
        "open_questions": [], "source_event_refs": [], "proposed_world_changes": []}
    ref = s.save_world_dossier(designer, dossier, "dossier")
    review = s.review_world_dossier(fixture["principal"], wr, ref, "APPROVED", [], "review")
    assert s.review_world_dossier(fixture["principal"], wr, ref, "APPROVED", [], "review") == review
    editor = k.issue_grant(fixture["principal"], wr["work_id"], role_id="human_editor",
        capabilities=["READ", "PLAN_READ"], planes=["PLAN", "WORLD"], max_story_time=FULL_STORY)["principal"]
    desk = WorldDraftService(k, editor, wr["work_id"], wr["branch_id"])
    evidence = {row["label"]: desk.evidence(row["event_id"]) for row in desk.history()["entries"]
                if row.get("can_read_evidence")}
    assert evidence["保存世界设定候选"]["content"] == dossier
    assert evidence["审阅世界设定"]["content"]["decision"] == "APPROVED"
    reader = k.issue_grant(fixture["principal"], wr["work_id"], role_id="human_editor",
        capabilities=["READ"], planes=["PLAN"], max_story_time=FULL_STORY)["principal"]
    restricted = WorldDraftService(k, reader, wr["work_id"], wr["branch_id"])
    event = next(row for row in restricted.history()["entries"] if row["label"] == "保存世界设定候选")
    assert not event.get("can_read_evidence")
    with pytest.raises(DomainError) as denied:
        restricted.evidence(event["event_id"])
    assert denied.value.code == "VIEW_DENIED"
    with k.db.uow(write=False) as r:
        assert k.head(r, wr["work_id"]) == wr
        assert r.one("artifacts", {"artifact_revision_id": review["artifact_revision_id"]})["payload"]["world_effects_applied"] == 0
    rejected = deepcopy(dossier); rejected["proposed_world_changes"] = ["主角突然获得额外一百袋粮食"]
    ref2 = s.save_world_dossier(designer, rejected, "unaccepted-setting")
    with pytest.raises(DomainError) as error:
        s.review_world_dossier(fixture["principal"], wr, ref2, "APPROVED", [], "invalid-review")
    assert error.value.code == "WORLD_SETUP_INCOMPLETE"
    fake = deepcopy(dossier); fake["ruleset_ref"] = setup_ref
    with pytest.raises(DomainError):
        s.save_world_dossier(designer, fake, "forged-rules")


def test_plan_adoption_exposes_future_cut_without_effects_or_actor_leak(kernel_env):
    k = kernel_env["kernel"]; f = load_fixture(k); s = PlanningService(k)
    plan, ref = make_plan(s, f)
    result = s.adopt_plan(f["principal"], f["world_ref"], ref, None, "adopt")
    assert s.adopt_plan(f["principal"], f["world_ref"], ref, None, "adopt") == result
    with k.db.uow(write=False) as r:
        assert k.head(r, f["world_ref"]["work_id"]) == f["world_ref"]
        assert not r.many("events", {"work_id": f["world_ref"]["work_id"]})
        manifest = k.artifact(r, result["plan_manifest_ref"], f["world_ref"]["work_id"])["payload"]
        validate_contract("PlanManifest", manifest, "kernel")
    task = create_bound_task(k, f["principal"], f["world_ref"], point(60))
    request = {"schema_version": "2.1", "task_id": task["task_id"], "generation": task["generation"],
        "read_contract": {"revision": {"mode": "FIXED", "world_ref": f["world_ref"]}, "process_policy": "ALLOW_PARTIAL", "index_policy": "AUTHORITATIVE", "max_wait_ms": 0},
        "knowledge_cut": result["knowledge_cut"], "subject_time": {"kind": "POINT", "at": point(50)},
        "query": {"kind": "TIMELINE", "subject_ids": [f["ids"]["sword"]], "entry_kinds": ["PLAN"], "time_axis": "TARGET", "include_inactive": True},
        "page_size": 50, "cursor": None}
    answer = WorldQueryService(k).query(f["principal"], request)
    assert answer["payload"]["entries"][0]["entry_kind"] == "PLAN"
    actor = k.issue_grant(f["principal"], f["world_ref"]["work_id"], role_id="character_actor", actor_id=f["ids"]["protagonist"],
        capabilities=["READ", "ARTIFACT_WRITE"], planes=["BELIEF"], max_story_time=point(100))["principal"]
    with pytest.raises(DomainError) as denied:
        s.get_plan(actor, f["world_ref"]["work_id"], ref)
    assert denied.value.code == "VIEW_DENIED"
    changed = deepcopy(plan); changed["nodes"][0]["goal"] = "不同内容"
    with pytest.raises(DomainError) as idem:
        s.save_plan(f["principal"], changed, "plan:" + plan["plan_revision_id"])
    assert idem.value.code == "IDEMPOTENCY_MISMATCH"


def test_destroyed_future_prerequisite_fences_immediately_then_replans_locally(kernel_env):
    k = kernel_env["kernel"]; f = load_fixture(k); s = PlanningService(k)
    plan, ref = make_plan(s, f)
    s.adopt_plan(f["principal"], f["world_ref"], ref, None, "initial-adopt")
    affected = task_with_plan(k, f, ref); unaffected = task_with_plan(k, f, ref)
    s.bind_task(f["principal"], affected["task_id"], affected["generation"], ref, [plan["nodes"][1]["node_id"]], "bind-affected")
    s.bind_task(f["principal"], unaffected["task_id"], unaffected["generation"], ref, [plan["nodes"][2]["node_id"]], "bind-unaffected")
    accepted = run_command(k, f["principal"], f["world_ref"], "DESTROY_ITEM", {"item_id": f["ids"]["sword"], "at": point(40)})
    wr = accepted["world_ref"]
    grant = k.issue_grant(f["principal"], wr["work_id"], role_id="author_agent",
        capabilities=["READ", "PLAN_READ", "ARTIFACT_WRITE"], planes=["PLAN", "WORLD"], max_story_time=FULL_STORY)
    runtime = McpRuntime(k, grant["principal"], AuthorDeskBinding(wr["work_id"], wr["branch_id"]))
    candidate = {**plan, "prior_plan_ref": ref, "plan_revision_id": uid(), "input_world_ref": wr}
    preview = invoke_bound_tool(runtime, "nf_world_draft_plan_preview", {"plan": candidate}, transport="mcp")
    assert preview["findings"] == [{"node_id": plan["nodes"][0]["node_id"],
                                  "condition": plan["nodes"][0]["hard_preconditions"][0], "status": "BROKEN"}]
    assert preview["impact"]["blocked"] == sorted(node["node_id"] for node in plan["nodes"][:2])
    assert preview["world_effects_applied"] == 0
    submit = {"plan": candidate, "idempotency_key": "author-plan-preview"}
    endpoint = f"/api/v1/works/{wr['work_id']}/branches/{wr['branch_id']}/world-draft/plan_submit"
    page = TestClient(create_app(k)).post(endpoint, json=submit,
                                          headers={"Authorization": f"Bearer {grant['token']}"})
    assert page.status_code == 200
    assert page.json() == invoke_bound_tool(runtime, "nf_world_draft_plan_submit", submit, transport="mcp")
    assert page.json()["review"] == preview
    assert page.json()["status"] == "CHECK_FAILED" and page.json()["artifact_ref"] is None
    candidate["nodes"] = [{**candidate["nodes"][0], "status": "PROPOSED"}, *candidate["nodes"][1:]]
    dependency_only = invoke_bound_tool(runtime, "nf_world_draft_plan_submit",
                                        {**submit, "idempotency_key": "blocked-dependency"}, transport="mcp")
    assert dependency_only["status"] == "CHECK_FAILED"
    assert dependency_only["review"]["invalid_viability_claims"] == [candidate["nodes"][1]["node_id"]]
    with pytest.raises(DomainError, match="hard prerequisite") as invalid:
        s.save_plan(f["principal"], candidate, "direct-blocked-dependency")
    assert invalid.value.code == "PLAN_PRECONDITION_FAILED"
    for status in ("BLOCKED", "ABANDONED"):
        declared = deepcopy(candidate)
        declared["nodes"][0].update(status=status, hard_preconditions=[])
        result = invoke_bound_tool(runtime, "nf_world_draft_plan_preview", {"plan": declared}, transport="mcp")
        assert result["findings"] == []
        assert result["invalid_viability_claims"] == [declared["nodes"][1]["node_id"]]
    candidate["nodes"][1]["status"] = "PROPOSED"
    stored = invoke_bound_tool(runtime, "nf_world_draft_plan_submit", {**submit, "idempotency_key": "proposed"}, transport="mcp")
    assert stored["status"] == "SAVED_CANDIDATE" and stored["review"]["findings"] == preview["findings"]
    with k.db.uow(write=False) as r:
        current_task = r.one("tasks", {"task_id": affected["task_id"]})
        with pytest.raises(DomainError) as stale:
            validate_task_plan_binding(r, k, current_task)
        assert stale.value.code == "STALE_PLAN"
        validate_task_plan_binding(r, k, r.one("tasks", {"task_id": unaffected["task_id"]}))
    replacements = deepcopy(plan["nodes"][:2])
    for node in replacements:
        node.update(status="PROPOSED", hard_preconditions=[], goal="承认失剑，花费时间向旧友说明来意")
    request = {"schema_version": "2.1", "prior_plan_ref": ref, "input_world_ref": accepted["world_ref"], "replacements": replacements,
        "additional_nodes": [], "additional_dependencies": [], "decision": {"reason": "保留失剑后果与时间代价", "considered_options": [
            {"option_id": uid(), "summary": "绕行求证", "disposition": "SELECTED", "reason": "仍尊重历史损失"},
            {"option_id": uid(), "summary": "复活原剑", "disposition": "REJECTED", "reason": "违反已接受世界后果"}]}}
    result = s.replan(f["principal"], request, "replan")
    assert result == s.replan(f["principal"], request, "replan")
    revised = s.get_plan(f["principal"], f["world_ref"]["work_id"], result["plan_ref"])
    assert revised["nodes"][2] == plan["nodes"][2]
    assert revised["volume_contract_ref"] == plan["volume_contract_ref"]
    adoption = s.adopt_plan(f["principal"], accepted["world_ref"], result["plan_ref"], ref, "re-adopt")
    assert adoption["fenced_task_ids"] == [affected["task_id"]]
    assert k.get_task(f["principal"], affected["task_id"])["state"] == "STALE"
    assert k.get_task(f["principal"], unaffected["task_id"])["state"] == "RUNNING"
    with k.db.uow(write=False) as r:
        assert k.head(r, f["world_ref"]["work_id"]) == accepted["world_ref"]
        validate_task_plan_binding(r, k, r.one("tasks", {"task_id": unaffected["task_id"]}))


def temporal_candidate(kernel):
    case = fixture_definition("r1_sword")
    ids, genesis = case["ids"], case["genesis"]
    rule = uid()
    genesis["entities"][rule] = {"entity_id": rule, "entity_kind": "KNOWLEDGE", "name": "北岸盘验令",
                                "created_at": point(1)}
    genesis["relations"].append({"subject_id": ids["north"], "predicate": "governed_by",
                                 "object_value": entity_value(rule),
                                 "valid_time": {"start": point(10), "end": point(30), "bounds": "[)"}})
    genesis["cognitions"].append({"record_id": uid(), "actor_id": ids["friend"], "record_kind": "BELIEF",
                                 "statement": "主人公去了南岸。", "acquired_at": point(10), "evidence_refs": [],
                                 "subject_id": ids["protagonist"], "predicate": "located_in",
                                 "object_value": entity_value(ids["south"])})
    frontiers = {**case["frontiers"], rule: point(90)}
    for name in ("protagonist", "friend", "rival", "north", "warehouse", "grain"):
        frontiers[ids[name]] = point(90)
    fixture = {**case, **kernel.bootstrap_work("时序规划核对", genesis, frontiers=frontiers)}
    accepted = run_command(kernel, fixture["principal"], fixture["world_ref"], "DESTROY_ITEM",
                           {"item_id": ids["sword2"], "at": point(40)})
    world = fixture["world_ref"] = accepted["world_ref"]
    with kernel.db.uow(write=False) as repo:
        (occurrence, event_version), = kernel.revision(repo, world)["selection"].items()
    event = {"occurrence_id": occurrence, "event_version_id": event_version}
    plan, _ = make_plan(PlanningService(kernel), fixture)
    location = {"subject_id": ids["protagonist"], "predicate": "located_in", "at": point(20),
                "expected_value": entity_value(ids["south"])}
    belief = {"kind": "BELIEF_EQUALS", **location, "actor_id": ids["friend"], "intent": "INTENTIONAL_MISBELIEF"}
    law = {"kind": "RULE_IN_FORCE", "subject_id": ids["north"], "rule_id": rule, "at": point(20)}
    before = {"kind": "EVENT_BEFORE", "event_ref": event, "before": point(40)}
    conditions = {
        "事件太晚": before,
        "先失剑再赴约": {**before, "before": point(41)},
        "角色有意误信": belief,
        "误把角色猜测当实情": {**belief, "intent": "ACCURATE"},
        "角色知情证据缺失": {**belief, "actor_id": ids["rival"]},
        "有效的北岸规则": law,
        "援引已失效规则": {**law, "at": point(30)},
        "到错地点": {"kind": "STATE_EQUALS", **location},
        "缺少粮食": {"kind": "RESOURCE_AT_LEAST", "account_id": ids["warehouse"], "resource_id": ids["grain"],
                     "unit": "bag", "quantity": "150", "at": point(20)},
    }
    nodes = [make_node(ids["protagonist"], condition=condition, goal=goal) for goal, condition in conditions.items()]
    dependent = make_node(ids["friend"], goal="依赖未证实的知情")
    plan = {**plan, "plan_revision_id": uid(), "nodes": [*nodes, dependent], "dependencies": [
        {"source_node_id": nodes[4]["node_id"], "target_node_id": dependent["node_id"],
         "kind": "HARD_PREREQUISITE", "reason": "后续行动以角色知情为前提"},
    ]}
    permissions = {"role_id": "author_agent", "capabilities": ["READ", "PLAN_READ", "ARTIFACT_WRITE"],
                   "max_story_time": FULL_STORY}
    editor = kernel.issue_grant(fixture["principal"], world["work_id"], planes=["PLAN", "WORLD", "BELIEF"], **permissions)
    limited = kernel.issue_grant(fixture["principal"], world["work_id"], planes=["PLAN", "WORLD"], **permissions)
    return world, editor, plan, limited


def test_temporal_plan_checks_match_gui_transport_and_preserve_misbelief(kernel_env):
    kernel = kernel_env["kernel"]
    world, editor, plan, limited = temporal_candidate(kernel)
    runtime = McpRuntime(kernel, editor["principal"], AuthorDeskBinding(world["work_id"], world["branch_id"]))
    request = {"plan": plan}
    result = invoke_bound_tool(runtime, "nf_world_draft_plan_preview", request, transport="mcp")
    client = TestClient(create_app(kernel))
    base = f"/api/v1/works/{world['work_id']}/branches/{world['branch_id']}/world-draft"
    headers = {"Authorization": f"Bearer {editor['token']}"}
    assert client.post(base + "/plan_preview", json=request, headers=headers).json() == result
    with pytest.raises(DomainError) as denied:
        PlanningService(kernel).save_plan(limited["principal"], plan, "unauthorized-belief")
    assert denied.value.code == "VIEW_DENIED"
    hidden = client.post(base + "/plan_preview", json=request,
                         headers={"Authorization": f"Bearer {limited['token']}"})
    assert hidden.status_code == 403 and hidden.json()["code"] == "VIEW_DENIED"
    assert {result["node_titles"][check["node_id"]]: check["outcome"] for check in result["checks"]} == {
        "事件太晚": "CONFLICT", "先失剑再赴约": "SUPPORTED", "角色有意误信": "INTENTIONAL_MISBELIEF",
        "误把角色猜测当实情": "CONFLICT", "角色知情证据缺失": "EVIDENCE_GAP",
        "有效的北岸规则": "SUPPORTED", "援引已失效规则": "CONFLICT", "到错地点": "CONFLICT", "缺少粮食": "CONFLICT",
    }
    assert result["impact"]["required_review"] == sorted(node["node_id"] for node in (plan["nodes"][4], plan["nodes"][-1]))
    submit = {**request, "idempotency_key": "temporal-plan"}
    refused = client.post(base + "/plan_submit", json=submit, headers=headers).json()
    assert refused == invoke_bound_tool(runtime, "nf_world_draft_plan_submit", submit, transport="mcp")
    assert refused == {"status": "CHECK_FAILED", "artifact_ref": None, "review": result}
    for node in plan["nodes"][:-1]:
        if node["node_id"] in result["invalid_viability_claims"]:
            node["status"] = "PROPOSED"
    unproven = invoke_bound_tool(runtime, "nf_world_draft_plan_submit",
                                 {**submit, "idempotency_key": "dependent-review"}, transport="mcp")
    assert unproven["review"]["invalid_viability_claims"] == [plan["nodes"][-1]["node_id"]]
    declaration = deepcopy(plan)
    declaration["nodes"][4].update(status="REVIEW_REQUIRED", hard_preconditions=[])
    still_unproven = invoke_bound_tool(runtime, "nf_world_draft_plan_preview", {"plan": declaration}, transport="mcp")
    assert still_unproven["invalid_viability_claims"] == [declaration["nodes"][-1]["node_id"]]
    plan["nodes"][-1]["status"] = "PROPOSED"
    stored = invoke_bound_tool(runtime, "nf_world_draft_plan_submit",
                               {**submit, "idempotency_key": "candidate-with-checks"}, transport="mcp")
    assert stored["status"] == "SAVED_CANDIDATE" and stored["review"]["world_effects_applied"] == 0
    args = {"section": "MANUSCRIPT", "topic": "planning.candidate", "scope": "CANON_LINEAGE"}
    published = invoke_bound_tool(runtime, "nf_world_draft_history", args)["entries"]
    source = next(item for item in published if item["revision_ref"] == stored["artifact_ref"])
    assert source["can_read_evidence"]
    limited_runtime = McpRuntime(kernel, limited["principal"], runtime.binding)
    rows = invoke_bound_tool(limited_runtime, "nf_world_draft_history", args)["entries"]
    restricted = next(item for item in rows if item["event_id"] == source["event_id"])
    assert "can_read_evidence" not in restricted
    with pytest.raises(DomainError) as protected_evidence:
        invoke_bound_tool(limited_runtime, "nf_world_draft_evidence", {"event_id": source["event_id"]})
    assert protected_evidence.value.code == "VIEW_DENIED"
    with kernel.db.uow(write=False) as repo:
        assert kernel.head(repo, world["work_id"], world["branch_id"]) == world


def test_plan_cannot_claim_unaccepted_outcomes_or_stale_adoption(kernel_env):
    k = kernel_env["kernel"]; f = load_fixture(k); s = PlanningService(k)
    plan, ref = make_plan(s, f)
    fake = deepcopy(plan); fake["plan_revision_id"] = uid()
    fake["nodes"][0].update(status="REALIZED", fulfillment_event_refs=[{"occurrence_id": uid(), "event_version_id": uid()}])
    with pytest.raises(DomainError) as invalid:
        s.save_plan(f["principal"], fake, "false-realized")
    assert invalid.value.code == "INVALID_EVIDENCE"
    run_command(k, f["principal"], f["world_ref"], "DESTROY_ITEM", {"item_id": f["ids"]["sword"], "at": point(40)})
    with pytest.raises(DomainError) as stale:
        s.adopt_plan(f["principal"], f["world_ref"], ref, None, "stale-adopt")
    assert stale.value.code == "HEAD_CONFLICT"


@pytest.mark.concurrency
def test_two_concurrent_first_plan_selections_have_one_winner(kernel_env):
    k = kernel_env["kernel"]; f = load_fixture(k); s = PlanningService(k)
    plan, ref = make_plan(s, f)
    second = deepcopy(plan); second["plan_revision_id"] = uid(); second["nodes"][0]["goal"] = "另一种候选表达"
    other = s.save_plan(f["principal"], second, "second")

    def select(ref, key):
        try:
            return s.adopt_plan(f["principal"], f["world_ref"], ref, None, key)
        except DomainError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(select, candidate, key) for candidate, key in [(ref, "one"), (other, "two")]]
        results = [future.result() for future in futures]
    assert sum(isinstance(result, dict) for result in results) == 1
    assert "PLAN_SELECTION_CONFLICT" in results


@pytest.mark.concurrency
def test_same_volume_selections_and_manifests_are_isolated_by_branch(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    principal, original = fixture["principal"], fixture["world_ref"]
    service = PlanningService(kernel)
    plan, original_ref = make_plan(service, fixture)
    volume = plan["volume_id"]
    original_adoption = service.adopt_plan(principal, original, original_ref, None, "first-main")
    task = task_with_plan(kernel, fixture, original_ref)
    service.bind_task(principal, task["task_id"], task["generation"], original_ref,
                      [plan["nodes"][2]["node_id"]], "keep-main-bound")

    # Simulate restoring selection rows written before branch keys were introduced.
    with kernel.db.uow() as repo:
        for kind in ("PLAN", "PLAN_MANIFEST"):
            repo.change("selections", {"work_id": original["work_id"],
                                       "selection_kind": service.branch_selection_key(original, volume, kind)},
                        {"selection_kind": f"{kind}:{volume}"})

    fork = kernel.fork(principal, original, "CANDIDATE", "separate-volume-selection")
    fork_contract = volume_payload({**fixture, "world_ref": fork})
    fork_contract["volume_id"] = volume
    contract_ref = service.save_volume_contract(principal, fork_contract, "fork-contract")
    variant = {**deepcopy(plan), "input_world_ref": fork, "plan_id": uid(), "plan_revision_id": uid(),
               "volume_contract_ref": contract_ref}
    variant["nodes"][0]["goal"] = "同卷另一条轨迹"
    variant_ref = service.save_plan(principal, variant, "fork-variant")
    assert service.preview_plan(principal, variant)["selected_plan_ref"] is None
    assert service.preview_plan(principal, plan)["selected_plan_ref"] == original_ref
    with kernel.db.uow(write=False) as repo:
        assert service.selected_manifest(repo, original, volume) == original_adoption["plan_manifest_ref"]
        assert service.selected_manifest(repo, fork, volume) is None

    next_main = {**deepcopy(plan), "plan_revision_id": uid(), "prior_plan_ref": original_ref}
    next_main["nodes"][0]["goal"] = "主线只更新第一场"
    next_ref = service.save_plan(principal, next_main, "next-main")
    fork_request = {"world_ref": fork, "plan_ref": variant_ref, "expected_plan_ref": None,
                    "idempotency_key": "first-fork"}
    fork_operator = McpRuntime(kernel, principal, ProjectBinding(fork["work_id"], fork["branch_id"]))
    with pytest.raises(DomainError) as denied:
        invoke_bound_tool(fork_operator, "nf_project_plan_adopt", {**fork_request, "world_ref": original})
    assert denied.value.code == "VIEW_DENIED"
    invoke_bound_tool(fork_operator, "nf_project_branch_archive", {
        "archived": True, "expected_version": 0, "idempotency_key": "archive-fork-before-approval",
    })
    with pytest.raises(DomainError) as archived:
        invoke_bound_tool(fork_operator, "nf_project_plan_adopt", fork_request)
    assert archived.value.code == "BRANCH_ARCHIVED"
    invoke_bound_tool(fork_operator, "nf_project_branch_archive", {
        "archived": False, "expected_version": 1, "idempotency_key": "open-fork-before-approval",
    })
    with ThreadPoolExecutor(max_workers=2) as pool:
        main_future = pool.submit(service.adopt_plan, principal, original, next_ref, original_ref, "second-main")
        fork_future = pool.submit(invoke_bound_tool, fork_operator, "nf_project_plan_adopt", fork_request)
        main_result, fork_result = main_future.result(), fork_future.result()
    with kernel.db.uow(write=False) as repo:
        assert service.selected_plan(repo, original, volume) == next_ref
        assert service.selected_plan(repo, fork, volume) == variant_ref
        assert service.selected_manifest(repo, original, volume) == main_result["plan_manifest_ref"]
        assert service.selected_manifest(repo, fork, volume) == fork_result["plan_manifest_ref"]
        validate_task_plan_binding(repo, kernel, repo.one("tasks", {"task_id": task["task_id"]}))
    assert service.adopt_plan(principal, original, original_ref, None, "first-main") == original_adoption


def test_existing_policy_required_for_protected_commitments(kernel_env):
    k = kernel_env["kernel"]; f = load_fixture(k); s = PlanningService(k)
    volume = volume_payload(f)
    volume["protected_commitments"] = [{"commitment_id": uid(), "description": "任何剧情都必须成功",
                                       "policy_ref": "invented-grant", "evidence_refs": []}]
    with pytest.raises(DomainError) as denied:
        s.save_volume_contract(f["principal"], volume, "invented-policy")
    assert denied.value.code == "VIEW_DENIED"
