"""Editorial genre profiles through the desktop HTTP API and bound MCP."""

import asyncio
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_p5_mcp import config as mcp_config, exercise as mcp_session

from novel_factory.application.world_drafts import FULL_STORY
from novel_factory.domain.genre_profiles import empty_profile
from novel_factory.fixtures import load_fixture
from novel_factory.interfaces.http import create_app

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


def test_compose_upgrade_detach_and_restore_profiles(kernel_env, tmp_path):
    kernel = kernel_env["kernel"]
    fixture = load_fixture(kernel)
    world, owner = fixture["world_ref"], fixture["principal"]
    work, branch = world["work_id"], world["branch_id"]
    editor = kernel.issue_grant(owner, work, role_id="human_editor", branch_ids=[branch], planes=["PLAN"],
        capabilities=["READ", "ARTIFACT_WRITE", "PLAN_READ"], max_story_time=FULL_STORY)
    reader = kernel.issue_grant(owner, work, role_id="human_editor", branch_ids=[branch], planes=["PLAN"],
        capabilities=["READ"], max_story_time=FULL_STORY)
    headers = {"Authorization": "Bearer " + editor["token"]}
    readonly = {"Authorization": "Bearer " + reader["token"]}
    path = f"/api/v1/works/{work}/branches/{branch}/world-draft/"
    classification = {**empty_profile()["classification"], "primary": "规则怪谈", "secondary": ["玄幻"],
                      "media": ["连载小说"], "content_notes": ["战争，含医疗描写"]}
    fantasy = {"template_id": "fantasy", "version": 1}
    old = {"template_id": "rules_horror", "version": 1}
    new = {"template_id": "rules_horror", "version": 2}

    with TestClient(create_app(kernel)) as api:
        def send(action, args, *, auth=headers, status=200):
            response = api.post(path + "genre_" + action, headers=auth, json=args)
            assert response.status_code == status, response.json()
            return response.json()

        read = send("read", {}, auth=readonly)
        assert read["profile"] == empty_profile() and not read["can_submit"]
        change = {"kind": "edit", "classification": classification, "templates": [old, fantasy],
                  "custom_fields": {"language": "自定义用词"}, "values": {"cost": "损耗声誉", "language": "保留旧称"}}
        args = {"world_ref": world, "expected_ref": None, "change": change}
        preview = send("preview", args)
        assert [item["source"] for item in preview["conflicts"]["cost"]] == [old, fantasy]

        def confirm(current, preview):
            return {**current, "preview_sha256": preview["preview_sha256"], "idempotency_key": str(uuid4())}

        assert send("apply", confirm(args, preview), status=409)["code"] == "GENRE_FIELD_CONFLICT"
        args = {**args, "change": {**change, "choices": {"cost": "rules_horror"}}}
        duplicate = {**args, "change": {**args["change"], "custom_fields": {"language": "违背代价"}}}
        duplicated = send("preview", duplicate)
        assert [item["field_id"] for item in duplicated["label_conflicts"][0]] == ["cost", "language"]
        assert send("apply", confirm(duplicate, duplicated), status=409)["code"] == "GENRE_FIELD_CONFLICT"
        first_preview = send("preview", args)
        submission = confirm(args, first_preview)
        assert send("apply", submission, auth=readonly, status=403)["code"] == "VIEW_DENIED"

        async def apply_in_mcp(session):
            preview = await session.call_tool("nf_world_draft_genre_preview", args)
            assert not preview.isError and preview.structuredContent == first_preview
            result = await session.call_tool("nf_world_draft_genre_apply", submission)
            assert not result.isError, result.structuredContent
            return result.structuredContent

        params = mcp_config(tmp_path / "author.json", kernel_env, editor["token"],
                            {"mode": "author_desk", "work_id": work, "branch_id": branch})
        first = asyncio.run(mcp_session(params, apply_in_mcp))
        assert send("apply", submission) == first
        assert first["profile"]["fields"]["cost"]["source"] == old

        change = {"kind": "edit", "classification": classification, "templates": [new, fantasy],
                  "detach": ["cost"], "values": {"language": "改用本地方言", "provenance": "仅限旧仓"}}
        args = {"world_ref": world, "expected_ref": first["revision_ref"], "change": change}
        upgraded = send("apply", confirm(args, send("preview", args)))
        fields = upgraded["profile"]["fields"]
        assert fields["cost"] == {"label": "违背代价", "prompt": "", "source": None, "value": "损耗声誉"}
        assert fields["provenance"]["source"] == new
        assert fields["language"]["value"] == "改用本地方言"
        assert send("preview", args, status=409)["code"] == "GENRE_PROFILE_CONFLICT"

        args = {"world_ref": world, "expected_ref": upgraded["revision_ref"],
                "change": {"kind": "restore", "revision_ref": first["revision_ref"]}}
        restored = send("apply", confirm(args, send("preview", args)))
        assert restored["profile"]["templates"] == [old, fantasy]
        assert restored["profile"]["fields"]["language"]["value"] == "改用本地方言"
        assert restored["profile"]["fields"]["provenance"]["source"] is None
        assert send("read", {"revision_ref": first["revision_ref"]})["profile"] == first["profile"]
        entries = api.post(path + "history", headers=headers, json={"topic": "author.genre_profile_saved"}).json()["entries"]
        assert {entry["event_id"] for entry in entries} == {first["event_id"], upgraded["event_id"], restored["event_id"]}
        proof = api.post(path + "evidence", headers=headers, json={"event_id": restored["event_id"]})
        assert proof.json()["content"]["profile"] == restored["profile"]

        reset = {**args, "expected_ref": restored["revision_ref"], "change": {"kind": "restore", "revision_ref": None}}
        initial = send("apply", confirm(reset, send("preview", reset)))
        assert initial["profile"]["templates"] == [] and initial["profile"]["classification"]["primary"] is None
        assert initial["profile"]["fields"]["language"]["value"] == "改用本地方言"

        other = load_fixture(kernel)["world_ref"]
        assert send("preview", {**args, "world_ref": other}, status=403)["code"] == "VIEW_DENIED"
