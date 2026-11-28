"""Selective recovery preserves linked settings while excluding unrelated works."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from novel_factory.application.kernel import Kernel
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.application.workspace_restore import WorkspaceSelectionRestore
from novel_factory.domain.errors import DomainError
from novel_factory.domain.genre_profiles import empty_profile
from novel_factory.fixtures import load_fixture
from novel_factory.infrastructure.database import Database
from novel_factory.infrastructure.objects import ObjectStore
from novel_factory.infrastructure.online_backup import OnlineBackupService

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


def test_series_recovery_includes_pinned_settings_and_excludes_unselected_data(kernel_env, tmp_path, monkeypatch):
    kernel = kernel_env["kernel"]
    consumer, provider, other = (load_fixture(kernel) for _ in range(3))
    current, origin, unrelated = (fixture["world_ref"] for fixture in (consumer, provider, other))
    editors = [kernel.issue_grant(
        fixture["principal"], fixture["world_ref"]["work_id"], role_id="human_editor",
        capabilities=["READ", "ARTIFACT_WRITE"], planes=["PLAN"], max_story_time=FULL_STORY,
    )["principal"] for fixture in (consumer, other)]
    scene, absent_scene = str(uuid4()), str(uuid4())
    text_to_recover = "风吹过通往桥下的旧路。"
    profiles = {}

    for world, user, identifier, content in (
        (current, editors[0], scene, text_to_recover),
        (unrelated, editors[1], absent_scene, "这段文字只属于另一部作品。"),
    ):
        desk = WorldDraftService(kernel, user, world["work_id"], world["branch_id"])
        desk.submit(
            world, None, {"scene_text": content, "placement": {
                "volume": 1, "chapter": 1, "position": 1, "title": "独立一章",
            }}, "选择恢复", str(uuid4()), scene_id=identifier,
        )
        genre_input = {"world_ref": world, "expected_ref": None, "change": {"kind": "edit",
            "classification": {**empty_profile()["classification"], "primary": "悬疑"},
            "templates": [{"template_id": "mystery", "version": 1}]}}
        preview = desk.genre_preview(**genre_input)
        profiles[world["work_id"]] = desk.genre_apply(**genre_input, preview_sha256=preview["preview_sha256"],
                                                       idempotency_key=str(uuid4()))
    universe, parent, series, other_series, setting, version = (str(uuid4()) for _ in range(6))
    reference = kernel.put_artifact(provider["principal"], origin["work_id"],
                                    {"content": "桥上通行须登记。"}, "TEXT")
    with kernel.db.uow() as repo:
        repo.add("library_universes", {"universe_id": universe, "title": "东岸", "owner_principal_id": editors[0].principal_id})
        for identifier, ancestor, title in ((parent, None, "根系列"), (series, parent, "桥篇"), (other_series, None, "无关篇")):
            repo.add("library_series", {"universe_id": universe, "series_id": identifier, "title": title,
                                        "parent_series_id": ancestor})
        for world, identifier in ((current, series), (unrelated, other_series)):
            repo.add("library_memberships", {"membership_id": str(uuid4()), "series_id": identifier,
                                             "canon_role": "MAIN", "categories": [], **world})
        repo.add("library_settings", {"setting_id": setting, "universe_id": universe, "title": "桥上规则",
                                      "category": "rule"})
        repo.add("library_setting_versions", {"setting_version_id": version, "setting_id": setting,
                                              "version_number": 1, "dossier_ref": reference, "review_ref": reference,
                                              "section": "geography", **origin})
        repo.add("library_setting_pins", {"setting_id": setting, "setting_version_id": version,
                                          "work_id": current["work_id"], "branch_id": current["branch_id"],
                                          "target_world_revision_id": current["world_revision_id"]})
        repo.outbox("library.changed", "universe", universe,
                    {"kind": "pin_setting", "scope_refs": [origin, current], "receipt": {"epoch": 7}},
                    "selected-setting-receipt")
        repo.outbox("library.changed", "universe", universe,
                    {"kind": "put_membership", "member_world_ref": unrelated, "receipt": {"epoch": 8}},
                    "unrelated-library-receipt")
        for work in (current, unrelated):
            repo.add("dispatch_limits", {"scope": "WORK", "subject": work["work_id"], "slots": 2})
            repo.conn.execute(text("INSERT INTO nf_runtime_limits(scope, subject, slots) VALUES ('work', :work, 2)"),
                              {"work": work["work_id"]})

    archive = tmp_path / "workspace"
    backup = OnlineBackupService(kernel.db.engine, kernel.objects)
    manifest = backup.create(archive)
    target_name = "nf_selected_" + uuid4().hex[:16]
    target_url = make_url(kernel_env["url"]).set(database=target_name).render_as_string(hide_password=False)
    with kernel_env["admin"].connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{target_name}"'))
    recovery = WorkspaceSelectionRestore(backup, target_url, stages=tmp_path / "stages")
    orphan = "nf_restore_stage_" + uuid4().hex
    unrelated_stage = "nf_restore_stage_" + uuid4().hex
    recovery._register_stage(orphan)
    with kernel_env["admin"].connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{orphan}"'))
        connection.execute(text(f'CREATE DATABASE "{unrelated_stage}"'))
    try:
        with monkeypatch.context() as older:
            older.setattr(backup, "_runtime_files", lambda: iter(()))
            catalog = recovery.catalog(archive)
            with pytest.raises(DomainError) as mismatch:
                recovery.preview(archive, work_ids=[current["work_id"]])
            assert mismatch.value.code == "INTERPRETATION_UNAVAILABLE"
        with kernel_env["admin"].connect() as connection:
            remaining = set(connection.scalars(text("SELECT datname FROM pg_database")))
            assert orphan not in remaining and unrelated_stage in remaining
        assert catalog["backup_id"] == manifest["backup_id"] and len(catalog["works"]) == 3
        assert catalog["target_conflicts"] == []
        with pytest.raises(DomainError) as missing:
            recovery.preview(archive, work_ids=[str(uuid4())])
        assert missing.value.code == "RESTORE_SCOPE_NOT_FOUND"
        preview = recovery.preview(archive, series_ids=[parent])
        assert preview["requested_work_ids"] == [current["work_id"]]
        assert set(row["work_id"] for row in preview["works"]) == {current["work_id"], origin["work_id"]}
        assert [row["reference_id"] for row in preview["dependencies"] if row["kind"] == "PINNED_SETTING"] == [version]
        assert any(row["kind"] == "LIBRARY_HISTORY" for row in preview["dependencies"])
        result = recovery.restore(archive, tmp_path / "restored-objects", preview)
        assert result["snapshot_equal_before_fencing"]
        assert result["source_backup_id"] == manifest["backup_id"]
        assert result["object_count"] < len(manifest["objects"])
        restored_db = Database(target_url)
        try:
            objects = ObjectStore(tmp_path / "restored-objects")
            restored = Kernel(restored_db, objects)
            author = WorldDraftService(restored, editors[0], current["work_id"], current["branch_id"])
            assert author.read(scene_id=scene)["draft"]["fields"]["scene_text"] == text_to_recover
            assert any(row["topic"] == "author.draft_submitted" for row in author.history()["entries"])
            profile = profiles[current["work_id"]]
            assert author.genre_read()["revision_ref"] == profile["revision_ref"]
            assert author.evidence(event_id=profile["event_id"])["content"]["profile"] == profile["profile"]
            with restored_db.uow(write=False) as repo:
                assert not repo.one("works", {"work_id": unrelated["work_id"]})
                assert not repo.one("library_series", {"series_id": other_series})
                assert not repo.one("author_scene_drafts", {"scene_id": absent_scene})
                assert not repo.one("outbox", {"outbox_id": profiles[unrelated["work_id"]]["event_id"]})
                assert repo.one("library_setting_versions", {"setting_version_id": version})["dossier_ref"] == reference
                assert repo.one("outbox", {"dedupe_key": "selected-setting-receipt"})
                assert not repo.one("outbox", {"dedupe_key": "unrelated-library-receipt"})
                assert repo.one("dispatch_limits", {"scope": "WORK", "subject": current["work_id"]})
                assert not repo.one("dispatch_limits", {"scope": "WORK", "subject": unrelated["work_id"]})
                limits = set(repo.conn.scalars(text("SELECT subject FROM nf_runtime_limits WHERE scope = 'work'")))
                assert current["work_id"] in limits and unrelated["work_id"] not in limits
        finally:
            restored_db.close()
        assert recovery.preview(archive, work_ids=[current["work_id"]])["target_conflicts"] == ["RESTORE_TARGET_NOT_EMPTY"]
        dump = archive / "database.dump"
        hidden = dump.with_suffix(".hidden")
        dump.rename(hidden)
        with pytest.raises(DomainError) as incomplete:
            recovery.catalog(archive)
        assert incomplete.value.code == "BACKUP_INCOMPLETE"
        hidden.rename(dump)
        with dump.open("ab") as stream:
            stream.write(b"corrupt isolated test archive")
        with pytest.raises(DomainError) as corrupted:
            recovery.catalog(archive)
        assert corrupted.value.code == "BACKUP_CORRUPT"
    finally:
        with kernel_env["admin"].connect() as connection:
            connection.execute(text(f'DROP DATABASE "{target_name}" WITH (FORCE)'))
            connection.execute(text(f'DROP DATABASE "{unrelated_stage}" WITH (FORCE)'))
