from datetime import datetime
from uuid import UUID, uuid4, uuid5

import pytest
from fastapi.testclient import TestClient

from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.mcp_runtime import AuthorDeskBinding, McpRuntime
from novel_factory.application.world_drafts import FULL_STORY
from novel_factory.domain.errors import DomainError
from novel_factory.fixtures import (
    entity_value,
    fixture_definition,
    load_fixture,
    point,
    run_command,
    seed_sword_history,
)
from novel_factory.interfaces.http import create_app

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def _reader(kernel, owner, ref, planes, actor_id=None, *, graph=False):
    grant = kernel.issue_grant(
        owner,
        ref["work_id"],
        role_id="human_editor",
        planes=["PLAN", *planes],
        capabilities=["READ", "GRAPH_READ"] if graph else ["READ"],
        branch_ids=[ref["branch_id"]],
        max_story_time=FULL_STORY,
        actor_id=actor_id,
    )
    return McpRuntime(
        kernel, grant["principal"], AuthorDeskBinding(ref["work_id"], ref["branch_id"])
    ), grant["token"]


def _atlas(runtime, name, **arguments):
    return invoke_bound_tool(runtime, "nf_world_draft_atlas_" + name, arguments, transport="mcp")


def test_workspace_round_trip_is_private_and_keeps_the_exact_atlas_anchor(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    seeded = seed_sword_history(kernel, fixture)
    owner, head = fixture["principal"], seeded["world_ref"]
    loan = seeded["loan"]["world_ref"]
    author, token = _reader(kernel, owner, head, ["WORLD"])
    other, _ = _reader(kernel, owner, head, ["WORLD"])
    prefix = f"/api/v1/works/{head['work_id']}/branches/{head['branch_id']}/world-draft/workspace_"
    headers = {"Authorization": "Bearer " + token}

    def tool(runtime, action, **arguments):
        return invoke_bound_tool(runtime, "nf_world_draft_workspace_" + action, arguments, transport="mcp")

    normal = {"dock": "floating", "state": "normal", "rect": {"left": 145, "top": 80, "width": 680, "height": 520,
              "viewport_width": 1280, "viewport_height": 800, "rail": 64, "auto_size": False}}
    fullscreen = {**normal, "state": "fullscreen"}
    location = {"world_ref": loan, "selection": {"event_ref": seeded["loan"]["receipt"]["accepted_event_refs"][0]}}
    with TestClient(create_app(kernel)) as client:
        assert tool(author, "read")["epoch"] == 0
        patch = {"page": "reader", "panels": {"work-reader": fullscreen}, "location": location}
        created = client.post(prefix + "save", json={"patch": patch, "expected_epoch": 0}, headers=headers)
        assert created.status_code == 200, created.json()
        assert created.json() == tool(author, "read") == tool(author, "save", patch=patch, expected_epoch=0)
        assert created.json()["state"] == patch
        assert tool(other, "read")["state"] == {}
        with pytest.raises(DomainError, match="Read the current workspace"):
            tool(author, "save", patch={"page": "world"}, expected_epoch=0)
        with pytest.raises(DomainError, match="Only one workspace panel"):
            tool(author, "save", patch={"panels": {"win-ai": fullscreen}}, expected_epoch=1)
        with pytest.raises(DomainError) as caught:
            tool(author, "save", patch={"location": {**location, "world_ref": {**loan, "branch_id": str(uuid4())}}},
                 expected_epoch=1)
        assert caught.value.code == "VIEW_DENIED"
        updated = tool(author, "save", patch={"panels": {"work-reader": normal}}, expected_epoch=1)
        assert updated["state"] == {**patch, "panels": {"work-reader": normal}}
        assert client.post(prefix + "read", json={}, headers=headers).json() == updated

    with kernel.db.uow() as repo:
        repo.change("grants", {"grant_id": author.principal.grant_id}, {"planes": ["PLAN"], "epoch": 2})
        pointer = repo.one("selections", {"work_id": head["work_id"], "selection_kind":
                           f"AUTHOR_WORKSPACE_STATE:{head['branch_id']}:{author.principal.principal_id}"})
    masked = tool(author, "read")
    assert masked["location_unavailable"] and masked["state"] == {**updated["state"], "location": None}
    with pytest.raises(DomainError):
        kernel.get_artifact(other.principal, head["work_id"], pointer["artifact_ref"])


def test_atlas_fixed_history_and_transport_parity(kernel_env, monkeypatch):
    kernel = kernel_env["kernel"]
    fixture = fixture_definition("r1_sword")
    sword = fixture["ids"]["sword"]
    friend = fixture["ids"]["friend"]
    fixture["genesis"]["entities"][sword]["description"] = "合成的测试剑。"
    created = kernel.bootstrap_work(
        "ATLAS_TEST_ONLY", fixture["genesis"], frontiers=fixture["frontiers"]
    )
    initial, owner = created["world_ref"], created["principal"]
    seeded = seed_sword_history(kernel, {**fixture, **created})
    head, loan = seeded["world_ref"], seeded["loan"]["world_ref"]
    multi, token = _reader(kernel, owner, head, ["WORLD", "BELIEF"], graph=True)
    world, _ = _reader(kernel, owner, head, ["WORLD"])
    belief, _ = _reader(kernel, owner, head, ["BELIEF"], actor_id=fixture["ids"]["protagonist"])
    plan, _ = _reader(kernel, owner, head, [])

    page = _atlas(multi, "versions", limit=2)
    assert page["current_world_ref"] == page["versions"][0]["world_ref"] == head
    assert page["versions"][0]["parent_world_ref"] == seeded["destroy"]["world_ref"]
    assert page["story_range"] == {"start": point(1), "end": point(40)}
    assert datetime.fromisoformat(page["versions"][0]["created_at"]).tzinfo is not None
    historical = _atlas(multi, "versions", world_ref=loan, limit=2)
    assert historical == {**page, "story_range": {"start": point(1), "end": point(20)}}
    earlier = _atlas(multi, "versions", cursor=page["next_cursor"])
    assert earlier["versions"][-1]["world_ref"] == initial
    assert earlier["versions"][-1]["parent_world_ref"] is None
    assert _atlas(belief, "versions")["story_range"] is None
    assert "nf_world_draft_atlas_entity" not in belief.available_tools()
    assert all("atlas" not in name for name in plan.available_tools())

    first = _atlas(multi, "entity", world_ref=head, entity_id=sword, limit=1)
    assert first["entity"]["description"] == "合成的测试剑。"
    assert first["entity"]["source_refs"][0]["artifact_kind"] == "INITIAL_SETUP"
    assert first["entries"][0]["kind"] == "LIFECYCLE"
    rest = _atlas(multi, "entity", world_ref=head, entity_id=sword, cursor=first["next_cursor"])
    assert rest["next_cursor"] is None
    assert (
        rest["entries"] == _atlas(multi, "entity", world_ref=head, entity_id=sword)["entries"][1:]
    )
    assert set(first) == {"world_ref", "entity", "entries", "subjects", "next_cursor"}
    after = next(
        row
        for row in rest["entries"]
        if row["kind"] == "RELATION_OPEN"
        and row["relation"]["predicate"] == "possessed_by"
        and row["story_time"] == point(20)
    )
    assert after["relation"]["object_value"]["entity_id"] == friend
    assert after["relation"]["valid_time"]["end"] == point(30)
    before = _atlas(multi, "entity", world_ref=loan, entity_id=friend)
    incoming = next(
        row
        for row in before["entries"]
        if row["kind"] == "RELATION_OPEN" and row["relation"]["predicate"] == "possessed_by"
    )
    assert incoming["direction"] == "INCOMING" and incoming["relation"]["valid_time"]["end"] is None
    ending = next(
        row
        for row in rest["entries"]
        if row["kind"] == "RELATION_CLOSE"
        and row["relation"]["relation_id"] == after["relation"]["relation_id"]
    )
    assert (
        ending["story_time"] == point(30)
        and ending["event_ref"] == seeded["theft"]["receipt"]["accepted_event_refs"][0]
    )
    assert any(
        row["kind"] == "LIFECYCLE" and row["lifecycle"] == "DESTROYED" for row in rest["entries"]
    )
    without_graph = _atlas(world, "entity", world_ref=head, entity_id=sword)
    assert without_graph["entity"] == first["entity"]
    assert [row["lifecycle"] for row in without_graph["entries"]] == ["ACTIVE", "DESTROYED"]
    assert {row["entity_id"] for row in without_graph["subjects"]} == {sword}

    event_ref = seeded["loan"]["receipt"]["accepted_event_refs"][0]
    cognition_event = seeded["steps"][2]["receipt"]["accepted_event_refs"][0]
    entry_id = str(uuid5(UUID(cognition_event["occurrence_id"]), "cognition:cognition"))
    linked = _atlas(multi, "event", world_ref=head, event_ref=event_ref)
    assert linked["event"]["occurrence_time"] == {"kind": "EXACT", "at": point(20)}
    assert {row["artifact_kind"] for row in linked["event"]["source_refs"]} == {
        "RULESET",
        "CLOSURE",
    }
    assert linked["cognition"] is None
    assert [
        (group["actor_name"], row["entry_id"], row["association"])
        for group in linked["cognitions_by_actor"]
        for row in group["entries"]
    ] == [("protagonist", entry_id, "EVIDENCE")]
    assert _atlas(multi, "event", world_ref=loan, event_ref=event_ref)["cognitions_by_actor"] == []
    recording = _atlas(multi, "event", world_ref=head, event_ref=cognition_event)
    assert recording["event"]["effects"] == []
    assert recording["cognitions_by_actor"][0]["entries"][0]["association"] == "RECORDED"
    assert (
        _atlas(world, "event", world_ref=head, event_ref=cognition_event)["cognitions_by_actor"]
        == []
    )
    cognitive = _atlas(multi, "event", world_ref=head, entry_id=entry_id)
    assert cognitive["cognition"]["epistemic_mode"] == "OBSERVED"
    assert (
        cognitive["event"]["event_ref"] == event_ref
        and cognitive["event_association"] == "EVIDENCE"
    )
    assert _atlas(belief, "event", world_ref=head, entry_id=entry_id)["event"] is None

    with monkeypatch.context() as warm:
        cache = kernel.author_projections
        warm.setattr(cache, "MAX_SOURCE_BYTES", 0)
        warm.setattr(cache, "_latest", None)
        assert multi.author_desk().world_subjects(world_ref=head)["subjects"]

        def unexpected_snapshot_read(*_):
            pytest.fail("Event details must reuse the verified projection after subject discovery")

        warm.setattr(kernel, "_sample_revision", unexpected_snapshot_read)
        assert _atlas(multi, "event", world_ref=head, event_ref=event_ref) == linked
        assert _atlas(multi, "event", world_ref=head, entry_id=entry_id) == cognitive
        assert not _atlas(world, "event", world_ref=head, event_ref=event_ref)["cognitions_by_actor"]

    for runtime, name, args in (
        (multi, "event", {"world_ref": initial, "event_ref": event_ref}),
        (
            multi,
            "event",
            {"world_ref": head, "event_ref": {**event_ref, "event_version_id": str(uuid4())}},
        ),
        (multi, "event", {"world_ref": head, "entry_id": entry_id, "actor_id": friend}),
        (world, "event", {"world_ref": head, "entry_id": entry_id}),
        (belief, "event", {"world_ref": head, "event_ref": event_ref}),
        (multi, "entity", {"world_ref": {**head, "branch_id": str(uuid4())}, "entity_id": sword}),
        (multi, "versions", {"world_ref": {**head, "world_revision_id": str(uuid4())}}),
    ):
        with pytest.raises(DomainError) as exc:
            _atlas(runtime, name, **args)
        assert exc.value.code in {"VIEW_DENIED", "TOOL_NOT_AVAILABLE"}

    path = f"/api/v1/works/{head['work_id']}/branches/{head['branch_id']}/world-draft/atlas_"
    headers = {"Authorization": "Bearer " + token}
    with TestClient(create_app(kernel)) as client:
        for name, args in (
            ("versions", {"world_ref": loan, "limit": 2}),
            ("entity", {"world_ref": head, "entity_id": sword}),
            ("event", {"world_ref": head, "event_ref": event_ref}),
        ):
            reply = client.post(path + name, json=args, headers=headers)
            assert reply.status_code == 200
            assert reply.json() == _atlas(multi, name, **args)
        invalid = client.post(
            path + "event",
            json={"world_ref": head, "event_ref": event_ref, "entry_id": entry_id},
            headers=headers,
        )
        assert invalid.status_code == 422


def test_atlas_event_paginates_only_formally_linked_cognitions(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = fixture_definition("r1_sword")
    initial = kernel.bootstrap_work(
        "ATLAS_ASSOCIATIONS_TEST_ONLY", fixture["genesis"], frontiers=fixture["frontiers"]
    )
    owner = initial["principal"]
    sword, smith, lead, friend, rival = (
        fixture["ids"][key] for key in ("sword", "smith", "protagonist", "friend", "rival")
    )
    gift = run_command(
        kernel,
        owner,
        initial["world_ref"],
        "TRANSFER_ITEM",
        {
            "item_id": sword,
            "from_id": smith,
            "to_id": lead,
            "transfer_kind": "GIFT",
            "at": point(3),
        },
    )
    gifted = gift["world_ref"]
    event_ref = gift["receipt"]["accepted_event_refs"][0]
    source = {"kind": "EVENT", "world_ref": gifted, "event_ref": event_ref}
    text_ref = kernel.put_artifact(owner, gifted["work_id"], {"text": "Synthetic"}, "EVIDENCE")
    at = point(3, 1)
    tip = gifted
    for actor, evidence in (
        (lead, source),
        (friend, source),
        (rival, {"kind": "ARTIFACT", "artifact_ref": text_ref}),
    ):
        tip = run_command(
            kernel,
            owner,
            tip,
            "RECORD_COGNITION",
            {
                "actor_id": actor,
                "record_kind": "OBSERVATION",
                "epistemic_mode": "HEARD",
                "statement": "合成证据。",
                "evidence_refs": [evidence],
                "at": at,
            },
        )["world_ref"]
    full, _ = _reader(kernel, owner, tip, ["WORLD", "BELIEF"])
    restricted, _ = _reader(kernel, owner, tip, ["WORLD", "BELIEF"], actor_id=lead)
    first = _atlas(full, "event", world_ref=tip, event_ref=event_ref, limit=1)
    second = _atlas(
        full, "event", world_ref=tip, event_ref=event_ref, limit=1, cursor=first["next_cursor"]
    )
    assert second["next_cursor"] is None
    assert {response["cognitions_by_actor"][0]["actor_id"] for response in (first, second)} == {
        lead,
        friend,
    }
    assert [
        row["actor_id"]
        for row in _atlas(restricted, "event", world_ref=tip, event_ref=event_ref)[
            "cognitions_by_actor"
        ]
    ] == [lead]


def test_atlas_early_setup_and_fork_references(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = fixture_definition("legacy_sword")
    actor = fixture["ids"]["protagonist"]
    entry_id = str(uuid4())
    fixture["genesis"]["cognitions"].append(
        {
            "record_id": entry_id,
            "actor_id": actor,
            "record_kind": "BELIEF",
            "statement": "旧式合成认知记录。",
            "acquired_at": point(1),
            "evidence_refs": [],
        }
    )
    initial = kernel.bootstrap_work(
        "ATLAS_LEGACY_TEST_ONLY", fixture["genesis"], frontiers=fixture["frontiers"]
    )
    owner, original = initial["principal"], initial["world_ref"]
    fork = kernel.fork(owner, original, "CANDIDATE", "Atlas test branch")
    runtime, _ = _reader(kernel, owner, fork, ["WORLD", "BELIEF"])
    versions = _atlas(runtime, "versions")["versions"]
    assert [row["world_ref"] for row in versions] == [fork]
    assert versions[0]["parent_world_ref"] is None
    result = _atlas(runtime, "event", world_ref=fork, entry_id=entry_id, actor_id=actor)
    assert result["cognition"]["record_kind"] == "BELIEF"
    assert "epistemic_mode" not in result["cognition"]
    assert result["event"] is None and result["event_association"] is None
    assert result["cognitions_by_actor"] == []
    with pytest.raises(DomainError) as denied:
        _atlas(runtime, "event", world_ref=original, entry_id=entry_id)
    assert denied.value.code == "VIEW_DENIED"

    entity = str(uuid4())
    source = kernel.put_artifact(owner, fork["work_id"], "登记依据中的另一个字段".encode(), "TEXT")
    created = run_command(
        kernel,
        owner,
        fork,
        "REGISTER_ENTITY",
        {
            "entity": {"entity_id": entity, "entity_kind": "ITEM", "name": "测试木楔"},
            "source_ref": source,
            "at": point(3),
        },
    )
    registered = _atlas(runtime, "entity", world_ref=created["world_ref"], entity_id=entity)[
        "entity"
    ]
    assert "description" not in registered
    assert registered["created_at"] == point(3)
    assert [ref["role"] for ref in registered["source_refs"]] == [
        "REGISTRATION_EVENT",
        "REGISTRATION_SOURCE",
    ]
    assert registered["source_refs"][0]["event_ref"] == created["receipt"]["accepted_event_refs"][0]
    assert registered["source_refs"][1]["artifact_ref"] == source


def test_atlas_neighbors_pages_both_directions_on_a_fixed_story_point(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = fixture_definition("r1_sword")
    ids = fixture["ids"]
    initial = kernel.bootstrap_work(
        "ATLAS_NEIGHBOR_TEST_ONLY", fixture["genesis"], frontiers=fixture["frontiers"]
    )
    owner, base = initial["principal"], initial["world_ref"]
    edge = {
        "subject_id": ids["protagonist"],
        "predicate": "trusts",
        "object_value": entity_value(ids["friend"]),
    }
    opened = run_command(kernel, owner, base, "ADD_RELATION", {**edge, "at": point(2)})["world_ref"]
    closed = run_command(kernel, owner, opened, "END_RELATION", {**edge, "at": point(4, 2)})[
        "world_ref"
    ]
    later_actor = str(uuid4())
    source = kernel.put_artifact(owner, base["work_id"], b"Synthetic atlas fixture", "TEXT")
    registered = run_command(
        kernel,
        owner,
        closed,
        "REGISTER_ENTITY",
        {
            "entity": {
                "entity_id": later_actor,
                "entity_kind": "CHARACTER",
                "name": "以后登场的人",
            },
            "source_ref": source,
            "at": point(6),
        },
    )["world_ref"]
    head = run_command(
        kernel,
        owner,
        registered,
        "ADD_RELATION",
        {
            **edge,
            "subject_id": later_actor,
            "at": point(7),
        },
    )["world_ref"]
    runtime, token = _reader(kernel, owner, head, ["WORLD"], graph=True)
    limited, limited_token = _reader(kernel, owner, head, ["WORLD"])
    assert "nf_world_draft_atlas_neighbors" not in limited.available_tools()
    args = {
        "world_ref": head,
        "entity_id": ids["friend"],
        "at": point(4, 1),
        "predicates": ["trusts", "located_in"],
        "limit": 1,
    }
    first = _atlas(runtime, "neighbors", **args)
    second = _atlas(runtime, "neighbors", **args, cursor=first["next_cursor"])
    assert first["next_cursor"] == 1 and second["next_cursor"] is None
    relations = first["relations"] + second["relations"]
    assert [row["relation_id"] for row in relations] == sorted(
        row["relation_id"] for row in relations
    )
    assert {(row["subject_id"], row["object_value"]["entity_id"]) for row in relations} == {
        (ids["protagonist"], ids["friend"]),
        (ids["friend"], ids["north"]),
    }
    incoming = next(row for row in relations if row["predicate"] == "trusts")
    assert incoming["world_ref"] == head and incoming["evidence_refs"]
    assert incoming["valid_time"]["end"] == point(4, 2)
    assert [
        row["predicate"]
        for row in _atlas(runtime, "neighbors", **{**args, "at": point(4, 2)})["relations"]
    ] == ["located_in"]
    on_old_tip = _atlas(
        runtime,
        "neighbors",
        **{**args, "world_ref": opened, "at": point(4, 2), "predicates": ["trusts"]},
    )
    assert on_old_tip["relations"][0]["valid_time"]["end"] is None

    all_times = {key: value for key, value in args.items() if key != "at"}
    whole = _atlas(runtime, "neighbors", **{**all_times, "limit": 10})
    by_subject = {row["subject_id"]: row for row in whole["relations"]}
    assert set(by_subject) == {ids["protagonist"], ids["friend"], later_actor}
    assert by_subject[ids["protagonist"]]["valid_time"] == {
        "start": point(2),
        "end": point(4, 2),
        "bounds": "[)",
    }
    assert by_subject[ids["friend"]]["valid_time"] == {
        "start": point(1),
        "end": None,
        "bounds": "[)",
    }
    assert by_subject[later_actor]["valid_time"] == {"start": point(7), "end": None, "bounds": "[)"}
    assert later_actor in {row["entity_id"] for row in whole["subjects"]}
    all_first = _atlas(runtime, "neighbors", **all_times)
    all_remainder = _atlas(
        runtime, "neighbors", **{**all_times, "limit": 2}, cursor=all_first["next_cursor"]
    )
    assert all_first["relations"] + all_remainder["relations"] == whole["relations"]
    assert all_remainder["next_cursor"] is None
    earlier_world = _atlas(runtime, "neighbors", **{**all_times, "world_ref": closed, "limit": 10})
    assert [row["relation_id"] for row in earlier_world["relations"]] == [
        row["relation_id"] for row in whole["relations"] if row["subject_id"] != later_actor
    ]
    temporal = {**args, "at": point(4, 2), "temporal": True}
    earlier_peer = _atlas(runtime, "neighbors", **temporal)
    later_peer = _atlas(runtime, "neighbors", **temporal, cursor=earlier_peer["next_cursor"])
    assert earlier_peer["peers"] == [{"entity_id": ids["protagonist"], "at": point(2)}]
    assert later_peer["peers"] == [{"entity_id": later_actor, "at": point(7)}]
    assert earlier_peer["total"] == later_peer["total"] == 2 and later_peer["next_cursor"] is None
    assert _atlas(runtime, "neighbors", **{**temporal, "at": point(7)})["peers"] == earlier_peer["peers"]
    for bad, error in (
        ({"cursor": 3}, "INVALID_ARGUMENT"),
        ({"world_ref": {**head, "branch_id": str(uuid4())}}, "VIEW_DENIED"),
    ):
        with pytest.raises(DomainError) as rejected:
            _atlas(runtime, "neighbors", **{**args, **bad})
        assert rejected.value.code == error

    path = (
        f"/api/v1/works/{head['work_id']}/branches/{head['branch_id']}/world-draft/atlas_neighbors"
    )
    with TestClient(create_app(kernel)) as client:
        reply = client.post(path, json=args, headers={"Authorization": "Bearer " + token})
        assert reply.status_code == 200 and reply.json() == first
        history = client.post(path, json=all_times, headers={"Authorization": "Bearer " + token})
        assert history.status_code == 200 and history.json() == all_first
        other_times = client.post(path, json=temporal, headers={"Authorization": "Bearer " + token})
        assert other_times.status_code == 200 and other_times.json() == earlier_peer
        reply = client.post(path, json=args, headers={"Authorization": "Bearer " + limited_token})
        assert reply.status_code == 403

    reopened = run_command(kernel, owner, head, "ADD_RELATION", {**edge, "at": point(8)})["world_ref"]
    next_tick = run_command(kernel, owner, reopened, "END_RELATION", {**edge, "at": point(9, 2147483647)})["world_ref"]
    later = run_command(kernel, owner, next_tick, "ADD_RELATION", {**edge, "at": point(10, 2)})["world_ref"]
    near = _atlas(runtime, "neighbors", **{**temporal, "world_ref": later, "at": point(10)})
    assert near["peers"] == [{"entity_id": ids["protagonist"], "at": point(8)}]


def test_atlas_neighbors_continues_beyond_neighborhood_edge_cap(kernel_env):
    kernel = kernel_env["kernel"]
    actor = str(uuid4())
    peers = [str(uuid4()) for _ in range(1002)]
    genesis = {
        "entities": {
            entity_id: {
                "entity_id": entity_id,
                "entity_kind": "CHARACTER",
                "name": entity_id,
                "created_at": point(1),
            }
            for entity_id in [actor, *peers]
        },
        "relations": [
            {
                "subject_id": peer,
                "predicate": "trusts",
                "object_value": entity_value(actor),
                "valid_time": {"start": point(1), "end": None, "bounds": "[)"},
            }
            for peer in peers
        ],
    }
    created = kernel.bootstrap_work("ATLAS_WIDE_NEIGHBOR_TEST_ONLY", genesis)
    ref = created["world_ref"]
    runtime, _ = _reader(kernel, created["principal"], ref, ["WORLD"], graph=True)
    args = {"world_ref": ref, "entity_id": actor, "at": point(1), "limit": 1}
    tail = _atlas(runtime, "neighbors", **args, cursor=1000)
    last = _atlas(runtime, "neighbors", **args, cursor=tail["next_cursor"])
    assert tail["next_cursor"] == 1001 and last["next_cursor"] is None
    assert tail["relations"][0]["relation_id"] < last["relations"][0]["relation_id"]
    active = _atlas(runtime, "neighbors", **args, temporal=True)
    assert active["total"] == 0 and active["peers"] == []
    history = _atlas(runtime, "neighbors", **{**args, "at": point(0)}, temporal=True, cursor=1000)
    assert history["total"] == 1002 and history["next_cursor"] == 1001
    assert history["peers"][0]["entity_id"] == tail["relations"][0]["subject_id"]
