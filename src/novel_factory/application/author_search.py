"""Draft search for already authorized work and branch scopes."""

import re

from novel_factory.application.kernel import require


def search_drafts(repo, scopes, keyword, limit, after=None):
    phrase = keyword.strip()
    require(phrase and not any(char in phrase for char in "\r\n"), "INVALID_ARGUMENT",
            "Search for text on one line")
    limit = int(limit)
    matches = repo.search_author_drafts(scopes, phrase, limit + 1, after)
    rows = matches[:limit]
    pattern = re.compile(re.escape(phrase), re.IGNORECASE)
    results = []
    for row in rows:
        payload = row["payload"]
        fields = payload["fields"]
        placement = fields.get("placement") or {}
        candidates = [("title", placement.get("title"), None)]
        candidates.extend((field, value, None) for field, value in fields.items() if isinstance(value, str))
        candidates.extend(("annotation", note["message"], note["annotation_id"])
                          for note in payload.get("annotations", []))
        for field, value, annotation_id in candidates:
            match = pattern.search(value) if value else None
            if match:
                start, end = match.span()
                left, right = max(0, start - 48), min(len(value), end + 72)
                results.append({
                    "work_title": row["work_title"], "world_ref": payload["world_ref"],
                    "scene_id": payload.get("scene_id"), "placement": placement,
                    "revision_ref": {"artifact_revision_id": row["artifact_revision_id"],
                                     "artifact_id": row["artifact_id"], "sha256": row["sha256"]},
                    "field": field, "annotation_id": annotation_id,
                    "start": start, "end": end, "excerpt_start": left, "excerpt": value[left:right],
                })
                break
    return {"results": results, "next_cursor": rows[-1]["artifact_revision_id"] if len(matches) > limit else None}
