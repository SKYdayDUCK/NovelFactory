"""Workspace backup shares durable receipts across the HTTP and MCP boundaries."""

from dataclasses import replace
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.kernel import Kernel
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.application.workspace_backup import WorkspaceBackupBinding, WorkspaceBackupDesk
from novel_factory.fixtures import create_bound_task, load_fixture, point
from novel_factory.infrastructure.database import Database, tables
from novel_factory.infrastructure.objects import ObjectStore
from novel_factory.infrastructure.online_backup import OnlineBackupService
from novel_factory.infrastructure import recovery
from novel_factory.interfaces.bindings import runtime_from_config
from novel_factory.interfaces.http import create_app
from novel_factory.orchestration.tasks import TaskService


def test_workspace_backup_shared_receipts_and_isolated_restore(kernel_env, tmp_path, monkeypatch):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    work, branch = (fixture["world_ref"][key] for key in ("work_id", "branch_id"))
    principal = fixture["principal"]
    editor = kernel.issue_grant(principal, work, role_id="human_editor",
                                capabilities=["READ", "ARTIFACT_WRITE"], planes=["PLAN"], max_story_time=FULL_STORY)
    author = WorldDraftService(kernel, editor["principal"], work, branch)
    scene_id = str(uuid4())
    author.submit(fixture["world_ref"], None, {"premise": "山外的路可以回溯。"}, "设定验收", "backup-world")
    author.submit(fixture["world_ref"], None, {
        "scene_text": "山路上有两道脚印。",
        "placement": {"volume": 1, "chapter": 1, "position": 1, "title": "前路"},
    }, "正文验收", "backup-scene", scene_id=scene_id)
    task = create_bound_task(kernel, principal, fixture["world_ref"], point(1))
    source = author.read(scene_id=scene_id, include_world_draft=True)
    history = author.history()["entries"]
    target_name = "nf_backup_" + uuid4().hex[:16]
    target_url = make_url(kernel_env["url"]).set(database=target_name).render_as_string(hide_password=False)
    with kernel_env["admin"].connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{target_name}"'))

    root = tmp_path / "backup"
    binding = WorkspaceBackupBinding(principal, work, branch, root, restore_database_url=target_url)
    runtime = runtime_from_config({
        "token": fixture["token"], "database_url": kernel_env["url"], "object_root": str(kernel.objects.root),
        "binding": {
            "mode": "workspace_backup", "grant_id": principal.grant_id, "principal_id": principal.principal_id,
            "work_id": work, "branch_id": branch, "root": str(root), "restore_database_url": target_url,
        },
    })
    headers = {"Authorization": "Bearer " + fixture["token"]}
    entered, proceed = Event(), Event()
    original = OnlineBackupService.create

    def hold_backup(service, destination):
        entered.set()
        if not proceed.wait(10):
            raise RuntimeError("Test did not release backup")
        return original(service, destination)

    monkeypatch.setattr(OnlineBackupService, "create", hold_backup)

    def mcp(action, **payload):
        return invoke_bound_tool(runtime, "nf_workspace_backup_" + action, payload, transport="mcp")

    client = TestClient(create_app(kernel, workspace_backup_binding=binding))

    def call(action, status=200, **payload):
        response = client.post("/api/v1/workspace-backup/" + action, json=payload, headers=headers)
        assert response.status_code == status, response.json()
        return response.json()

    def complete(job, terminal=("COMPLETE", "FAILED")):
        deadline = monotonic() + 35
        while job["status"] == "RUNNING" and monotonic() < deadline:
            sleep(.12)
            job = call("read", job_id=job["job_id"])
        assert job["status"] in terminal, job
        return job

    try:
        assert set(runtime.available_tools()) == {
            "nf_workspace_backup_" + action for action in ("list", "read", "start", "resume")
        }
        forbidden = client.post("/api/v1/workspace-backup/list", json={},
                                headers={"Authorization": "Bearer " + editor["token"]})
        assert forbidden.status_code == 403
        service = WorkspaceBackupDesk(kernel, principal, binding)
        service.list()
        lost = str(uuid4())
        service._write({"job_id": lost, "status": "RUNNING", "operation": "CREATE", "attempt": 1, "queued_at": "2026-01-01"})
        with TestClient(create_app(kernel, workspace_backup_binding=replace(binding, restore_database_url=None))) as unrestorable:
            listing = unrestorable.post("/api/v1/workspace-backup/list", json={}, headers=headers)
            assert listing.json()["restore_configured"] is False
        create_request = {"operation": "CREATE", "idempotency_key": "archive-original"}
        archived = call("start", **create_request)
        try:
            assert entered.wait(5)
            assert mcp("start", **create_request) == archived
            assert mcp("read", job_id=lost)["status"] == "INTERRUPTED"
            assert call("read", job_id=archived["job_id"])["status"] == "RUNNING"
        finally:
            proceed.set()
        archived = complete(archived)
        assert archived["status"] == "COMPLETE", archived
        archive_id = archived["job_id"]
        verified = complete(mcp("start", operation="VERIFY", idempotency_key="verify-one", backup_job_id=archive_id))
        assert verified["result"] == archived["result"]
        original_fence = recovery.fence_recovered_tasks

        def interrupt(engine, objects, **kwargs):
            raise SystemExit("Simulated process exit before updating task generations")

        monkeypatch.setattr(recovery, "fence_recovered_tasks", interrupt)
        restoration = call("start", operation="RESTORE", idempotency_key="restore-one", backup_job_id=archive_id)
        interrupted = complete(restoration, terminal=("INTERRUPTED",))
        monkeypatch.setattr(recovery, "fence_recovered_tasks", original_fence)
        restored = complete(mcp("resume", job_id=interrupted["job_id"]))
        assert restored["attempt"] == 2 and restored["job_id"] == restoration["job_id"]
        assert restored["result"]["snapshot_equal_before_fencing"]
        assert restored["result"]["tables_verified"] == archived["result"]["table_count"]
        assert restored["result"]["fenced_tasks"] >= 1
        assert mcp("list") == call("list")
        db = Database(target_url)
        try:
            objects = ObjectStore(root / "restored-objects" / restored["job_id"] / "1")
            recovered = WorldDraftService(Kernel(db, objects), editor["principal"], work, branch)
            assert recovered.read(scene_id=scene_id, include_world_draft=True) == source
            assert recovered.history()["entries"] == history
            after = TaskService(db.engine, tables, objects).get(task["task_id"])
            assert after["world_ref"] == task["world_ref"] and after["generation"] > task["generation"]
        finally:
            db.close()
        nonempty = complete(mcp("start", operation="RESTORE", idempotency_key="restore-two", backup_job_id=archive_id))
        assert nonempty["error_code"] == "RESTORE_TARGET_NOT_EMPTY"
        for _ in range(25):
            service._write({"job_id": str(uuid4()), "status": "COMPLETE", "operation": "VERIFY",
                            "attempt": 1, "queued_at": "2099-01-01"})
        assert all(job["job_id"] != archive_id for job in call("list")["jobs"])
        archives = mcp("list", archives_only=True, limit=1)
        assert archives["jobs"][0]["job_id"] == archive_id
        assert archives["next_cursor"] is None
    finally:
        proceed.set()
        client.close()
        runtime.kernel.db.close()
        with kernel_env["admin"].connect() as connection:
            connection.execute(text(f'DROP DATABASE "{target_name}" WITH (FORCE)'))
