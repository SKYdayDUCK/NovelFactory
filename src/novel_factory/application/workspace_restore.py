"""Verified recovery of a reviewed selection into a separate empty database."""

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from novel_factory.application.kernel import require
from novel_factory.application.restore_selection import plan_restore_selection, selection_catalog
from novel_factory.domain.canonical import fingerprint
from novel_factory.domain.errors import DomainError
from novel_factory.infrastructure.backup_projection import project_staging_database, staged_scope_conflicts
from novel_factory.infrastructure.native_files import publish_file
from novel_factory.infrastructure.objects import ObjectStore, ObjectStoreError
from novel_factory.infrastructure.online_backup import OnlineBackupService
from novel_factory.infrastructure.private_files import prepare_private_directory, private_temporary_file, read_private_bytes

_STAGE_NAME = re.compile(r"nf_restore_stage_[a-f0-9]{32}")


class WorkspaceSelectionRestore:
    def __init__(self, backup, target_url, *, stages=None):
        self.backup = backup
        self.target_url = backup.validate_connection_target(target_url)
        self.stages = stages
        self.server_key = fingerprint([self.target_url.host, self.target_url.port, self.target_url.username,
                                       self.target_url.query.get("host"), self.target_url.query.get("port")])

    def _register_stage(self, name):
        if self.stages is None:
            return None
        prepare_private_directory(self.stages)
        marker = self.stages / f"{name}.json"
        fd, temporary = private_temporary_file(self.stages)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"database": name, "server": self.server_key}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            publish_file(temporary, marker, replace=False)
            ObjectStore._fsync_dir(self.stages)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return marker

    def _reap_stages(self, connection):
        if self.stages is None or not self.stages.is_dir():
            return
        for marker in self.stages.glob("nf_restore_stage_*.json"):
            row = json.loads(read_private_bytes(marker, 4096))
            name = row["database"]
            if row["server"] != self.server_key or marker.stem != name or not _STAGE_NAME.fullmatch(name):
                continue
            owns = connection.scalar(text("""
                SELECT pg_get_userbyid(datdba) = current_user FROM pg_database WHERE datname = :database
            """), {"database": name})
            require(owns is not False, "RESTORE_STAGE_OWNERSHIP_CHANGED", "Staging database owner has changed")
            if owns:
                connection.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
            marker.unlink()

    @contextmanager
    def _stage(self, source, *, require_runtime=True):
        source = Path(source).resolve()
        try:
            manifest = self.backup.verify(source, require_runtime=require_runtime)
        except FileNotFoundError as error:
            raise DomainError("BACKUP_INCOMPLETE", "The backup is missing required files") from error
        except ObjectStoreError as error:
            raise DomainError("BACKUP_CORRUPT", "The backup object catalogue cannot be verified") from error
        admin = create_engine(self.target_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        name = "nf_restore_stage_" + uuid4().hex
        stage = create_engine(self.target_url.set(database=name), pool_size=2, max_overflow=0)
        created = False
        marker = None
        try:
            with admin.connect() as connection:
                # The workspace worker lock serializes staging across transport hosts.
                self._reap_stages(connection)
                marker = self._register_stage(name)
                connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
                created = True
                connection.exec_driver_sql(f'REVOKE CONNECT ON DATABASE "{name}" FROM PUBLIC')
            self.backup._restore_database(source, stage, manifest)
            yield stage, manifest
        finally:
            stage.dispose()
            try:
                if created:
                    with admin.connect() as connection:
                        connection.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
                    if marker is not None:
                        marker.unlink()
            finally:
                admin.dispose()

    def _target_conflicts(self, operation_id=None):
        target = create_engine(self.target_url, pool_size=1, max_overflow=0)
        try:
            with target.connect() as connection:
                conflicts = []
                if str(connection.scalar(text("SHOW server_version_num")))[:2] != "17":
                    conflicts.append("DATABASE_VERSION_UNSUPPORTED")
                schema = inspect(connection)
                owner = None
                if operation_id and schema.has_table("receipt", schema="nf_backup_maintenance"):
                    owner = connection.scalar(text("SELECT operation_id FROM nf_backup_maintenance.receipt WHERE singleton"))
                if schema.get_table_names(schema="public") and (not operation_id or owner != operation_id):
                    conflicts.append("RESTORE_TARGET_NOT_EMPTY")
                return conflicts
        finally:
            target.dispose()

    def catalog(self, source):
        with self._stage(source, require_runtime=False) as (stage, manifest), stage.connect() as connection:
            return {"backup_id": manifest["backup_id"], **selection_catalog(connection),
                    "target_conflicts": self._target_conflicts()}

    def preview(self, source, work_ids=(), series_ids=()):
        with self._stage(source) as (stage, manifest), stage.begin() as connection:
            plan = plan_restore_selection(connection, manifest["backup_id"], work_ids, series_ids)
            unresolved = staged_scope_conflicts(connection, [item["work_id"] for item in plan["works"]])
        conflicts = self._target_conflicts()
        if unresolved:
            conflicts.append("RESTORE_SCOPE_CONFLICT")
        return {**plan, "target_conflicts": conflicts, "unresolved_constraints": unresolved}

    def restore(self, source, target_objects, expected_preview, *, operation_id=None):
        conflicts = self._target_conflicts(operation_id)
        require(not conflicts, conflicts[0] if conflicts else "INVALID_ARGUMENT", "Isolated restore target unavailable")
        source = Path(source).resolve()
        object_archive = ObjectStore(source / "objects")
        with self._stage(source) as (stage, manifest):
            with stage.begin() as connection:
                plan = plan_restore_selection(connection, manifest["backup_id"], **expected_preview["selection"])
                require(plan["preview_hash"] == expected_preview["preview_hash"], "RESTORE_PREVIEW_CONFLICT",
                        "The selected backup or its dependencies have changed")
                work_ids = [item["work_id"] for item in plan["works"]]
                try:
                    projection = project_staging_database(connection, work_ids)
                except IntegrityError as error:
                    raise DomainError("RESTORE_SCOPE_CONFLICT", "A retained row depends on a work outside this selection") from error
                require(set(projection["work_ids"]) == set(work_ids), "RESTORE_SCOPE_CONFLICT",
                        "The projected database differs from the reviewed work selection")
            with TemporaryDirectory(prefix="nf-scoped-archive-") as directory:
                temporary = Path(directory)
                objects = ObjectStore(temporary / "objects")
                for digest in projection["object_hashes"]:
                    objects.put(object_archive.read(digest))
                scoped = OnlineBackupService(stage, objects, pg_bin=self.backup.pg_bin)
                archive = temporary / "archive"
                scoped.create(archive)
                restored = scoped.restore(archive, self.target_url, target_objects, operation_id=operation_id,
                                          source_identity=plan["preview_hash"])
                return {**restored, "source_backup_id": manifest["backup_id"], "preview_hash": plan["preview_hash"],
                        "work_ids": work_ids}
