from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text

from novel_factory.application.author_workflow import RECENT_TASK_LIMIT, author_workflow_status
from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.mcp_runtime import McpRuntime, ProjectBinding
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.domain.errors import DomainError
from novel_factory.fixtures import create_bound_task, load_fixture, point
from novel_factory.orchestration import dispatch
from novel_factory.orchestration.workflow import WorkflowService

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def _desk(kernel, fixture, *, role="author_agent", cutoff=FULL_STORY, capabilities=("READ",)):
    work, branch = (fixture["world_ref"][key] for key in ("work_id", "branch_id"))
    principal = kernel.issue_grant(
        fixture["principal"], work, role_id=role, planes=["PLAN"],
        branch_ids=[branch], capabilities=list(capabilities), max_story_time=cutoff,
    )["principal"]
    return WorldDraftService(kernel, principal, work, branch)


def _new_task(kernel, owner, world_ref, *, state="READY"):
    task_id = str(uuid4())
    spec = {
        "schema_version": "2.0", "task_id": task_id, "generation": 0,
        "role_id": "control_operator", "task_kind": "scene_draft", "state": state,
        "world_ref": world_ref, "story_time": point(1), "context_bundle_id": None,
        "dependency_fingerprint": None, "policy_version": "nf-policy-1",
        "runtime_contract_version": "1" * 64, "capability_grant_id": owner.grant_id,
        "input_artifacts": [], "budget": {"currency": "USD", "max_amount": "1", "token_budget": 500},
        "wall_deadline": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }
    kernel.create_task(owner, spec, task_id)
    return task_id


def test_project_operator_cancels_only_its_bound_task_generation(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world, owner = fixture["world_ref"], fixture["principal"]
    other = kernel.fork(owner, world, "CANDIDATE", "operator-test-branch")
    own = _new_task(kernel, owner, world)
    outside = _new_task(kernel, owner, other)
    runtime = McpRuntime(kernel, owner, ProjectBinding(world["work_id"], world["branch_id"]))
    args = {"task_id": own, "generation": 0, "idempotency_key": "test-cancel", "reason": "暂停此场"}
    with pytest.raises(DomainError) as denied:
        invoke_bound_tool(runtime, "nf_project_task_cancel", {**args, "task_id": outside})
    assert denied.value.code == "VIEW_DENIED"
    cancelled = invoke_bound_tool(runtime, "nf_project_task_cancel", args)
    assert cancelled["status"] == "CANCELLED"
    assert invoke_bound_tool(runtime, "nf_project_task_cancel", args) == cancelled
    with kernel.db.uow(write=False) as repo:
        assert repo.one("tasks", {"task_id": outside})["state"] == "READY"


def test_branch_intake_and_priority_control_real_admission(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world, owner = fixture["world_ref"], fixture["principal"]
    work, branch = world["work_id"], world["branch_id"]
    other = kernel.fork(owner, world, "CANDIDATE", "still-open-queue")
    desk = _desk(kernel, fixture)
    binding = ProjectBinding(work, branch)
    admin = McpRuntime(kernel, owner, binding)
    reader = McpRuntime(kernel, desk.principal, binding)
    running = _new_task(kernel, owner, world)
    first = _new_task(kernel, owner, world)
    later = _new_task(kernel, owner, world)
    outside = _new_task(kernel, owner, other)
    claimed = kernel.claim_task(owner, "continuing-worker", task_id=running)
    assert claimed["generation"] == 1

    tool = "nf_project_queue_intake"
    args = {"paused": True, "expected_version": 0}
    with pytest.raises(DomainError) as denied:
        invoke_bound_tool(reader, tool, {**args, "idempotency_key": "denied-pause"})
    assert denied.value.code == "VIEW_DENIED"
    barrier = Barrier(2)

    def change(key):
        barrier.wait(timeout=10)
        try:
            return key, invoke_bound_tool(admin, tool, {**args, "idempotency_key": key})
        except DomainError as error:
            return key, error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = dict(pool.map(change, ["pause-a", "pause-b"]))
    assert list(outcomes.values()).count("CONFLICT") == 1
    pause_key, paused = next((key, value) for key, value in outcomes.items() if isinstance(value, dict))
    assert paused == {"work_id": work, "branch_id": branch, "paused": True, "version": 1}
    assert invoke_bound_tool(admin, tool, {**args, "idempotency_key": pause_key}) == paused

    priority = "nf_project_task_priority"
    promote = {"task_id": later, "generation": 0, "priority": 1,
               "expected_version": 0, "idempotency_key": "promote"}
    with pytest.raises(DomainError) as outside_scope:
        invoke_bound_tool(admin, priority, {**promote, "task_id": outside})
    assert outside_scope.value.code == "VIEW_DENIED"
    assert invoke_bound_tool(admin, priority, promote)["priority"] == 1
    with pytest.raises(DomainError) as stale:
        invoke_bound_tool(admin, priority, {**promote, "priority": -1, "idempotency_key": "stale-priority"})
    assert stale.value.code == "CONFLICT"
    with kernel.db.uow() as repo:
        for item in (first, later):
            repo.add("supervisor_jobs", {
                "task_id": item, "config": {"grant_epoch": 0, "policy_version": "nf-policy-1"},
            })
        assert dispatch.next_job(repo.conn, work, branch) is None
    assert kernel.claim_task(owner, "waiting-worker", task_id=first) is None
    assert kernel.claim_task(owner, "other-worker", task_id=outside)["state"] == "RUNNING"
    assert kernel.get_task(owner, running)["state"] == "RUNNING"
    assert author_workflow_status(desk)["queue"] == {
        "paused": True, "version": 1, "archived": False, "branch_kind": "CANON",
    }

    reopened = invoke_bound_tool(admin, tool, {"paused": False, "expected_version": 1,
                                             "idempotency_key": "open"})
    assert reopened["paused"] is False and reopened["version"] == 2
    with kernel.db.uow() as repo:
        assert dispatch.next_job(repo.conn, work, branch) == later
    assert kernel.claim_task(owner, "waiting-worker")["task_id"] == later
    assert author_workflow_status(desk)["queue"]["version"] == 2


def test_author_queue_uses_durable_waits_and_editorial_blockers(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world, owner = fixture["world_ref"], fixture["principal"]
    desk = _desk(kernel, fixture)
    work, branch = desk.work_id, desk.branch_id
    idle = author_workflow_status(desk)
    assert idle["workflow_state"] == "IDLE" and idle["recent_tasks"] == []
    other = kernel.fork(owner, world, "CANDIDATE", "separate-queue")
    outside = _new_task(kernel, owner, other)
    ready = _new_task(kernel, owner, world)
    blocked = _new_task(kernel, owner, world, state="BLOCKED")
    review = create_bound_task(kernel, owner, world, point(1))
    with kernel.db.uow() as repo:
        repo.add("supervisor_jobs", {
            "task_id": blocked,
            "config": {"production_node": "draft:internal-node", "prompt": "private model prompt"},
        })
        repo.change("tasks", {"task_id": review["task_id"]}, {"state": "WAITING_REVIEW"})
        repo.outbox(
            "supervisor.editorial.delivery", "task", review["task_id"],
            {"reason": "AUTHOR_DECISION_REQUIRED", "status": "WAITING_REVIEW",
             "internal_notes": "private review material"},
            f"editorial:{review['task_id']}:{review['generation']}",
        )
    workflow = WorkflowService(kernel.tasks)
    scope = {"work_id": work, "branch_id": branch,
             "authorize_in_tx": lambda conn: None}
    workflow.wait(blocked, 0, [ready], mode="AND", **scope)

    summary = workflow.status(**scope)
    result = author_workflow_status(desk)
    assert result["work_id"] == work and result["branch_id"] == branch
    assert {key: result[key] for key in summary} == summary
    assert result["counts"] == {"READY": 1, "WAITING": 1, "WAITING_REVIEW": 1, "RUNNING": 0}
    assert result["pending_author_approval_count"] == 1
    assert result["blockers"] == {"WAITING": 1, "WAITING_REVIEW": 1}
    rows = {row["task_id"]: row for row in result["recent_tasks"]}
    assert set(rows) == {ready, blocked, review["task_id"]} and outside not in rows
    assert not result["recent_tasks_truncated"]
    assert rows[blocked] == {
        "task_id": blocked, "task_kind": "scene_draft", "role_id": "control_operator",
        "state": "BLOCKED", "generation": 0, "stage": "draft",
        "priority": 0, "priority_version": 0,
        "updated_at": rows[blocked]["updated_at"], "blocker_reason": "DEPENDENCY_WAIT",
        "blocked_since": rows[blocked]["blocked_since"], "retry_not_before": None,
    }
    assert datetime.fromisoformat(rows[blocked]["blocked_since"]).tzinfo is not None
    assert rows[review["task_id"]]["blocker_reason"] == "AUTHOR_DECISION_REQUIRED"
    assert rows[ready]["blocked_since"] is None
    assert "private" not in repr(result) and "internal-node" not in repr(result)
    assert workflow.status(**scope) == summary

    for restricted in (
        _desk(kernel, fixture, role="reviewer"),
        _desk(kernel, fixture, cutoff=point(8)),
        _desk(kernel, fixture, capabilities=("ARTIFACT_WRITE",)),
        WorldDraftService(kernel, desk.principal, work, other["branch_id"]),
    ):
        with pytest.raises(DomainError) as denied:
            author_workflow_status(restricted)
        assert denied.value.code == "VIEW_DENIED"
    kernel.revoke_grant(owner, desk.principal.grant_id)
    with pytest.raises(DomainError) as revoked:
        author_workflow_status(desk)
    assert revoked.value.code == "VIEW_DENIED"


def test_author_queue_bounds_recent_tasks_and_displays_active_quota_cooldown(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world, owner = fixture["world_ref"], fixture["principal"]
    desk = _desk(kernel, fixture, role="human_editor")
    older = [_new_task(kernel, owner, world) for _ in range(RECENT_TASK_LIMIT)]
    task = create_bound_task(kernel, owner, world, point(1))
    task_id, generation = task["task_id"], task["generation"]
    budget = kernel.tasks.create_budget(world["work_id"], "20")
    call = kernel.tasks.reserve_call(
        task_id, generation, task["worker_id"], budget_id=budget,
        call_key="private call key", amount="0.01", request_hash="2" * 64,
    )
    attempt = call["attempt_id"]
    kernel.tasks.settle_call(attempt, state="FAILED", actual_amount="0")
    with kernel.db.uow() as repo:
        row = repo.one("tasks", {"task_id": task_id}, lock="update")
        ready = kernel.tasks._recover_task(repo.conn, row, reason="RUNTIME_CAPACITY_LIMIT")
        repo.conn.execute(text("INSERT INTO nf_runtime_unsent(attempt_id,generation) VALUES (:id,:gen)"),
                          {"id": attempt, "gen": generation})
        deadline = repo.now() + timedelta(minutes=5)
        repo.conn.execute(text("""
            INSERT INTO nf_quota_retry_deadlines(task_id,generation,attempt_id,retry_not_before)
            VALUES (:task,:gen,:attempt,:deadline)
        """), {"task": task_id, "gen": ready["generation"], "attempt": attempt, "deadline": deadline})
    result = author_workflow_status(desk)
    assert result["counts"] == {"READY": RECENT_TASK_LIMIT, "WAITING": 1, "RUNNING": 0}
    assert result["recent_tasks_truncated"]
    assert len(result["recent_tasks"]) == RECENT_TASK_LIMIT
    assert older[0] not in {row["task_id"] for row in result["recent_tasks"]}
    newest = result["recent_tasks"][0]
    assert newest["task_id"] == task_id and newest["state"] == "READY"
    assert newest["blocker_reason"] == "RUNTIME_CAPACITY_LIMIT"
    assert datetime.fromisoformat(newest["retry_not_before"]) == deadline
    assert datetime.fromisoformat(newest["blocked_since"]) < deadline
    assert attempt not in repr(result) and "private call key" not in repr(result)

    with kernel.db.uow() as repo:
        repo.conn.execute(text("""
            UPDATE nf_quota_retry_deadlines
            SET retry_not_before = statement_timestamp() - interval '1 second'
            WHERE task_id = :task
        """), {"task": task_id})
    result = author_workflow_status(desk)
    assert result["counts"] == {"READY": RECENT_TASK_LIMIT + 1, "WAITING": 0, "RUNNING": 0}
    assert result["recent_tasks"][0]["blocker_reason"] is None
