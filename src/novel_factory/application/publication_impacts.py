"""Locate cited setting uses in the immutable editions actually reported as published."""

from datetime import datetime
from hashlib import sha256

from .author_manuscripts import _release_index, frozen_release
from .author_publication import AuthorPublication
from .kernel import require
from .release import _payload
from ..domain.canonical import fingerprint
from ..domain.reconciliation import verify_span


def _reported_passage(publications, repo, row, original, body_sha256):
    kernel, work = publications.kernel, publications.desk.work_id
    event = row["payload"]
    ref = event["publication_ref"]
    reported = publications._payload(repo, ref)
    require(reported["status"] == "REPORTED" and reported["world_ref"] == event["world_ref"]
            and fingerprint(reported) == ref["sha256"], "PROJECTION_CORRUPT", "Invalid published edition receipt")
    release_ref = reported["release_ref"]
    record, manifest = frozen_release(kernel, repo, work, release_ref)
    require(manifest["world_ref"] == reported["world_ref"] and manifest["manifest_sha256"] == reported["manifest_sha256"],
            "PROJECTION_CORRUPT", "The published receipt differs from its frozen edition")
    indices = reported["scene_indices"]
    selected = next((position for position, index in enumerate(indices)
                     if manifest["ordered_artifacts"][index]["scene_id"] == original["scene_id"]), None)
    if selected is None:
        return None
    item = _release_index(record, manifest, indices[selected])
    draft = _payload(repo, kernel, item["draft_ref"], work, "NARRATIVE_DRAFT")
    accepted = _payload(repo, kernel, item["acceptance_ref"], work, "NARRATIVE_ACCEPTANCE")
    require(accepted["world_ref"] == manifest["world_ref"]
            and all(accepted[field] == item[field] for field in ("draft_ref", "scene_ref", "text_ref"))
            and draft["scene_ref"] == item["scene_ref"] and draft["text_ref"] == item["text_ref"],
            "PROJECTION_CORRUPT", "The published draft differs from its frozen scene")
    identical = item["text_ref"]["sha256"] == body_sha256
    linked = draft.get("author_draft_ref") == original["draft_ref"]
    require(not linked or identical, "PROJECTION_CORRUPT", "The published draft differs from its exact author draft")
    if not identical:
        return None
    digest = sha256()
    offset = 0
    selected_text = None
    for position, index in enumerate(indices):
        if position:
            digest.update(b"\n\n")
        data = kernel.objects.read(manifest["ordered_artifacts"][index]["artifact_ref"]["sha256"])
        digest.update(data)
        if position < selected:
            offset += len(data.decode("utf-8")) + 2
        elif position == selected:
            selected_text = data.decode("utf-8")
    receipt = reported["receipt"]
    require(digest.hexdigest() == receipt["export_sha256"], "PROJECTION_CORRUPT", "Published export digest differs")
    excerpt = original["excerpt"]
    span = original["span"]
    verify_span(selected_text, span)
    return {"publication_ref": ref, "release_ref": release_ref, "scene_index": item["scene_index"],
            "channel": reported["channel"], "unit": reported["unit"], "external_id": receipt["external_id"],
            "published_at": receipt["published_at"], "export_sha256": receipt["export_sha256"],
            "scene_span": span, "export_span": {**span, "start": offset + span["start"], "end": offset + span["end"]},
            "excerpt": excerpt, "basis": "AUTHOR_DRAFT_SOURCE" if linked else "IDENTICAL_FROZEN_TEXT"}


def published_passages(repo, desk, original, cursor, limit):
    publications = AuthorPublication(desk)
    publications._authorize(repo)
    saved = _payload(repo, desk.kernel, original["draft_ref"], desk.work_id, "AUTHOR_SCENE_DRAFT")
    require(saved["world_ref"]["branch_id"] == desk.branch_id and saved["scene_id"] == original["scene_id"],
            "VIEW_DENIED", "Publication evidence is outside the editorial branch")
    body = saved["fields"]["scene_text"]
    verify_span(body, original["span"])
    require(body[original["span"]["start"]:original["span"]["end"]] == original["excerpt"],
            "PROJECTION_CORRUPT", "Setting citation differs from its source")
    body_sha256 = sha256(body.encode("utf-8")).hexdigest()
    position = ({"created_at": datetime.fromisoformat(cursor["created_at"].upper()), "outbox_id": cursor["event_id"]}
                if cursor else None)
    rows = repo.author_history_page(desk.work_id, desk.branch_id, ["author.publication_reported"], position, limit + 1)
    items = [_reported_passage(publications, repo, row, original, body_sha256) for row in rows[:limit]]
    next_cursor = {"created_at": rows[limit - 1]["created_at"].isoformat(), "event_id": rows[limit - 1]["outbox_id"]} if len(rows) > limit else None
    return {"matches": [item for item in items if item is not None], "reports_examined": len(items), "next_cursor": next_cursor}
