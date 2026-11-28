"""A warm read can reuse evidence of a digest without trusting mutable Python state."""
import pytest
from sqlalchemy import text

from novel_factory.application import kernel as kernel_module
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.domain.errors import DomainError
from .conftest import seed

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def test_repeated_projection_validates_content_once_without_sharing_mutable_objects(query_env, monkeypatch):
    kernel = query_env["kernel"]
    wr = seed(query_env)["world_ref"]
    witness = []
    digest = kernel_module.fingerprint

    def capture(value):
        if isinstance(value, dict) and "entities" in value:
            witness.append(1)
        return digest(value)

    monkeypatch.setattr(kernel_module, "fingerprint", capture)
    with kernel.db.uow(write=False) as repo:
        first = kernel.revision(repo, wr)
        first["snapshot"].clear()
        next_read = kernel.revision(repo, wr)
        assert next_read["snapshot"]["entities"]
    # Seeding may already have qualified this exact projection.
    assert len(witness) <= 1


@pytest.mark.parametrize("change", ["snapshot", "digest"])
def test_repaired_or_damaged_storage_rechecks_the_live_witness(query_env, change):
    kernel = query_env["kernel"]
    wr = seed(query_env)["world_ref"]
    with kernel.db.uow(write=False) as repo:
        kernel.revision(repo, wr)

    # Test-only database owner emulates damaged or manually restored storage.
    # Production immutable triggers remain enabled outside this transaction.
    with kernel.db.uow() as repo:
        repo.conn.execute(text("SET LOCAL session_replication_role = replica"))
        column = "snapshot='{}'::jsonb" if change == "snapshot" else "state_hash=repeat('0',64)"
        repo.conn.execute(text("UPDATE nf_revisions SET " + column + " WHERE world_revision_id=:id"),
                          {"id": wr["world_revision_id"]})
    with kernel.db.uow(write=False) as repo, pytest.raises(DomainError) as failure:
        kernel.revision(repo, wr)
    assert failure.value.code == "PROJECTION_CORRUPT"


@pytest.mark.parametrize("use_large_page_cache", [False, True])
def test_hot_author_projection_rechecks_live_snapshot_bytes(query_env, monkeypatch, use_large_page_cache):
    kernel = query_env["kernel"]
    if use_large_page_cache:
        monkeypatch.setattr(kernel.author_projections, "MAX_SOURCE_BYTES", 0)
    fixture = seed(query_env)
    world = fixture["world_ref"]
    owner = fixture["principal"]
    grant = kernel.issue_grant(
        owner, world["work_id"], role_id="human_editor", branch_ids=[world["branch_id"]],
        planes=["PLAN", "WORLD"], capabilities=["READ"], max_story_time=FULL_STORY,
    )
    desk = WorldDraftService(kernel, grant["principal"], world["work_id"], world["branch_id"])
    first = desk.world_subjects(world_ref=world)
    assert first["subjects"]
    assert desk.world_subjects(world_ref=world) == first
    timeline = {
        "world_ref": world, "knowledge_cut": {"plane": "WORLD"},
        "subject_time": {"kind": "POINT", "at": {"tick": 1, "phase": 0}},
        "query": {"kind": "TIMELINE", "subject_ids": [first["subjects"][0]["entity_id"]],
                  "time_axis": "RELEVANT", "entry_kinds": ["STATE_ASSERTION"], "include_inactive": False},
        "page_size": 20,
    }
    with monkeypatch.context() as warm:
        def unexpected_snapshot_read(*_):
            pytest.fail("The first timeline and subject search must reuse the verified projection")

        warm.setattr(kernel, "_sample_revision", unexpected_snapshot_read)
        temporal = desk.world_query(**timeline)
        assert desk.world_query(**timeline) == temporal
        match = first["subjects"][0]
        result = desk.world_subjects(search=match["entity_id"], world_ref=world)
        assert result["subjects"] == [match]

    with kernel.db.uow() as repo:
        repo.conn.execute(text("SET LOCAL session_replication_role = replica"))
        repo.conn.execute(text("""
            UPDATE nf_revisions SET snapshot = snapshot || '{"probe":"broken"}'::jsonb
            WHERE world_revision_id = :id
        """), {"id": world["world_revision_id"]})
    with pytest.raises(DomainError) as error:
        desk.world_subjects(search=match["entity_id"], world_ref=world)
    assert error.value.code == "PROJECTION_CORRUPT"
    with pytest.raises(DomainError) as error:
        desk.world_query(**timeline)
    assert error.value.code == "PROJECTION_CORRUPT"
