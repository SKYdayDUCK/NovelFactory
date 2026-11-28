from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from editorial_helpers import approve_binding, binding_for
from test_release import accept_draft, release_request, setup_batch, write_scene

from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.library import LibraryBinding, LibraryWork
from novel_factory.application.mcp_runtime import AuthorDeskBinding, McpRuntime, ProjectBinding
from novel_factory.application.planning import PlanningService
from novel_factory.application.release import ReleaseService
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.domain.errors import DomainError
from novel_factory.fixtures import load_fixture, point, run_command
from novel_factory.interfaces.http import create_app

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def editorial(kernel, fixture):
    world = fixture["world_ref"]
    issued = kernel.issue_grant(
        fixture["principal"],
        world["work_id"],
        role_id="human_editor",
        capabilities=["READ", "GRAPH_READ", "PLAN_READ", "ARTIFACT_WRITE"],
        planes=["PLAN", "WORLD"],
        branch_ids=[world["branch_id"]],
        max_story_time=FULL_STORY,
    )
    return issued, LibraryWork(world["work_id"], world["branch_id"], issued["principal"])


def tool(runtime, operation, **args):
    return invoke_bound_tool(runtime, "nf_library_" + operation, args, transport="mcp")


def update(runtime, universe, epoch, change):
    request = {
        "universe_id": universe,
        "expected_epoch": epoch,
        "idempotency_key": str(uuid4()),
        "change": change,
    }
    return tool(runtime, "update", **request), request


def test_promoted_repair_can_carry_reviewed_parent_prose(kernel_env, monkeypatch):
    from test_history_repair import _reviewed_gift_repair

    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel, "r1_sword")
    owner, parent = fixture["principal"], fixture["world_ref"]
    old_access, old_scope = editorial(kernel, fixture)
    old_desk = WorldDraftService(kernel, old_scope.principal, old_scope.work_id, old_scope.branch_id)
    scene = str(uuid4())
    prose = "石阶上有雨。"
    source = old_desk.submit(parent, None, {
        "placement": {"volume": 2, "chapter": 3, "position": 1, "title": "雨"},
        "scene_text": prose,
    }, "原分支稿件", "source-opening", scene_id=scene)["revision_ref"]

    repaired = _reviewed_gift_repair(kernel, fixture=fixture)
    new_world = repaired["repair"]["world_ref"]
    new_access, new_scope = editorial(kernel, {**fixture, "world_ref": new_world})
    wid, branch = new_scope.work_id, new_scope.branch_id
    binding = LibraryBinding(wid, branch, (old_scope, new_scope), writable=True)
    runtime = McpRuntime(kernel, new_access["principal"], binding)
    selection = {"work_id": wid, "source_branch_id": old_scope.branch_id, "target_branch_id": branch, "scene_id": scene}
    with pytest.raises(DomainError) as uncertain:
        tool(runtime, "branch_scene_compare", **selection)
    assert uncertain.value.code == "INVALID_ARGUMENT"

    kernel.promote(owner, repaired["old"], new_world, "promote-repaired-world")
    assert tool(runtime, "branch_scene_scopes", work_id=wid, branch_id=branch)["branches"][0]["relationship"] == "REPAIR_PARENT"
    old_binding = LibraryBinding(wid, old_scope.branch_id, (old_scope, new_scope), writable=True)
    old_runtime = McpRuntime(kernel, old_access["principal"], old_binding)
    options = tool(old_runtime, "branch_scene_scopes", work_id=wid, branch_id=old_scope.branch_id)["branches"]
    assert [(item["branch_id"], item["relationship"]) for item in options] == [(branch, "REPAIR_SUCCESSOR")]
    preview = tool(old_runtime, "branch_scene_compare", **selection)
    assert preview["status"] == "READY" and preview["world_differs"] and preview["base_revision_ref"] == source
    with pytest.raises(DomainError) as unchecked:
        tool(old_runtime, "branch_scene_apply", **selection, preview_hash=preview["preview_hash"],
             acknowledge_world_difference=False, reason="携带旧原文", idempotency_key="transfer")
    assert unchecked.value.code == "DRAFT_WORLD_REVIEW_REQUIRED"
    command = {**selection, "preview_hash": preview["preview_hash"], "acknowledge_world_difference": True,
               "reason": "核对后携带同一原文", "idempotency_key": "transfer"}
    transferred = tool(old_runtime, "branch_scene_apply", **command)
    assert tool(old_runtime, "branch_scene_apply", **command) == transferred
    with TestClient(create_app(kernel, library_bindings={old_scope.principal: old_binding})) as client:
        response = client.post("/api/v1/library/branch_scene_apply", json=command,
                               headers={"Authorization": "Bearer " + old_access["token"]})
        assert response.status_code == 200 and response.json() == transferred
    assert transferred["source_revision_ref"] == source
    assert transferred["target_world_ref"] == new_world
    current = WorldDraftService(kernel, new_scope.principal, wid, branch)
    assert current.read(scene_id=scene)["draft"]["fields"]["scene_text"] == prose
    assert old_desk.read(scene_id=scene)["revision_ref"] == source
    with pytest.raises(DomainError) as reverse:
        tool(runtime, "branch_scene_compare", **{**selection, "source_branch_id": branch,
                                                "target_branch_id": old_scope.branch_id})
    assert reverse.value.code == "INVALID_ARGUMENT"
    desk_runtime = McpRuntime(kernel, new_scope.principal, AuthorDeskBinding(wid, branch, history_works=(old_scope,)))
    history_args = {"scope": "CANON_LINEAGE", "topic": "author.branch_scene_adopted"}
    item, = invoke_bound_tool(desk_runtime, "nf_world_draft_history", history_args)["entries"]
    assert item["source_draft_ref"] == source and item["revision_ref"] == transferred["revision_ref"]
    args = {"event_id": item["event_id"], "view": "source_draft"}
    result = invoke_bound_tool(desk_runtime, "nf_world_draft_evidence", args)
    assert result["artifact_ref"] == source
    assert result["content"]["world_ref"] == parent
    assert result["content"]["world_ref"] != transferred["source_world_ref"]
    assert result["content"]["fields"]["scene_text"] == prose
    path = f"/api/v1/works/{wid}/branches/{branch}/world-draft/evidence"
    headers = {"Authorization": "Bearer " + new_access["token"]}
    with TestClient(create_app(kernel, library_bindings={new_scope.principal: binding})) as client:
        assert client.post(path, json=args, headers=headers).json() == result
        kernel.revoke_grant(owner, old_scope.principal.grant_id)
        assert client.post(path, json=args, headers=headers).status_code == 403
    retained, = invoke_bound_tool(desk_runtime, "nf_world_draft_history", history_args)["entries"]
    assert retained["event_id"] == item["event_id"] and "source_draft_ref" not in retained
    target = invoke_bound_tool(desk_runtime, "nf_world_draft_evidence", {"event_id": item["event_id"]})
    assert target["artifact_ref"] == transferred["revision_ref"]
    assert target["content"]["world_ref"] == new_world
    read_artifact = kernel.artifact

    def corrupt_draft(repo, ref, work_id, **filters):
        row = read_artifact(repo, ref, work_id, **filters)
        if ref == target["artifact_ref"]:
            row["payload"]["fields"]["scene_text"] = "Projection fault after reading the immutable record."
        return row

    monkeypatch.setattr(kernel, "artifact", corrupt_draft)
    with pytest.raises(DomainError) as corrupt:
        invoke_bound_tool(desk_runtime, "nf_world_draft_evidence", {"event_id": item["event_id"]})
    assert corrupt.value.code == "PROJECTION_CORRUPT"


def test_selective_scene_copy_uses_fork_baseline_and_current_branch_revisions(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    owner, parent = fixture["principal"], fixture["world_ref"]
    operator, parent_scope = editorial(kernel, fixture)
    main = WorldDraftService(kernel, operator["principal"], parent_scope.work_id, parent_scope.branch_id)
    scene_id = str(uuid4())
    base = main.submit(parent, None, {"placement": {"volume": 1, "chapter": 1, "position": 1, "title": "雨"},
        "scene_text": "石阶上有雨。"}, "开场", "opening", scene_id=scene_id)["revision_ref"]
    admin = McpRuntime(kernel, owner, ProjectBinding(main.work_id, main.branch_id))
    arguments = {"world_ref": parent, "title": "雨势试稿", "idempotency_key": "test-editorial-fork"}
    trial = invoke_bound_tool(admin, "nf_project_branch_fork", arguments)
    assert invoke_bound_tool(admin, "nf_project_branch_fork", arguments) == trial
    candidate, child_scope = editorial(kernel, {**fixture, "world_ref": trial})
    child = WorldDraftService(kernel, candidate["principal"], child_scope.work_id, child_scope.branch_id)
    binding = LibraryBinding(main.work_id, main.branch_id, (parent_scope, child_scope), writable=True)
    runtime = McpRuntime(kernel, operator["principal"], binding)
    limited = McpRuntime(kernel, operator["principal"],
                         LibraryBinding(main.work_id, main.branch_id, (parent_scope,)))
    selection = {"work_id": main.work_id, "source_branch_id": main.branch_id, "target_branch_id": child.branch_id,
                 "scene_id": scene_id}
    assert tool(runtime, "branch_scene_scopes", work_id=main.work_id, branch_id=main.branch_id)["branches"] == [{
        "branch_id": child.branch_id, "relationship": "CANDIDATE", "world_revision_id": trial["world_revision_id"],
        "title": "雨势试稿", "archived": False,
    }]
    assert tool(limited, "branch_scene_scopes", work_id=main.work_id, branch_id=main.branch_id)["branches"] == []
    with pytest.raises(DomainError) as denied:
        tool(limited, "branch_scene_compare", **selection)
    assert denied.value.code == "VIEW_DENIED"
    client = TestClient(create_app(kernel, library_bindings={operator["principal"]: binding}))
    assert client.post(f"/api/v1/works/{main.work_id}/branches/{main.branch_id}/production/branch_fork",
                       json=arguments, headers={"Authorization": f"Bearer {fixture['token']}"}).json() == trial

    def http(action, args):
        return client.post(f"/api/v1/library/{action}", json=args,
                           headers={"Authorization": f"Bearer {operator['token']}"})

    original = tool(runtime, "branch_scene_compare", **selection)
    assert original["status"] == "READY" and original["base_revision_ref"] == base
    assert http("branch_scene_compare", selection).json() == original
    args = {**selection, "preview_hash": original["preview_hash"], "reason": "建立工作稿",
            "acknowledge_world_difference": False, "idempotency_key": "seed-trial"}
    copied = tool(runtime, "branch_scene_apply", **args)
    assert http("branch_scene_apply", args).json() == copied
    assert child.read(scene_id=scene_id)["draft"]["fields"]["scene_text"] == "石阶上有雨。"
    scoped_admin = kernel.issue_grant(owner, main.work_id, role_id="control_operator",
                                     branch_ids=[main.branch_id], capabilities=["READ", "ADMIN"])["principal"]
    with pytest.raises(DomainError) as raw_denied:
        kernel.get_artifact(scoped_admin, main.work_id, copied["revision_ref"])
    assert raw_denied.value.code == "VIEW_DENIED"

    edited = child.submit(trial, copied["revision_ref"], {"scene_text": "屋脊积着雨水。"},
                         "试写不同落点", "trial-edit", scene_id=scene_id)["revision_ref"]
    selection.update(source_branch_id=child.branch_id, target_branch_id=main.branch_id)
    review = tool(runtime, "branch_scene_compare", **selection)
    assert review["status"] == "READY" and review["source_revision_ref"] == edited
    assert review["fork_world_ref"] == parent and review["base_world_ref"] == trial
    accepted = tool(runtime, "branch_scene_apply", **{**args, **selection, "preview_hash": review["preview_hash"],
                                                     "idempotency_key": "accept-trial"})
    stage = child.submit(trial, edited, {"scene_text": "檐下落着雨水。"}, "下一次试稿", "trial-second",
                         scene_id=scene_id)
    review = tool(runtime, "branch_scene_compare", **selection)
    assert review["status"] == "READY" and review["base_kind"] == "LAST_TRANSFER"
    main.submit(parent, accepted["revision_ref"], {"scene_text": "有人从石阶下来。"}, "独立改稿", "main-edit",
                scene_id=scene_id)
    with pytest.raises(DomainError) as changed:
        tool(runtime, "branch_scene_apply", **{**args, **selection, "preview_hash": review["preview_hash"],
                                            "idempotency_key": "accept-trial-second"})
    assert changed.value.code == "DRAFT_VERSION_CONFLICT"
    assert tool(runtime, "branch_scene_compare", **selection)["status"] == "CONFLICT"
    assert main.read(scene_id=scene_id)["draft"]["fields"]["scene_text"] == "有人从石阶下来。"
    assert main.read(base, scene_id=scene_id)["draft"]["fields"]["scene_text"] == "石阶上有雨。"
    with kernel.db.uow() as repo:
        assert repo.remove_current_author_scene(main.work_id, child.branch_id, scene_id, stage["revision_ref"])
    reverse = {**selection, "target_branch_id": child.branch_id, "source_branch_id": main.branch_id}
    assert tool(runtime, "branch_scene_compare", **reverse)["status"] == "CONFLICT"
    trial_admin = McpRuntime(kernel, owner, ProjectBinding(main.work_id, child.branch_id))
    archive = {"archived": True, "expected_version": 0, "idempotency_key": "archive-editorial-trial"}
    assert invoke_bound_tool(trial_admin, "nf_project_branch_archive", archive)["archived"]
    assert tool(runtime, "branch_scene_apply", **args) == copied
    assert child.submit(trial, edited, {"scene_text": "檐下落着雨水。"}, "下一次试稿", "trial-second",
                         scene_id=scene_id) == stage
    assert child.read(stage["revision_ref"], scene_id=scene_id)["draft"]["fields"]["scene_text"] == "檐下落着雨水。"
    assert not child.list_scenes()["can_submit"]
    with pytest.raises(DomainError) as archived:
        child.submit(trial, None, {"placement": {"volume": 1, "chapter": 1, "position": 1, "title": "改"},
            "scene_text": "不能覆盖历史。"}, "检查归档保护", "archived-write", scene_id=scene_id)
    assert archived.value.code == "BRANCH_ARCHIVED"
    with pytest.raises(DomainError) as unopened:
        invoke_bound_tool(trial_admin, "nf_project_queue_intake", {
            "paused": False, "expected_version": 1, "idempotency_key": "archived-intake",
        })
    assert unopened.value.code == "BRANCH_ARCHIVED"
    with pytest.raises(IntegrityError), kernel.db.uow() as repo:
        repo.change("branches", {"branch_id": child.branch_id}, {"queue_paused": False})
    released = invoke_bound_tool(trial_admin, "nf_project_branch_archive", {
        "archived": False, "expected_version": 1, "idempotency_key": "unarchive-editorial-trial",
    })
    assert not released["archived"] and released["paused"]
    assert child.list_scenes()["can_submit"]


def test_series_orders_and_pinned_world_match_mcp_and_http(kernel_env):
    kernel = kernel_env["kernel"]
    first, second = load_fixture(kernel), load_fixture(kernel, "white_bridge")
    operator, scope = editorial(kernel, first)
    other, second_scope = editorial(kernel, second)
    reader, reader_scope = editorial(kernel, first)
    universe, main, spinoff = (str(uuid4()) for _ in range(3))
    binding = LibraryBinding(scope.work_id, scope.branch_id, (scope, second_scope), writable=True)
    limited = LibraryBinding(
        scope.work_id, scope.branch_id, (reader_scope,), readable_universes=(universe,)
    )
    runtime = McpRuntime(kernel, operator["principal"], binding)
    reader_runtime = McpRuntime(kernel, reader["principal"], limited)
    app = create_app(
        kernel, library_bindings={operator["principal"]: binding, reader["principal"]: limited}
    )
    client = TestClient(app)

    def http(grant, op, args):
        return client.post(
            f"/api/v1/library/{op}",
            headers={"Authorization": f"Bearer {grant['token']}"},
            json=args,
        )

    checkpoint, request = update(
        runtime, universe, 0, {"kind": "create_universe", "title": "试验宇宙"}
    )
    assert http(operator, "update", request).json() == checkpoint
    assert http(other, "list", {}).status_code == 403
    assert not http(reader, "list", {}).json()["can_create"]
    assert http(reader, "update", request).status_code == 403
    for series_id, parent_id, title in ((main, None, "正传"), (spinoff, main, "支线")):
        checkpoint, _ = update(
            runtime,
            universe,
            checkpoint["epoch"],
            {
                "kind": "put_series",
                "series_id": series_id,
                "parent_series_id": parent_id,
                "title": title,
            },
        )
    with pytest.raises(DomainError) as cycle:
        update(
            runtime,
            universe,
            checkpoint["epoch"],
            {
                "kind": "put_series",
                "series_id": main,
                "parent_series_id": spinoff,
                "title": "正传",
            },
        )
    assert cycle.value.code == "LIBRARY_SERIES_CYCLE"
    main_first, main_second, secondary_first = (str(uuid4()) for _ in range(3))
    for member, series, fixture, ranks, categories in (
        (main_first, main, first, (1, None, 0), ["玄幻"]),
        (main_second, main, second, (1, 0, None), ["科幻"]),
        (secondary_first, spinoff, first, (None, 1, 1), ["玄幻"]),
    ):
        checkpoint, _ = update(
            runtime,
            universe,
            checkpoint["epoch"],
            {
                "kind": "put_membership",
                "membership_id": member,
                "series_id": series,
                "world_ref": fixture["world_ref"],
                "canon_role": "MAIN" if series == main else "CROSSOVER",
                "story_order": ranks[0],
                "publication_order": ranks[1],
                "reading_order": ranks[2],
                "categories": categories,
            },
        )

    def ids(page):
        return [member["membership_id"] for member in page["memberships"]]

    query = {"universe_id": universe, "page_size": 1}
    seen = []
    while True:
        page = http(operator, "list", query).json()
        assert page == tool(runtime, "list", **query)
        seen.extend(ids(page))
        if page["next_cursor"] is None:
            break
        query["cursor"] = page["next_cursor"]
    assert seen == [*sorted((main_first, main_second)), secondary_first]
    assert ids(tool(runtime, "list", universe_id=universe, order_mode="publication")) == [
        main_second,
        secondary_first,
        main_first,
    ]
    assert ids(
        tool(runtime, "list", universe_id=universe, order_mode="reading", category="玄幻")
    ) == [
        main_first,
        secondary_first,
    ]
    reader_page = http(reader, "list", {"universe_id": universe}).json()
    assert ids(reader_page) == [main_first, secondary_first]
    assert reader_page["categories"] == ["玄幻"]
    assert not reader_page["eligible_works"] and not reader_page["universe"]["can_edit"]
    assert http(reader, "subjects", {"membership_id": main_second}).status_code == 403
    for grant, fixture in ((operator, first), (other, second)):
        world = fixture["world_ref"]
        desk = WorldDraftService(kernel, grant["principal"], world["work_id"], world["branch_id"])
        draft = desk.submit(world, None, {"premise": "校验达到100%时才开门。"}, "语句检索", "draft-text")
        desk.submit(world, draft["revision_ref"], {"history": "旧文字出现100次。"}, "保留旧记录", "world-history")
    cross_scope = {"universe_id": universe, "keyword": "100%"}
    hits = tool(runtime, "search", **cross_scope)
    assert len(hits["results"]) == 2
    assert all(hit["field"] == "premise" and hit["excerpt"] == "校验达到100%时才开门。" for hit in hits["results"])
    reader_hits = http(reader, "search", cross_scope).json()
    assert reader_hits == tool(reader_runtime, "search", **cross_scope)
    assert [hit["world_ref"]["work_id"] for hit in reader_hits["results"]] == [first["world_ref"]["work_id"]]
    assert len(tool(runtime, "search", universe_id=universe, keyword="旧文字")["results"]) == 2
    second_hit = next(hit for hit in hits["results"] if hit["world_ref"]["work_id"] == second["world_ref"]["work_id"])
    source = {"universe_id": universe, "world_ref": second_hit["world_ref"], "revision_ref": second_hit["revision_ref"]}
    assert tool(runtime, "search_read", **source)["fields"]["history"] == "旧文字出现100次。"
    assert http(reader, "search_read", source).status_code == 403
    page = tool(runtime, "search", **cross_scope, limit=1)
    following = tool(runtime, "search", **cross_scope, limit=1, after=page["next_cursor"])
    assert page["results"] + following["results"] == hits["results"]

    pinned = first["world_ref"]
    current = run_command(
        kernel,
        first["principal"],
        pinned,
        "DESTROY_ITEM",
        {"item_id": first["ids"]["sword"], "at": point(40)},
    )["world_ref"]
    assert current != pinned
    request = {
        "membership_id": main_first,
        "page_size": 10,
        "knowledge_cut": {"plane": "WORLD"},
        "subject_time": {"kind": "POINT", "at": point(40)},
        "query": {
            "kind": "TIMELINE",
            "subject_ids": [first["ids"]["sword"]],
            "entry_kinds": ["FACT"],
            "time_axis": "SOURCE",
            "include_inactive": False,
        },
    }
    historic = http(reader, "query", request).json()
    assert historic == tool(reader_runtime, "query", **request)
    assert historic["world_ref"] == pinned and historic["payload"]["entries"] == []
    assert tool(reader_runtime, "subjects", membership_id=main_first)["world_ref"] == pinned

    old_page = tool(runtime, "list", universe_id=universe, page_size=1)
    kernel.revoke_grant(second["principal"], second_scope.principal.grant_id)
    revoked, missing = [
        http(operator, "subjects", {"membership_id": key}) for key in (main_second, str(uuid4()))
    ]
    assert revoked.status_code == missing.status_code == 403
    assert revoked.json()["safe_message"] == missing.json()["safe_message"]
    assert (
        http(
            operator, "list", {"universe_id": universe, "cursor": old_page["next_cursor"]}
        ).status_code
        == 409
    )
    assert not tool(runtime, "list", universe_id=universe, category="科幻")["memberships"]


@pytest.mark.concurrency
def test_library_owner_compare_and_set_emits_one_committed_edit(kernel_env):
    kernel = kernel_env["kernel"]
    operator, scope = editorial(kernel, load_fixture(kernel))
    runtime = McpRuntime(
        kernel,
        operator["principal"],
        LibraryBinding(scope.work_id, scope.branch_id, (scope,), writable=True),
    )
    universe = str(uuid4())
    receipt, original = update(runtime, universe, 0, {"kind": "create_universe", "title": "初稿"})
    assert receipt["epoch"] == 1

    def rename(title):
        try:
            return update(runtime, universe, 1, {"kind": "rename_universe", "title": title})
        except DomainError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(rename, ["修订甲", "修订乙"]))
    assert results.count("LIBRARY_VERSION_CONFLICT") == 1
    winner, request = next(result for result in results if isinstance(result, tuple))
    assert tool(runtime, "update", **request) == winner
    assert tool(runtime, "update", **original) == receipt
    with pytest.raises(DomainError) as conflict:
        tool(
            runtime,
            "update",
            **{**request, "change": {"kind": "rename_universe", "title": "复用键"}},
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    with kernel.db.uow(write=False) as repo:
        events = repo.many("outbox", {"topic": "library.changed", "aggregate_id": universe})
    assert {event["payload"]["receipt"]["epoch"] for event in events} == {1, 2}
    assert len(events) == 2


def test_approved_setting_revision_and_per_work_pins(kernel_env):
    kernel = kernel_env["kernel"]
    source, prequel = load_fixture(kernel, "white_bridge"), load_fixture(kernel)
    unrelated = load_fixture(kernel)
    operator, source_scope = editorial(kernel, source)
    prequel_editor, prequel_scope = editorial(kernel, prequel)
    _, unrelated_scope = editorial(kernel, unrelated)
    prequel_world = prequel["world_ref"]
    admin = McpRuntime(kernel, prequel["principal"], ProjectBinding(prequel_scope.work_id, prequel_scope.branch_id))
    trial = invoke_bound_tool(admin, "nf_project_branch_fork", {
        "world_ref": prequel_world, "title": "仓储试稿", "idempotency_key": "setting-impact-trial",
    })
    trial_editor, trial_scope = editorial(kernel, {**prequel, "world_ref": trial})
    binding = LibraryBinding(source_scope.work_id, source_scope.branch_id,
                             (source_scope, prequel_scope, trial_scope, unrelated_scope), writable=True)
    runtime = McpRuntime(
        kernel,
        operator["principal"],
        binding,
    )
    universe, series, other_series, setting, origin, target, candidate, other, v1, v2 = (str(uuid4()) for _ in range(10))
    checkpoint, _ = update(runtime, universe, 0, {"kind": "create_universe", "title": "试验宇宙"})

    def edit(change):
        nonlocal checkpoint
        checkpoint, request = update(runtime, universe, checkpoint["epoch"], change)
        return checkpoint, request

    edit(
        {"kind": "put_series", "series_id": series, "parent_series_id": None, "title": "正传与前传"}
    )
    edit({"kind": "put_series", "series_id": other_series, "parent_series_id": None, "title": "旁支系列"})
    wr = source["world_ref"]
    target_world = prequel["world_ref"]
    for member, ref in ((origin, wr), (target, target_world), (candidate, trial), (other, unrelated["world_ref"])):
        edit(
            {
                "kind": "put_membership",
                "membership_id": member,
                "series_id": other_series if member == other else series,
                "world_ref": ref,
                "canon_role": "MAIN" if member == origin else "PREQUEL",
                "story_order": None,
                "publication_order": None,
                "reading_order": None,
                "categories": [],
            }
        )

    designer = kernel.issue_grant(
        source["principal"],
        wr["work_id"],
        role_id="world_designer",
        capabilities=["READ", "ARTIFACT_WRITE"],
        planes=["WORLD"],
        max_story_time=point(100),
    )["principal"]
    with kernel.db.uow(write=False) as repo:
        work = repo.one("works", {"work_id": wr["work_id"]})
        setup = repo.one("artifacts", {"work_id": wr["work_id"], "kind": "INITIAL_SETUP"})
    plan = PlanningService(kernel)
    ids = source["ids"]
    texts = ("仓储点凭单印开门。", "仓储点按两道印记开门。")
    refs = []
    for content in texts:
        item_id = str(uuid4())
        dossier = {
            "schema_version": "2.1",
            "dossier_id": item_id,
            "input_world_ref": wr,
            "ruleset_ref": work["rules_ref"],
            "initial_setup_ref": {
                key: setup[key] for key in ("artifact_id", "artifact_revision_id", "sha256")
            },
            "background_entity_ids": [ids["smith2"], ids["sword2"]],
            "factions": [
                {
                    "entity_id": ids["sect"],
                    "decision_maker_id": ids["master"],
                    "independent_goal": "冬季守桥",
                    "without_protagonist_action": "定时检查物资",
                    "constraints": ["按当季领用"],
                }
            ],
            "sections": {
                field: content
                for field in ("geography", "history", "institutions", "resources", "powers")
            },
            "open_questions": [],
            "source_event_refs": [],
            "proposed_world_changes": [],
        }
        dossier_ref = plan.save_world_dossier(designer, dossier, item_id)
        review_ref = plan.review_world_dossier(
            source["principal"], wr, dossier_ref, "APPROVED", [], item_id
        )
        refs.append((dossier_ref, review_ref))
    publish = {
        "kind": "publish_setting",
        "setting_id": setting,
        "source_membership_id": origin,
        "title": "仓储权限",
        "category": "制度",
        "section": "institutions",
    }
    with pytest.raises(DomainError) as foreign_review:
        edit(
            {
                **publish,
                "setting_version_id": v1,
                "dossier_ref": refs[0][0],
                "review_ref": refs[1][1],
            }
        )
    assert foreign_review.value.code == "LIBRARY_SETTING_REVIEW_REQUIRED"
    for number, version, (dossier_ref, review_ref) in zip((1, 2), (v1, v2), refs, strict=True):
        receipt, expected = edit(
            {
                **publish,
                "setting_version_id": version,
                "dossier_ref": dossier_ref,
                "review_ref": review_ref,
            }
        )
        assert receipt["version_number"] == number
        assert tool(runtime, "update", **expected) == receipt

    for member, version, ref in ((origin, v2, wr), (target, v1, target_world), (candidate, v1, trial),
                                 (other, v1, unrelated["world_ref"])):
        receipt, _ = edit(
            {
                "kind": "pin_setting",
                "setting_id": setting,
                "setting_version_id": version,
                "target_membership_id": member,
                "target_world_ref": ref,
            }
        )
        edition = tool(runtime, "settings", universe_id=universe, target_membership_id=member)[
            "settings"
        ][0]
        assert edition["setting_version_id"] == v2
        assert edition["pin"]["setting_version_id"] == receipt["setting_version_id"] == version
        assert edition["pin"]["target_world_ref"] == ref
    first = tool(runtime, "settings", universe_id=universe, setting_id=setting, page_size=1)
    earlier = tool(
        runtime,
        "settings",
        universe_id=universe,
        setting_id=setting,
        cursor=first["next_cursor"],
        page_size=1,
    )["settings"][0]
    assert earlier["setting_version_id"] == v1
    assert (
        tool(
            runtime, "setting_read", universe_id=universe, setting_id=setting, setting_version_id=v1
        )["content"]
        == texts[0]
    )
    draft_desk = WorldDraftService(kernel, trial_editor["principal"], trial_scope.work_id, trial_scope.branch_id)
    main_desk = WorldDraftService(kernel, prequel_editor["principal"], prequel_scope.work_id, prequel_scope.branch_id)
    body = "𠮷将旧印按上库门。"
    patch = {"placement": {"volume": 1, "chapter": 3, "position": 1, "title": "开库"}, "scene_text": body}
    scope = {"universe_id": universe, "setting_id": setting, "target_membership_id": candidate}
    import_args = {"world_ref": trial, "source": "第三章 开库\n" + body}
    staged = draft_desk.import_stage(**import_args, preview_sha256=draft_desk.import_preview(**import_args)["preview_sha256"])
    batch = staged["batch_id"]
    draft_desk.import_apply(batch_id=batch, expected_index=0, world_ref=trial)
    [imported] = draft_desk.list_scenes()["scenes"]
    scene = imported["scene_id"]
    rev = draft_desk.read(scene_id=scene)["current_ref"]
    main_rev = main_desk.submit(target_world, None, patch, "正稿保留旧制度", "main-store", scene_id=scene)["revision_ref"]
    request = {**scope, "scene_id": scene, "revision_ref": rev, "setting_version_id": v1,
               "passage": {"start": 1, "end": len(body), "excerpt": body[1:]}, "idempotency_key": "trial-usage"}
    with pytest.raises(DomainError) as wrong_text:
        tool(runtime, "setting_usage_record", **{**request, "passage": {**request["passage"], "excerpt": body}})
    assert wrong_text.value.code == "INVALID_EVIDENCE"
    usage = tool(runtime, "setting_usage_record", **request)
    withdrawal = draft_desk.import_withdraw_preview(batch_id=batch)
    [protected] = withdrawal["items"]
    assert protected["status"] == "REFERENCED" and "SETTING_USAGE" in protected["dependencies"]
    draft_desk.import_withdraw(batch_id=batch, preview_sha256=withdrawal["preview_sha256"])
    assert draft_desk.read(scene_id=scene)["current_ref"] == rev
    tool(runtime, "setting_usage_record", **{**request, "target_membership_id": target, "revision_ref": main_rev})
    assert usage["evidence"]["placement"]["chapter"] == 3
    assert usage["evidence"]["span"]["unit"] == "UNICODE_CODEPOINT"
    preview_request = {**scope, "scene_id": scene, "setting_version_id": v2}
    preview = tool(runtime, "setting_impacts", **preview_request)
    assert preview["comparison"]["affected_usage_count"] == 1 and preview["comparison"]["source_changed"]
    assert preview["comparison"]["content"] == texts[1] and preview["adopted"]["content"] == texts[0]
    assert preview["usages"] == [usage] and not preview["impacts"]
    assert preview["scene"]["current_ref"] == rev and preview["scene"]["draft"]["fields"]["scene_text"] == body
    client = TestClient(create_app(kernel, library_bindings={operator["principal"]: binding}))

    def http(action, args):
        response = client.post(f"/api/v1/library/{action}", json=args,
                               headers={"Authorization": f"Bearer {operator['token']}"})
        assert response.status_code == 200, response.json()
        return response.json()

    assert http("setting_impacts", preview_request) == preview
    accepted, _ = edit({"kind": "pin_setting", "setting_id": setting, "setting_version_id": v2,
                        "target_membership_id": candidate, "target_world_ref": trial})
    assert accepted["impact_count"] == 1
    [impact] = tool(runtime, "setting_impacts", **scope)["impacts"]
    assert impact["original"] == usage["evidence"] and impact["status"] == "PENDING"
    assert http("setting_usage_record", request) == usage
    for member in (target, other):
        preserved = tool(runtime, "setting_impacts", **{**scope, "target_membership_id": member})
        assert preserved["adopted"]["setting_version_id"] == v1 and not preserved["impacts"]
    limited = McpRuntime(kernel, operator["principal"],
                         LibraryBinding(source_scope.work_id, source_scope.branch_id, (source_scope, prequel_scope)))
    with pytest.raises(DomainError) as denied:
        tool(limited, "setting_impacts", **scope)
    assert denied.value.code == "VIEW_DENIED"
    hidden_setting = str(uuid4())
    edit({**publish, "setting_id": hidden_setting, "setting_version_id": str(uuid4()),
          "dossier_ref": refs[0][0], "review_ref": refs[0][1]})
    no_source = McpRuntime(kernel, operator["principal"],
                           LibraryBinding(source_scope.work_id, source_scope.branch_id, (trial_scope,)))
    with pytest.raises(DomainError) as hidden_setting_denied:
        tool(no_source, "setting_impacts", **{**scope, "setting_id": hidden_setting})
    assert hidden_setting_denied.value.code == "VIEW_DENIED"

    def review(current, kind, **fields):
        return {**scope, "impact_id": current["impact_id"], "expected_epoch": current["epoch"],
                "idempotency_key": str(uuid4()), "change": {"kind": kind, **fields}}

    wrong_branch = review(impact, "ASSIGN", grant_id=prequel_editor["principal"].grant_id)
    with pytest.raises(DomainError) as denied_assign:
        tool(runtime, "setting_impact_review", **wrong_branch)
    assert denied_assign.value.code == "VIEW_DENIED"
    assign = review(impact, "ASSIGN", grant_id=trial_editor["principal"].grant_id)
    assigned = http("setting_impact_review", assign)
    assert assigned["status"] == "ASSIGNED" and tool(runtime, "setting_impact_review", **assign) == assigned
    body = "𠮷先验木牌，再以副印开库。"
    updated = draft_desk.submit(trial, rev, {"scene_text": body}, "符合两道印记", "trial-correct", scene_id=scene)
    preceding = str(uuid4())
    other_revision = draft_desk.submit(trial, None, {"scene_text": "他们等雨停。", "placement": {
        "volume": 1, "chapter": 2, "position": 1, "title": "等雨",
    }}, "准备上一场", "merge-previous", scene_id=preceding)["revision_ref"]
    merge = {"world_ref": trial, "action": "MERGE", "first": {"scene_id": preceding, "revision_ref": other_revision},
             "second": {"scene_id": scene, "revision_ref": updated["revision_ref"]}}
    structure = draft_desk.structure_preview(**merge)
    assert "SETTING_USAGE" in structure["dependencies"]
    with pytest.raises(DomainError) as protected_merge:
        draft_desk.structure_apply(**merge, preview_sha256=structure["preview_sha256"], reason="拟合并",
                                   idempotency_key="protected-scene")
    assert protected_merge.value.code == "SCENE_HAS_DEPENDENCIES"
    check = review(assigned, "RECHECK", revision_ref=updated["revision_ref"], decision="CORRECTED", reason="两次核验都写明",
                   passage={"start": 1, "end": len(body), "excerpt": body[1:]})
    checked = tool(runtime, "setting_impact_review", **check)
    changed = draft_desk.submit(trial, updated["revision_ref"], {"scene_text": body + "门内亮起灯。"},
                                "补充环境", "trial-light", scene_id=scene)
    with pytest.raises(DomainError) as stale_recheck:
        tool(runtime, "setting_impact_review", **review(checked, "CLOSE"))
    assert stale_recheck.value.code == "SETTING_REVIEW_STALE"
    check = {**check, "expected_epoch": checked["epoch"], "idempotency_key": str(uuid4()),
             "change": {**check["change"], "revision_ref": changed["revision_ref"]}}
    checked = http("setting_impact_review", check)
    close = review(checked, "CLOSE")
    closed = tool(runtime, "setting_impact_review", **close)
    assert closed["status"] == "CLOSED" and http("setting_impact_review", close) == closed
    result = tool(runtime, "setting_impacts", **scope)
    assert result["usages"][0]["setting_version_id"] == v2
    assert result["usages"][0]["evidence"]["draft_ref"] == changed["revision_ref"]
    history = draft_desk.history(section="MANUSCRIPT")["entries"]
    assert {record["topic"] for record in history} >= {
        "author.setting_usage_recorded", "author.setting_impacts_opened", "author.setting_impact_assign",
        "author.setting_impact_recheck", "author.setting_impact_close",
    }
    setting_transfer = {"universe_id": universe, "setting_id": setting, "target_membership_id": target,
                        "source_branch_id": trial["branch_id"]}
    current_transfer = http("branch_setting_preview", setting_transfer)
    assert current_transfer == tool(runtime, "branch_setting_preview", **setting_transfer)
    assert current_transfer["status"] == "CONFLICT" and current_transfer["baseline_recorded"]
    assert current_transfer["source"]["content"] == texts[1] and current_transfer["target"]["content"] == texts[0]
    transfer = {**setting_transfer, "preview_sha256": current_transfer["preview_sha256"],
                "acknowledge_conflict": False, "reason": "逐条核对后采纳新制度", "idempotency_key": str(uuid4())}
    with pytest.raises(DomainError) as unresolved:
        tool(runtime, "branch_setting_apply", **transfer)
    assert unresolved.value.code == "SETTING_PIN_CONFLICT"
    transfer["acknowledge_conflict"] = True
    transferred = http("branch_setting_apply", transfer)
    assert transferred["resolved_conflict"] and transferred["impact_count"] == 1
    assert tool(runtime, "branch_setting_apply", **transfer) == transferred
    assert tool(runtime, "branch_setting_preview", **setting_transfer)["status"] == "ALREADY_SAME"
    checkpoint = transferred

    frozen_fixture = setup_batch(kernel, fixture=prequel)
    published_scope = {**scope, "target_membership_id": target}
    published_texts = ["灯火照着𠮷字。", "𠮷将副印按上库门。"]
    publications = [accept_draft(kernel, frozen_fixture, write_scene(kernel, frozen_fixture, index, text))
                    for index, text in enumerate(published_texts)]
    binding_proof = binding_for(frozen_fixture, publications)
    approval = approve_binding(kernel, frozen_fixture, binding_proof)
    frozen = ReleaseService(kernel).freeze(prequel["principal"],
        release_request(frozen_fixture, binding_proof, approval["approval_ref"]), "published-setting-impacts")
    published_scene = frozen_fixture["scenes"][1]["scene_contract"]["scene_id"]
    author_revision = main_desk.submit(target_world, None, {
        "placement": {"volume": 1, "chapter": 4, "position": 1, "title": "归藏"}, "scene_text": published_texts[1],
    }, "登记已审稿", "published-citation", scene_id=published_scene)["revision_ref"]
    tool(runtime, "setting_usage_record", **{**published_scope, "scene_id": published_scene, "revision_ref": author_revision,
        "setting_version_id": v2, "idempotency_key": "pub-setting-evidence",
        "passage": {"start": 1, "end": len(published_texts[1]), "excerpt": published_texts[1][1:]}})
    schedule = {"channel": "试演渠道", "unit": "归藏", "planned_at": "2026-11-28T20:00:00+08:00",
                "release_ref": frozen["release_ref"], "scene_indices": [0, 1], "expected_epoch": 0,
                "idempotency_key": "setting-pub-schedule"}
    planned = main_desk.publication_schedule(**schedule)
    exact = {key: planned[key] for key in ("entry_id", "revision_ref")}
    export = main_desk.publication_export(**exact, format="TXT")
    reported = main_desk.publication_record(**exact, expected_epoch=1, external_id="released-04",
        published_at="2026-11-27T20:00:00+08:00", evidence="隔离渠道回执", format="TXT",
        export_sha256=export["sha256"], idempotency_key="setting-pub-report")
    main_desk.publication_schedule(**{**schedule, "scene_indices": [0], "expected_epoch": 2,
                                      "idempotency_key": "setting-pub-replan"})
    edit({"kind": "pin_setting", "setting_id": setting, "setting_version_id": v1,
          "target_membership_id": target, "target_world_ref": target_world})
    pub_impact = next(row for row in tool(runtime, "setting_impacts", **published_scope)["impacts"]
                      if row["original"]["scene_id"] == published_scene)
    locate = {**published_scope, "impact_id": pub_impact["impact_id"]}
    located = http("setting_publications", locate)
    assert located == tool(runtime, "setting_publications", **locate)
    [hit] = located["matches"]
    assert located["reports_examined"] == 1 and hit["publication_ref"] == reported["revision_ref"]
    assert hit["basis"] == "IDENTICAL_FROZEN_TEXT" and hit["scene_span"]["start"] == 1
    assert hit["export_span"]["start"] == len(published_texts[0]) + 3
    assert export["text"][hit["export_span"]["start"]:hit["export_span"]["end"]] == hit["excerpt"]
    plan_reader = kernel.issue_grant(prequel["principal"], target_world["work_id"], role_id="human_editor",
        branch_ids=[target_world["branch_id"]], planes=["PLAN"], capabilities=["READ", "PLAN_READ"], max_story_time=FULL_STORY)
    branch_read = LibraryWork(target_world["work_id"], target_world["branch_id"], plan_reader["principal"])
    reader_runtime = McpRuntime(kernel, operator["principal"],
        LibraryBinding(source_scope.work_id, source_scope.branch_id, (source_scope, branch_read)))
    with pytest.raises(DomainError) as no_publication_scope:
        tool(reader_runtime, "setting_publications", **locate)
    assert no_publication_scope.value.code == "VIEW_DENIED"
    with kernel.db.uow(write=False) as repo:
        assert kernel.head(repo, wr["work_id"], wr["branch_id"]) == wr
        assert kernel.head(repo, target_world["work_id"], target_world["branch_id"]) == target_world
    # Advancing the target blocks an adoption that still refers to its former world.
    run_command(
        kernel,
        prequel["principal"],
        target_world,
        "DESTROY_ITEM",
        {"item_id": prequel["ids"]["sword"], "at": point(40)},
    )
    with pytest.raises(DomainError) as stale:
        edit(
            {
                "kind": "pin_setting",
                "setting_id": setting,
                "setting_version_id": v2,
                "target_membership_id": target,
                "target_world_ref": target_world,
            }
        )
    assert stale.value.code == "HEAD_CONFLICT"
