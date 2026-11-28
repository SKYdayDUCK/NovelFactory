from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from novel_factory.application.audit_log import LogService
from novel_factory.application.bound_tools import invoke_bound_tool
from novel_factory.application.mcp_runtime import AuthorDeskBinding, McpRuntime
from novel_factory.application.queries import WorldQueryService
from novel_factory.application.world_drafts import FULL_STORY, WorldDraftService
from novel_factory.domain.errors import DomainError
from novel_factory.fixtures import entity_value, load_fixture, point, run_command
from novel_factory.interfaces.http import create_app

pytestmark = [pytest.mark.postgres, pytest.mark.integration]


def test_relationship_changes_keep_sibling_edges_and_query_incoming(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world, owner = fixture["world_ref"], fixture["principal"]
    protagonist, friend, rival = (fixture["ids"][name] for name in ("protagonist", "friend", "rival"))
    first = {"subject_id": protagonist, "predicate": "trusts", "object_value": entity_value(friend), "at": point(2)}
    second = {**first, "object_value": entity_value(rival), "at": point(3)}
    added = run_command(kernel, owner, world, "ADD_RELATION", first)["world_ref"]
    both = run_command(kernel, owner, added, "ADD_RELATION", second)["world_ref"]
    with pytest.raises(DomainError) as duplicate:
        run_command(kernel, owner, both, "ADD_RELATION", {**first, "at": point(4)})
    assert duplicate.value.code == "ALREADY_EXISTS"
    ended = run_command(kernel, owner, both, "END_RELATION", {**first, "at": point(4)})["world_ref"]
    reader = kernel.issue_grant(owner, world["work_id"], role_id="human_editor", planes=["PLAN", "WORLD"],
                                capabilities=["READ", "GRAPH_READ"], max_story_time=FULL_STORY)["principal"]
    runtime = McpRuntime(kernel, reader, AuthorDeskBinding(world["work_id"], world["branch_id"]))
    query = {"kind": "NEIGHBORHOOD", "seed_ids": [friend], "predicates": ["trusts"], "max_hops": 1, "max_edges": 10}

    def edges(ref, at, **filters):
        result = invoke_bound_tool(runtime, "nf_world_draft_query", {
            "world_ref": ref, "knowledge_cut": {"plane": "WORLD"}, "subject_time": {"kind": "POINT", "at": point(at)},
            "page_size": 10, "query": {**query, **filters},
        })
        return {(row["subject_id"], row["object_value"]["entity_id"]) for row in result["payload"]["relations"]}

    assert edges(both, 4) == set()
    assert edges(both, 4, direction="BOTH") == {(protagonist, friend)}
    assert edges(ended, 3, seed_ids=[protagonist]) == {(protagonist, friend), (protagonist, rival)}
    assert edges(ended, 4, seed_ids=[protagonist]) == {(protagonist, rival)}
    assert edges(ended, 4, direction="BOTH") == set()


def desk(kernel, fixture, role, *, branch=None, cutoff=None):
    world = fixture["world_ref"]
    branch_id = branch or world["branch_id"]
    principal = kernel.issue_grant(
        fixture["principal"],
        world["work_id"],
        role_id=role,
        planes=["PLAN"],
        capabilities=["READ", "ARTIFACT_WRITE"],
        branch_ids=[branch_id],
        max_story_time=cutoff or FULL_STORY,
    )["principal"]
    return WorldDraftService(kernel, principal, world["work_id"], branch_id)


def test_manuscript_import_preserves_original_and_resumes_across_transports(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world, owner = fixture["world_ref"], fixture["principal"]
    editor = kernel.issue_grant(
        owner, world["work_id"], role_id="human_editor", planes=["PLAN"],
        capabilities=["READ", "ARTIFACT_WRITE"], branch_ids=[world["branch_id"]], max_story_time=FULL_STORY,
    )
    runtime = McpRuntime(kernel, editor["principal"], AuthorDeskBinding(world["work_id"], world["branch_id"]))
    service = runtime.author_desk()
    filename = f"/api/v1/works/{world['work_id']}/branches/{world['branch_id']}/world-draft"
    source = "第一卷\r\n第一章　雨停\r\n   雨停。🌧\r\n\r\n第二卷\r\n第一章　过道\r\n她搬了纸箱。\r\n第二章　早班\r\n她继续等。\r\n"
    args = {"world_ref": world, "source": source, "placements": [{"index": 2, "chapter": 3}]}

    def invoke(action, args):
        return invoke_bound_tool(runtime, "nf_world_draft_import_" + action, args)

    preview = invoke("preview", args)
    assert preview["problems"] == []
    assert [(row["volume"], row["chapter"], row["position"]) for row in preview["entries"]] == [
        (1, 1, 1), (2, 1, 1), (2, 3, 1),
    ]
    assert service.list_scenes()["scenes"] == []
    exact = {**args, "preview_sha256": preview["preview_sha256"]}
    with pytest.raises(DomainError, match="exact source"):
        invoke("stage", {**exact, "source": source + "末尾"})
    headers = {"Authorization": "Bearer " + editor["token"]}
    with TestClient(create_app(kernel)) as client:
        staged = client.post(filename + "/import_stage", headers=headers, json=exact)
        assert staged.status_code == 200, staged.text
        state = staged.json()
        batch_id = state["batch_id"]
        assert invoke("stage", exact) == state
        assert invoke("status", {"batch_id": batch_id, "entry_index": 0})["source_excerpt"]["text"] == (
            "   雨停。🌧\r\n\r\n"
        )
        first = {"batch_id": batch_id, "expected_index": 0, "world_ref": world, "limit": 1}
        assert invoke("apply", first)["next_index"] == 1
        assert invoke("apply", first)["next_index"] == 1
        scene = service.list_scenes()["scenes"][0]
        original = service.read(scene_id=scene["scene_id"])
        revised = service.submit(world, original["revision_ref"], {"scene_text": "作者继续改稿。"},
                                 "继续写", "author-revision", scene_id=scene["scene_id"])
        third_slot = {"volume": 2, "chapter": 3, "position": 1, "title": "另一场"}
        rival = str(uuid4())
        occupied = service.submit(world, None, {"placement": third_slot}, "临时占位", "occupied", scene_id=rival)
        next_chunk = {"batch_id": batch_id, "expected_index": 1, "world_ref": world}
        with pytest.raises(DomainError) as blocked:
            invoke("apply", next_chunk)
        assert blocked.value.code == "IMPORT_PLACEMENT_CONFLICT"
        assert invoke("status", {"batch_id": batch_id})["next_index"] == 1
        assert [(row["volume"], row["chapter"]) for row in service.list_scenes()["scenes"]] == [(1, 1), (2, 3)]
        service.submit(world, occupied["revision_ref"], {"placement": {**third_slot, "chapter": 4}},
                       "移开占位", "move-conflict", scene_id=rival)
        successor = run_command(kernel, owner, world, "DESTROY_ITEM", {
            "item_id": fixture["ids"]["sword"], "at": point(40),
        })["world_ref"]
        with pytest.raises(DomainError) as outdated_world:
            invoke("apply", next_chunk)
        assert outdated_world.value.code == "HEAD_CONFLICT"
        assert invoke("rebase", {**next_chunk, "prior_world_ref": world, "world_ref": successor})["next_index"] == 1
        with pytest.raises(DomainError) as outdated_batch:
            invoke("apply", next_chunk)
        assert outdated_batch.value.code == "IMPORT_CHECKPOINT_CONFLICT"
        second = client.post(filename + "/import_apply", headers=headers, json={**next_chunk, "world_ref": successor})
        assert second.status_code == 200, second.text
        assert second.json()["next_index"] == state["total"] == 3
        assert invoke("status", {"batch_id": batch_id}) == second.json()
    assert len(service.list_scenes()["scenes"]) == 4
    current = service.read(scene_id=scene["scene_id"])
    assert current["revision_ref"] == revised["revision_ref"]
    assert current["draft"]["import_source"] == original["draft"]["import_source"]
    log = service.history(section="MANUSCRIPT")
    applied = [entry for entry in log["entries"] if entry["topic"] == "author.import_applied"]
    assert [entry["next_index"] for entry in applied] == [3, 1]
    author = desk(kernel, fixture, "author_agent")
    start = preview["entries"][1]["start"]
    extraction = {"entry_index": 1, "start": start, "end": start + 7, "quote": "她搬了纸箱。\r",
                  "title": "纸箱", "category": "ITEM", "summary": "过道上曾有一只纸箱。"}
    with pytest.raises(DomainError) as false_quote:
        author.import_extractions_submit(batch_id=batch_id, candidates=[{**extraction, "quote": "她已搬走箱子。"}])
    assert false_quote.value.code == "EXTRACTION_SOURCE_MISMATCH"
    draft = author.import_extractions_submit(batch_id=batch_id, candidates=[extraction])["items"][0]
    assert invoke("extractions", {"batch_id": batch_id})["items"] == [draft]
    review = {"batch_id": batch_id, "candidate_id": draft["candidate_id"], "expected_ref": draft["revision_ref"],
              "decision": "CONFIRMED", "reason": "保留纸箱的出现位置。"}
    with pytest.raises(DomainError) as self_review:
        author.import_extraction_review(**review)
    assert self_review.value.code == "VIEW_DENIED"
    assert invoke("extraction_review", review)["status"] == "CONFIRMED"
    preliminary = invoke("withdraw_preview", {"batch_id": batch_id})
    protected = service.list_scenes()["scenes"][1]["scene_id"]
    pinned = service.read(scene_id=protected)["revision_ref"]
    service.checkpoint_save(scene_id=protected, base_ref=pinned, world_ref=successor,
                            body="另开的修改还未提交。", note="", reason="保留回退点")
    with pytest.raises(DomainError) as stale_withdrawal:
        invoke("withdraw", {"batch_id": batch_id, "preview_sha256": preliminary["preview_sha256"]})
    assert stale_withdrawal.value.code == "IMPORT_PREVIEW_CONFLICT"
    reviewed = invoke("withdraw_preview", {"batch_id": batch_id})
    assert [entry["status"] for entry in reviewed["items"]] == ["EDITED", "REFERENCED", "READY"]
    result = invoke("withdraw", {"batch_id": batch_id, "preview_sha256": reviewed["preview_sha256"]})
    assert result["withdrawn"]
    assert len(service.list_scenes()["scenes"]) == 3
    removed = reviewed["items"][2]
    assert service.read(scene_id=removed["scene_id"], revision_ref=removed["revision_ref"])["draft"]["fields"][
        "scene_text"
    ] == "她继续等。\r\n"


def test_private_scene_recovery_keeps_both_copies_and_their_original_baseline(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world = fixture["world_ref"]
    author, human = (desk(kernel, fixture, role) for role in ("author_agent", "human_editor"))
    runtime = McpRuntime(kernel, author.principal, AuthorDeskBinding(world["work_id"], world["branch_id"]))
    scene_id = str(uuid4())
    first = author.submit(world, None, {
        "scene_text": "雨落在同一条巷子里。", "placement": {"volume": 1, "chapter": 1, "position": 1, "title": "雨巷"},
    }, "开场", "first", scene_id=scene_id)
    source = first["revision_ref"]
    successor = human.submit(world, source, {"scene_text": "雨已停。"}, "定下开场", "edit", scene_id=scene_id)
    pending = {
        "scene_id": scene_id, "base_ref": source, "world_ref": world, "body": "她在巷口收伞。", "note": "",
        "reason": "桌面待恢复", "cursor": {"start": 2, "end": 3, "scroll": 0},
    }
    def save(args):
        return invoke_bound_tool(runtime, "nf_scene_draft_checkpoint_save", args)

    first_copy = save(pending)
    assert save(pending) == first_copy
    second_copy = save({**pending, "body": "她没有带伞。"})
    copies = author.checkpoint_list(scene_id=scene_id)["checkpoints"]
    assert {entry["checkpoint_id"] for entry in copies} == {first_copy["checkpoint_id"], second_copy["checkpoint_id"]}
    read = author.checkpoint_read(**first_copy)
    assert read["body"] == pending["body"] and read["cursor"] == pending["cursor"] and read["base_ref"] == source
    assert author.read(scene_id=scene_id)["revision_ref"] == successor["revision_ref"]
    assert human.checkpoint_list(scene_id=scene_id)["checkpoints"] == []
    with pytest.raises(DomainError) as denied:
        human.checkpoint_read(**first_copy)
    assert denied.value.code == "VIEW_DENIED"
    with kernel.db.uow(write=False) as repo:
        pointer = next(row for row in repo.many("selections", {"work_id": world["work_id"]})
                       if row["selection_kind"].endswith(first_copy["checkpoint_id"]))
    with pytest.raises(DomainError) as generic_read:
        kernel.get_artifact(fixture["principal"], world["work_id"], pointer["artifact_ref"])
    assert generic_read.value.code == "VIEW_DENIED"
    bookmark = author.bookmark_save(scene_id=scene_id, revision_ref=source, paragraph=0)
    assert author.bookmark_list()["bookmarks"] == [bookmark]
    assert human.bookmark_list()["bookmarks"] == []
    author.bookmark_remove(bookmark_id=bookmark["bookmark_id"])
    assert author.bookmark_list()["bookmarks"] == []
    assert author.read(scene_id=scene_id, revision_ref=source)["revision_ref"] == source


def test_batch_replacement_and_undo_keep_exact_scene_versions(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world = fixture["world_ref"]
    author, human = (desk(kernel, fixture, role) for role in ("author_agent", "human_editor"))
    scene_ids = [str(uuid4()), str(uuid4())]
    for chapter, scene_id in enumerate(scene_ids, 1):
        author.submit(world, None, {"placement": {
            "volume": 1, "chapter": chapter, "position": 1, "title": f"第{chapter}章",
        }, "scene_text": "黄色的门打开了。"}, "登记场次", f"new-chapter-{chapter}", scene_id=scene_id)
    runtime = McpRuntime(kernel, human.principal, AuthorDeskBinding(world["work_id"], world["branch_id"]))

    def invoke(action, args):
        return invoke_bound_tool(runtime, "nf_scene_draft_replace_" + action, args)

    args = {"world_ref": world, "find": "黄色", "replace": "白色", "volume": 1}
    preview = invoke("preview", args)
    second = author.read(scene_id=scene_ids[1])
    author.submit(world, second["revision_ref"], {"scene_text": "黄色的门没有打开。"}, "继续写", "continue",
                  scene_id=scene_ids[1])
    with pytest.raises(DomainError) as stale:
        invoke("apply", {**args, "preview_sha256": preview["preview_sha256"], "reason": "统一设定", "idempotency_key": "stale"})
    assert stale.value.code == "REPLACEMENT_PREVIEW_CONFLICT"
    assert author.read(scene_id=scene_ids[0])["draft"]["fields"]["scene_text"] == "黄色的门打开了。"
    checked = invoke("preview", args)
    commit = {**args, "preview_sha256": checked["preview_sha256"], "reason": "统一设定", "idempotency_key": "changed"}
    applied = invoke("apply", commit)
    assert invoke("apply", commit) == applied
    assert author.read(scene_id=scene_ids[1])["draft"]["fields"]["scene_text"] == "白色的门没有打开。"
    assert len(invoke("undo", {"batch_id": applied["batch_id"], "world_ref": world, "reason": "恢复原门色"})["items"]) == 2
    assert author.read(scene_id=scene_ids[0])["draft"]["fields"]["scene_text"] == "黄色的门打开了。"
    assert author.read(scene_id=scene_ids[1])["draft"]["fields"]["scene_text"] == "黄色的门没有打开。"


def test_scene_split_and_merge_keep_provenance_and_annotation_location(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world = fixture["world_ref"]
    service = desk(kernel, fixture, "human_editor")
    scene_id = str(uuid4())
    first, second = "她举起伞。🌧\r\n", "伞骨已经折断。\r\n"
    original = service.submit(world, None, {"placement": {
        "volume": 1, "chapter": 1, "position": 1, "title": "借伞",
    }, "scene_text": first + second}, "登记原稿", "first", scene_id=scene_id)
    annotated = service.submit(world, original["revision_ref"], {
        "annotation": {"action": "add", "paragraph": 1, "message": "这里要回收旧伤。"},
    }, "固定原段", "annotation", scene_id=scene_id)
    split = {"world_ref": world, "action": "SPLIT", "first": {
        "scene_id": scene_id, "revision_ref": annotated["revision_ref"],
    }, "new_placement": {"volume": 1, "chapter": 1, "position": 2, "title": "折断"}, "split_offset": len(first)}
    preview = service.structure_preview(**split)
    assert preview["result_bodies"] == [first, second]
    assert preview["annotations"][0]["target"] == {"result_index": 1, "paragraph": 0}
    result = service.structure_apply(**split, preview_sha256=preview["preview_sha256"],
                                     reason="改为两个节拍", idempotency_key="split-scenes")
    assert service.structure_read(operation_id=result["operation_id"]) == result
    left, right = ({key: output[key] for key in ("scene_id", "revision_ref")} for output in result["outputs"])
    merge = {"world_ref": world, "action": "MERGE", "first": left, "second": right}
    preview = service.structure_preview(**merge)
    assert preview["dependencies"] == []
    service.structure_apply(**merge, preview_sha256=preview["preview_sha256"],
                            reason="合并为一个镜头", idempotency_key="merge-scenes")
    assert len(service.list_scenes()["scenes"]) == 1
    assert service.read(scene_id=scene_id)["draft"]["fields"]["scene_text"] == first + "\n\n" + second
    assert service.read(**right)["draft"]["fields"]["scene_text"] == second


@pytest.mark.concurrency
def test_racing_authors_preserve_one_parent_and_field_provenance(kernel_env):
    k = kernel_env["kernel"]
    f = load_fixture(k)
    world = f["world_ref"]
    author, editor = (desk(k, f, role) for role in ("author_agent", "human_editor"))

    def submit(who, title):
        try:
            return who.submit(world, None, {"premise": title}, title, "first")
        except DomainError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(submit, who, title) for who, title in ((author, "雨城"), (editor, "浮山"))
        ]
        results = [call.result() for call in calls]
    assert results.count("DRAFT_VERSION_CONFLICT") == 1
    original = author.read()
    ref = original["revision_ref"]
    premise = original["draft"]["fields"]["premise"]
    patch = {"premise": premise, "editor_note": "保留旧愿名"}
    second = editor.submit(world, ref, patch, "续写约定", "next")
    assert editor.submit(world, ref, patch, "续写约定", "next") == second
    final = author.read()["draft"]
    assert final["changed_fields"] == ["editor_note"]
    assert final["field_sources"]["premise"] == original["draft"]["field_sources"]["premise"]
    assert final["field_sources"]["editor_note"] == {"role": "human_editor", "revision_number": 2}
    with pytest.raises(DomainError, match="already contain") as exc:
        author.submit(world, second["revision_ref"], patch, "再存一次", "noop")
    assert exc.value.code == "NO_CHANGES"
    assert author.read(ref)["draft"] == original["draft"]


def test_fenced_branch_world_head_and_restricted_roles(kernel_env):
    k = kernel_env["kernel"]
    f = load_fixture(k)
    world = f["world_ref"]
    author = desk(k, f, "author_agent")
    ref = author.submit(world, None, {"scene_text": "门底的旧契"}, "开场", "first")["revision_ref"]
    other = k.fork(f["principal"], world, "CANDIDATE", "author-fork")
    branch_editor = desk(k, f, "human_editor", branch=other["branch_id"])
    assert branch_editor.read()["draft"] is None
    for restricted in (
        desk(k, f, "human_editor", cutoff=point(2)),
        desk(k, f, "reviewer"),
        branch_editor,
    ):
        with pytest.raises(DomainError) as denied:
            restricted.read(ref)
        assert denied.value.code == "VIEW_DENIED"
    run_command(
        k, f["principal"], world, "DESTROY_ITEM", {"item_id": f["ids"]["sword"], "at": point(40)}
    )
    with pytest.raises(DomainError) as stale:
        author.submit(world, ref, {"scene_text": "另一本契"}, "修订", "next")
    assert stale.value.code == "HEAD_CONFLICT"
    reopened = author.read()
    assert reopened["revision_ref"] == ref and reopened["world_changed"]
    with pytest.raises(DomainError) as unreviewed:
        author.submit(reopened["world_ref"], ref, {"scene_text": "旧契待查"}, "重核", "review")
    assert unreviewed.value.code == "DRAFT_WORLD_REVIEW_REQUIRED"
    author.submit(
        reopened["world_ref"],
        ref,
        {"scene_text": "旧契待查"},
        "重核",
        "review",
        reviewed_draft_world_ref=world,
    )
    assert not author.read()["world_changed"]
    request = {
        "knowledge_cut": {"plane": "WORLD"},
        "subject_time": {"kind": "POINT", "at": point(40)},
        "query": {
            "kind": "TIMELINE",
            "subject_ids": [f["ids"]["sword"]],
            "entry_kinds": ["FACT"],
            "time_axis": "SOURCE",
            "include_inactive": False,
        },
        "page_size": 10,
    }
    with pytest.raises(DomainError) as denied:
        author.world_query(**request)
    assert denied.value.code == "VIEW_DENIED"
    principal = k.issue_grant(
        f["principal"],
        world["work_id"],
        role_id="human_editor",
        planes=["PLAN", "WORLD"],
        capabilities=["READ"],
        max_story_time=FULL_STORY,
    )["principal"]
    observer = WorldDraftService(k, principal, world["work_id"], world["branch_id"])
    view = observer.world_query(**request)
    assert view["world_ref"] == reopened["world_ref"]
    assert view["payload"]["entries"][0]["entry_kind"] == "FACT"
    assert observer.world_query(world_ref=world, **request)["payload"]["entries"] == []
    subjects = observer.world_subjects(search="sword", world_ref=world)
    assert subjects["world_ref"] == world
    assert f["ids"]["sword"] in {row["entity_id"] for row in subjects["subjects"]}
    graph = {
        **request,
        "subject_time": {"kind": "POINT", "at": point(1)},
        "query": {
            "kind": "NEIGHBORHOOD",
            "seed_ids": [f["ids"]["sword"]],
            "predicates": ["possessed_by"],
            "max_hops": 1,
            "max_edges": 10,
        },
    }
    with pytest.raises(DomainError) as graph_denied:
        observer.world_query(**graph)
    assert graph_denied.value.code == "VIEW_DENIED"
    grant = k.issue_grant(
        f["principal"],
        world["work_id"],
        role_id="human_editor",
        planes=["PLAN", "WORLD"],
        capabilities=["READ", "GRAPH_READ"],
        max_story_time=FULL_STORY,
    )
    graph_desk = WorldDraftService(k, grant["principal"], world["work_id"], world["branch_id"])
    runtime = McpRuntime(
        k, graph_desk.principal, AuthorDeskBinding(world["work_id"], world["branch_id"])
    )
    relation_view = invoke_bound_tool(runtime, "nf_world_draft_query", graph)
    relation = relation_view["payload"]["relations"][0]
    assert relation["predicate"] == "possessed_by"
    assert {subject["entity_id"] for subject in relation_view["subjects"]} == {
        f["ids"]["sword"], relation["object_value"]["entity_id"],
    }
    assert all(subject["name"] for subject in relation_view["subjects"])
    later = run_command(k, f["principal"], reopened["world_ref"], "DESTROY_ITEM",
                        {"item_id": f["ids"]["sword2"], "at": point(41)})["world_ref"]
    bounded_query = WorldQueryService(k, max_scan=1)
    before = {"kind": "INTERVAL", "interval": {"start": point(1), "end": point(40), "bounds": "[)"}}
    assert not bounded_query.author_view(observer, {**request, "world_ref": later,
        "subject_time": before})["payload"]["entries"]
    assert len(bounded_query.author_view(observer, {**request, "world_ref": later})["payload"]["entries"]) == 1


@pytest.mark.concurrency
def test_scene_drafts_are_independent_and_share_metadata_between_transports(kernel_env):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world = fixture["world_ref"]
    work, branch = world["work_id"], world["branch_id"]
    author = desk(kernel, fixture, "author_agent")
    runtime = McpRuntime(kernel, author.principal, AuthorDeskBinding(work, branch, "AGY Neon High"))
    editor = kernel.issue_grant(
        fixture["principal"],
        work,
        role_id="human_editor",
        planes=["PLAN"],
        capabilities=["READ", "ARTIFACT_WRITE"],
        max_story_time=FULL_STORY,
    )
    first, third = str(uuid4()), str(uuid4())

    def write(scene, expected, changes, key):
        return {
            "scene_id": scene,
            "world_ref": world,
            "expected_ref": expected,
            "changes": changes,
            "reason": "本轮改稿",
            "idempotency_key": key,
        }

    def mcp(action, args):
        return invoke_bound_tool(runtime, f"nf_scene_draft_{action}", args, transport="mcp")

    def start(scene, position, title):
        return mcp(
            "submit",
            write(
                scene,
                None,
                {
                    "placement": {"volume": 1, "chapter": 2, "position": position, "title": title},
                    "scene_text": title + "旧稿",
                },
                scene,
            ),
        )["revision_ref"]

    third_old = start(third, 3, "取证")
    first_old = start(first, 1, "找路")
    endpoint = f"/api/v1/works/{work}/branches/{branch}/scene-draft/"
    headers = {"Authorization": "Bearer " + editor["token"]}
    with TestClient(create_app(kernel)) as client:
        invoke_bound_tool(runtime, "nf_world_draft_read", {}, transport="mcp")
        response = client.post(f"/api/v1/works/{work}/branches/{branch}/world-draft/activity",
                               json={}, headers=headers)
        assert response.status_code == 200
        entries = response.json()["entries"]
        assert {entry["tool_name"] for entry in entries} == {"nf_scene_draft_submit", "nf_world_draft_read"}
        assert all(entry["agent_label"] == "AGY Neon High" and entry["state"] == "OK" for entry in entries)
        assert {entry["scene_title"] for entry in entries if entry["tool_name"] == "nf_scene_draft_submit"} == {"找路", "取证"}
        editorial_agent = McpRuntime(kernel, editor["principal"], AuthorDeskBinding(work, branch, "AGY 审读"))
        invoke_bound_tool(editorial_agent, "nf_world_draft_history", {}, transport="mcp")
        ordinary_editor = McpRuntime(kernel, editor["principal"], AuthorDeskBinding(work, branch))
        invoke_bound_tool(ordinary_editor, "nf_scene_draft_list", {}, transport="mcp")
        shown = client.post(f"/api/v1/works/{work}/branches/{branch}/world-draft/activity", json={}, headers=headers).json()["entries"]
        assert shown[0]["agent_label"] == "AGY 审读" and shown[0]["tool_name"] == "nf_world_draft_history"
        assert not any(entry["tool_name"] == "nf_scene_draft_list" for entry in shown)

        def http(action, body, status=200):
            response = client.post(endpoint + action, json=body, headers=headers)
            assert response.status_code == status, response.text
            return response.json()

        first_patch = write(first, first_old, {"scene_text": "主创继续找路"}, "first-edit")
        prose = "人工改了取证顺序。\n\n她在契上看见愿字。"
        third_patch = write(third, third_old, {"scene_text": prose}, "third-edit")
        with ThreadPoolExecutor(max_workers=2) as pool:
            agent = pool.submit(mcp, "submit", first_patch)
            human = pool.submit(http, "submit", third_patch)
            assert agent.result()["prior_ref"] == first_old
            third_revision = human.result()
            assert third_revision["prior_ref"] == third_old

        page = http("list", {"limit": 1})
        assert page == mcp("list", {"limit": 1})
        assert page["scenes"] == [
            {
                "scene_id": first,
                "volume": 1,
                "chapter": 2,
                "position": 1,
                "title": "找路",
                "revision_number": 2,
                "has_prose": True,
            }
        ]
        assert mcp("list", {"cursor": page["next_cursor"]})["scenes"][0]["scene_id"] == third
        assert mcp("read", {"scene_id": third})["draft"]["fields"]["scene_text"] == prose
        assert (
            http("read", {"scene_id": third, "revision_ref": third_old})["draft"]["fields"][
                "scene_text"
            ]
            == "取证旧稿"
        )
        assert (
            http("read", {"scene_id": first, "revision_ref": third_old}, 403)["code"]
            == "VIEW_DENIED"
        )
        assert (
            http("submit", {**third_patch, "idempotency_key": "late"}, 409)["code"]
            == "DRAFT_VERSION_CONFLICT"
        )
        assert http("submit", third_patch)["revision_number"] == 2

        source_ref = third_revision["revision_ref"]
        comparison = {"scene_id": third, "left_ref": third_old, "right_ref": source_ref}
        compared = http("compare", comparison)
        assert compared == mcp("compare", comparison)
        assert compared["changed_fields"] == ["scene_text"] and not compared["annotations_changed"]
        assert compared["right"]["draft"]["fields"]["scene_text"] == prose
        assert http("compare", {**comparison, "scene_id": first}, 403)["code"] == "VIEW_DENIED"
        comment = {"action": "add", "paragraph": 1, "message": "她凭什么认得愿字？"}
        annotation_patch = write(third, source_ref, {"annotation": comment}, "annotate")
        annotation = http("submit", annotation_patch)
        assert http("submit", annotation_patch) == annotation
        note = mcp("read", {"scene_id": third})["annotations"][0]
        assert note["anchor"]["revision_ref"] == source_ref
        assert note["anchor_status"] == "CURRENT" and note["status"] == "OPEN"
        assert note["created_role"] == "human_editor"

        moved = mcp(
            "submit",
            write(
                third,
                annotation["revision_ref"],
                {"scene_text": "插入新段。\n" + prose},
                "move-anchor",
            ),
        )
        note = http("read", {"scene_id": third})["annotations"][0]
        assert note["anchor_status"] == "MOVED" and note["current_paragraph"] == 2

        duplicate = mcp(
            "submit",
            write(
                third,
                moved["revision_ref"],
                {"scene_text": prose + "\n她在契上看见愿字。"},
                "duplicate-anchor",
            ),
        )
        note = http("read", {"scene_id": third})["annotations"][0]
        assert note["anchor_status"] == "AMBIGUOUS" and note["current_paragraph"] is None

        mcp(
            "submit",
            write(
                third,
                duplicate["revision_ref"],
                {
                    "scene_text": "她在契上看见自己当年挑笔写下的愿字。",
                    "annotation": {
                        "action": "resolve",
                        "annotation_id": annotation["annotation_id"],
                    },
                },
                "prose-and-resolution",
            ),
        )
        note = http("read", {"scene_id": third})["annotations"][0]
        assert note["anchor_status"] == "MISSING" and note["status"] == "RESOLVED"
        assert note["resolution"]["role"] == "author_agent"
        original = http("read", {"scene_id": third, "revision_ref": source_ref})
        assert original["paragraphs"][1] == "她在契上看见愿字。" and not original["annotations"]
        previous_note = http(
            "read", {"scene_id": third, "revision_ref": annotation["revision_ref"]}
        )["annotations"][0]
        assert previous_note["status"] == "OPEN" and note["anchor"] == previous_note["anchor"]

        context = mcp("read", {"scene_id": third, "include_world_draft": True})
        assert context["world_draft"]["revision_ref"] is None
        candidate = write(
            third, context["revision_ref"], {"scene_text": "修过的新段落。"}, "context-write"
        )
        candidate["expected_world_draft_ref"] = context["world_draft"]["revision_ref"]
        anchor = author.submit(
            world, None, {"cultivation": "官印只用于验契。"}, "明确原契凭据", "world-draft-start"
        )["revision_ref"]
        with pytest.raises(DomainError) as stale_context:
            mcp("submit", candidate)
        assert stale_context.value.code == "WORLD_DRAFT_VERSION_CONFLICT"
        context = mcp("read", {"scene_id": third, "include_world_draft": True})
        assert context["world_draft"]["revision_ref"] == anchor
        accepted = mcp("submit", {**candidate, "expected_world_draft_ref": anchor})
        final = http("read", {"scene_id": third, "revision_ref": accepted["revision_ref"]})
        assert final["draft"]["input_world_draft_ref"] == anchor
        long_note = "审稿引文" * 2200
        note_patch = write(third, final["revision_ref"], {"editor_note": long_note}, "full-editorial-note")
        note_saved = http("submit", note_patch)["revision_ref"]
        assert mcp("read", {"scene_id": third, "revision_ref": note_saved})["draft"]["fields"]["editor_note"] == long_note

        invocation, scope = LogService.begin_tool(runtime, "nf_scene_draft_read", uuid4())
        reply = client.post(
            endpoint.replace("scene-draft/", "world-draft/activity"), json={}, headers=headers
        )
        assert reply.status_code == 200
        entries = reply.json()["entries"]
        assert entries[0]["state"] == "STARTED" and entries[0]["tool_name"] == "nf_scene_draft_read"
        assert any(
            row["state"] == "ERROR" and row["error_code"] == "WORLD_DRAFT_VERSION_CONFLICT"
            for row in entries
        )
        LogService.finish_tool(runtime, invocation, scope, None, 5)
        assert (
            invoke_bound_tool(runtime, "nf_world_draft_activity", {})["entries"][0]["state"] == "OK"
        )
        other = kernel.fork(fixture["principal"], world, "CANDIDATE", "activity-branch")
        assert desk(kernel, fixture, "human_editor", branch=other["branch_id"]).activity() == {
            "entries": []
        }
        history_endpoint = endpoint.replace("scene-draft/", "world-draft/history")
        page = client.post(history_endpoint, json={"limit": 2}, headers=headers).json()
        assert page["entries"][0]["revision_ref"] == note_saved
        full = invoke_bound_tool(runtime, "nf_world_draft_history", {})
        older = invoke_bound_tool(
            runtime, "nf_world_draft_history", {"cursor": page["next_cursor"]}
        )
        assert [row["event_id"] for row in full["entries"]] == [
            row["event_id"] for row in page["entries"] + older["entries"]
        ]
        drafts = {"section": "MANUSCRIPT", "topic": "author.draft_submitted", "limit": 2}
        first_scene_page = client.post(history_endpoint, json=drafts, headers=headers).json()
        assert len(first_scene_page["entries"]) == 2 and first_scene_page["next_cursor"]
        next_scene_page = invoke_bound_tool(runtime, "nf_world_draft_history", {**drafts, "cursor": first_scene_page["next_cursor"]})
        assert first_scene_page["entries"] + next_scene_page["entries"] == [
            row for row in full["entries"] if row["topic"] == "author.draft_submitted" and row.get("scene_id")
        ][:4]
        submitted = [
            row for row in full["entries"] if row.get("revision_ref") == annotation["revision_ref"]
        ]
        assert len(submitted) == 1 and submitted[0]["label"] == "添加段落批注"
        assert submitted[0]["role"] == "human_editor" and submitted[0]["reason"] == "本轮改稿"
        resolved = next(row for row in full["entries"] if row["label"] == "解决段落批注")
        assert resolved["annotation_change"]["annotation_id"] == annotation["annotation_id"]
        invalid = client.post(
            history_endpoint,
            json={
                "cursor": {
                    "created_at": "not-a-date",
                    "event_id": page["entries"][0]["event_id"],
                }
            },
            headers=headers,
        )
        assert invalid.status_code == 422
        assert (
            desk(kernel, fixture, "human_editor", branch=other["branch_id"]).history()["entries"]
            == []
        )
        exact = {"find": "新段落", "replace": "旧段落", "occurrences": 1}
        with pytest.raises(DomainError) as mismatch:
            mcp("submit", write(third, note_saved, {"scene_text_replacement": {**exact, "occurrences": 2}}, "wrong-count"))
        assert mismatch.value.code == "TEXT_REPLACEMENT_MISMATCH"
        assert http("read", {"scene_id": third})["revision_ref"] == note_saved
        edit = write(third, note_saved, {"scene_text_replacement": exact}, "literal-edit")
        fixed = mcp("submit", edit)
        assert mcp("submit", edit) == fixed
        fixed_draft = http("read", {"scene_id": third})["draft"]
        assert fixed_draft["changed_fields"] == ["scene_text"]
        assert fixed_draft["fields"]["scene_text"] == "修过的旧段落。"
        assert http("read", {"scene_id": third, "revision_ref": note_saved})["draft"]["fields"]["scene_text"] == "修过的新段落。"
        activity_path = f"/api/v1/works/{work}/branches/{branch}/world-draft/activity"
        before_revocation = client.post(activity_path, json={}, headers=headers).json()["entries"]
        kernel.revoke_grant(fixture["principal"], author.principal.grant_id)
        with pytest.raises(DomainError) as revoked:
            mcp("read", {"scene_id": third})
        assert revoked.value.code == "VIEW_DENIED"
        assert client.post(activity_path, json={}, headers=headers).json()["entries"] == before_revocation
