"""Workspace backup jobs for an explicitly provisioned maintenance operator."""

import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from heapq import nlargest
from pathlib import Path
from threading import Thread
from uuid import UUID, uuid5

from novel_factory.application.authorization import Principal
from novel_factory.application.kernel import require
from novel_factory.application.workspace_restore import WorkspaceSelectionRestore
from novel_factory.domain.errors import DomainError
from novel_factory.infrastructure.native_files import file_lock, publish_file
from novel_factory.infrastructure.online_backup import OnlineBackupService
from novel_factory.infrastructure.private_files import prepare_private_directory, private_temporary_file

log = logging.getLogger(__name__)
_SELECTION_OPERATIONS = {"CATALOG", "PREVIEW", "RESTORE_SELECTION"}


@dataclass(frozen=True)
class WorkspaceBackupBinding:
    principal: Principal
    work_id: str
    branch_id: str
    root: Path
    pg_bin: Path | None = None
    restore_database_url: str | None = None


def _time():
    return datetime.now(UTC).isoformat()


class WorkspaceBackupDesk:
    def __init__(self, kernel, principal, binding):
        self.kernel = kernel
        self.principal = principal
        self.binding = binding
        self.root = binding.root

    def authorize(self, repo):
        binding = self.binding
        require(self.principal == binding.principal, "VIEW_DENIED", "Workspace backup operator required")
        self.kernel.authorize(repo, self.principal, binding.work_id, "ADMIN", binding.branch_id)

    def _prepare(self):
        with self.kernel.db.uow(write=False) as repo:
            self.authorize(repo)
        prepare_private_directory(self.root)
        prepare_private_directory(self.root / "jobs")

    def _job_path(self, job_id):
        return self.root / "jobs" / f"{UUID(job_id)}.json"

    def _read(self, job_id):
        path = self._job_path(job_id)
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def _write(self, value, *, path=None):
        path = path or self._job_path(value["job_id"])
        fd, temporary = private_temporary_file(path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            publish_file(temporary, path, replace=True)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def _worker_lock(self):
        return file_lock(self.root / "worker.lock", blocking=False)

    @property
    def _active(self):
        return self.root / "active.json"

    def _archive(self, job):
        return self.root / "archives" / job["job_id"] / str(job["attempt"])

    def _summary(self, record):
        keys = ("job_id", "operation", "backup_job_id", "status", "attempt", "queued_at", "started_at",
                "finished_at", "error_code", "result")
        return {key: record[key] for key in keys if key in record}

    def _visible(self, record):
        if record["status"] != "RUNNING":
            return self._summary(record)
        active = json.loads(self._active.read_text(encoding="utf-8")) if self._active.is_file() else None
        if active != record["job_id"]:
            return {**self._summary(record), "status": "INTERRUPTED"}
        try:
            with self._worker_lock():
                return {**self._summary(record), "status": "INTERRUPTED"}
        except BlockingIOError:
            return self._summary(record)

    def list(self, limit=25, archives_only=False, after=None):
        require(after is None or archives_only, "INVALID_ARGUMENT", "The archive cursor requires archive filtering")
        self._prepare()
        with file_lock(self.root / "catalog.lock"):
            records = (json.loads(path.read_text(encoding="utf-8")) for path in (self.root / "jobs").glob("*.json"))
            def position(row):
                return row["queued_at"], row["job_id"]
            if archives_only:
                records = (record for record in records if record["operation"] == "CREATE" and record["status"] == "COMPLETE")
            if after:
                cursor = self._read(after)
                require(cursor and cursor["operation"] == "CREATE" and cursor["status"] == "COMPLETE",
                        "NOT_FOUND", "Completed managed backup unavailable")
                records = (record for record in records if position(record) < position(cursor))
            latest = nlargest(limit + int(archives_only), records, key=position)
            response = {"jobs": [self._visible(record) for record in latest[:limit]],
                        "restore_configured": self.binding.restore_database_url is not None}
            if archives_only:
                response["next_cursor"] = latest[limit - 1]["job_id"] if len(latest) > limit else None
            return response

    def read(self, job_id):
        self._prepare()
        with file_lock(self.root / "catalog.lock"):
            record = self._read(job_id)
            require(record, "NOT_FOUND", "Workspace backup job unavailable")
            return self._visible(record)

    def start(self, operation, idempotency_key, backup_job_id=None, work_ids=None, series_ids=None, preview_job_id=None):
        require(operation in {"CREATE", "VERIFY", "RESTORE"} | _SELECTION_OPERATIONS
                and (operation == "CREATE") == (backup_job_id is None),
                "INVALID_ARGUMENT", "Choose a backup for verification or isolated restoration")
        require((operation == "PREVIEW") == bool(work_ids or series_ids)
                and (operation == "RESTORE_SELECTION") == (preview_job_id is not None),
                "INVALID_ARGUMENT", "Provide a scope for preview or a completed preview for selective restoration")
        if backup_job_id is not None:
            backup_job_id = str(UUID(backup_job_id))
        request = {"operation": operation, "backup_job_id": backup_job_id}
        if operation == "PREVIEW":
            request.update(work_ids=sorted({str(UUID(value)) for value in work_ids or ()}),
                           series_ids=sorted({str(UUID(value)) for value in series_ids or ()}))
        if preview_job_id:
            request["preview_job_id"] = str(UUID(preview_job_id))
        job_id = str(uuid5(UUID(self.principal.principal_id), "workspace-backup:" + idempotency_key))
        self._prepare()
        return self._start_job(job_id, request)

    def resume(self, job_id):
        self._prepare()
        return self._start_job(str(UUID(job_id)), None)

    def _start_job(self, job_id, request):
        with file_lock(self.root / "catalog.lock"):
            prior = self._read(job_id)
            if request is None:
                require(prior and prior.get("request"), "NOT_FOUND", "Workspace backup job unavailable")
                request = prior["request"]
            if prior:
                require(prior["request"] == request, "IDEMPOTENCY_CONFLICT", "Backup command key has different inputs")
                visible = self._visible(prior)
                if visible["status"] != "INTERRUPTED":
                    return visible
            if request["operation"] in {"RESTORE"} | _SELECTION_OPERATIONS:
                require(self.binding.restore_database_url, "VIEW_DENIED", "No isolated restoration target configured")
            backup_job_id, preview_job_id = request["backup_job_id"], request.get("preview_job_id")
            archive = self._read(backup_job_id) if backup_job_id else None
            require(backup_job_id is None or (archive and archive["operation"] == "CREATE" and archive["status"] == "COMPLETE"),
                    "NOT_FOUND", "Completed managed backup unavailable")
            preview = self._read(preview_job_id) if preview_job_id else None
            require(preview_job_id is None or (preview and preview["operation"] == "PREVIEW"
                    and preview["status"] == "COMPLETE" and preview["backup_job_id"] == backup_job_id),
                    "RESTORE_PREVIEW_CONFLICT", "Use a completed preview of this backup")
            lock = self._worker_lock()
            try:
                lock.__enter__()
            except BlockingIOError:
                raise DomainError("BACKPRESSURE", "A workspace backup job is running", True, "WAIT") from None
            try:
                record = {"job_id": job_id, "request": request, **request,
                          "status": "RUNNING", "attempt": prior["attempt"] + 1 if prior else 1,
                          "queued_at": prior["queued_at"] if prior else _time(), "started_at": _time()}
                self._write(record)
                self._write(job_id, path=self._active)
                Thread(target=self._run, args=(record, archive, preview, lock), name="nf-workspace-backup").start()
            except BaseException:
                lock.__exit__(None, None, None)
                raise
            return self._summary(record)

    def _run(self, record, archive, preview, lock):
        try:
            try:
                result = self._perform(record, archive, preview)
                done = {**record, "status": "COMPLETE", "result": result}
            except Exception as error:
                code = error.code if isinstance(error, DomainError) else "BACKUP_OPERATION_FAILED"
                log.warning("Workspace backup job %s returned %s", record["job_id"], code)
                done = {**record, "status": "FAILED", "error_code": code}
            with file_lock(self.root / "catalog.lock"):
                self._write({**done, "finished_at": _time()})
        finally:
            lock.__exit__(None, None, None)

    def _perform(self, record, archive, preview):
        with self.kernel.db.uow(write=False) as repo:
            self.authorize(repo)
        service = OnlineBackupService(self.kernel.db.engine, self.kernel.objects, pg_bin=self.binding.pg_bin)
        operation = record["operation"]
        if operation == "CREATE":
            return self._manifest(service.create(self._archive(record)))
        source = self._archive(archive)
        if operation == "VERIFY":
            return self._manifest(service.verify(source, require_runtime=False))
        if operation in _SELECTION_OPERATIONS:
            return self._run_selection(service, record, source, preview)
        target = self.root / "restored-objects" / record["job_id"] / "1"
        return self._restore_result(service.restore(source, self.binding.restore_database_url, target,
                                                    operation_id=record["job_id"]))

    def _run_selection(self, service, job, source, preview):
        restore = WorkspaceSelectionRestore(service, self.binding.restore_database_url, stages=self.root / "staging")
        if job["operation"] == "CATALOG":
            return restore.catalog(source)
        if job["operation"] == "PREVIEW":
            return restore.preview(source, job["work_ids"], job["series_ids"])
        target = self.root / "restored-objects" / job["job_id"] / "1"
        restored = restore.restore(source, target, preview["result"], operation_id=job["job_id"])
        return {**self._restore_result(restored),
                **{key: restored[key] for key in ("source_backup_id", "preview_hash", "work_ids")}}

    @staticmethod
    def _restore_result(restored):
        keys = ("backup_id", "object_count", "tables_verified", "snapshot_equal_before_fencing", "interpretation_verified")
        return {**{key: restored[key] for key in keys}, "fenced_tasks": len(restored["fenced_tasks"])}

    @staticmethod
    def _manifest(manifest):
        return {"backup_id": manifest["backup_id"], "object_count": len(manifest["objects"]),
                "table_count": len(manifest["database_snapshot"]), "snapshot_at_utc": manifest["snapshot_at_utc"]}
