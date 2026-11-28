"""Paragraph evidence and status for one immutable scene draft."""

from collections import defaultdict
from uuid import UUID, uuid4

from novel_factory.application.kernel import require
from novel_factory.domain.canonical import fingerprint

MAX_ANNOTATIONS = 100


def paragraphs_of(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def display_annotations(notes, paragraphs):
    if not notes:
        return []
    positions = defaultdict(list)
    for index, paragraph in enumerate(paragraphs):
        positions[fingerprint(paragraph)].append(index)
    text_hash = fingerprint(paragraphs)
    result = []
    for note in notes:
        anchor = note["anchor"]
        original = anchor["paragraph"]
        matches = positions[anchor["paragraph_hash"]]
        location = None
        if anchor["text_hash"] == text_hash:
            status, location = "CURRENT", original
        elif not matches:
            status = "MISSING"
        elif len(matches) > 1 or not anchor["unique"]:
            status = "AMBIGUOUS"
        else:
            location = matches[0]
            status = "CURRENT" if original == location else "MOVED"
        result.append({**note, "anchor_status": status, "current_paragraph": location})
    return result


def apply_annotation(notes, operation, text, current_ref, identity, reason):
    if operation["action"] == "add":
        paragraphs = paragraphs_of(text)
        index = operation["paragraph"]
        require(index < len(paragraphs), "INVALID_ANNOTATION_ANCHOR", "Paragraph unavailable")
        require(len(notes) < MAX_ANNOTATIONS, "ANNOTATION_LIMIT", "Scene annotation limit reached")
        paragraph = paragraphs[index]
        annotation_id = str(uuid4())
        return [
            *notes,
            {
                "annotation_id": annotation_id,
                "message": operation["message"],
                "status": "OPEN",
                "created_by": identity["principal_id"],
                "created_role": identity["role"],
                "anchor": {
                    "revision_ref": current_ref,
                    "paragraph": index,
                    "excerpt": paragraph[:180],
                    "paragraph_hash": fingerprint(paragraph),
                    "text_hash": fingerprint(paragraphs),
                    "unique": paragraphs.count(paragraph) == 1,
                },
            },
        ], annotation_id

    annotation_id = str(UUID(operation["annotation_id"]))
    for index, note in enumerate(notes):
        if note["annotation_id"] != annotation_id:
            continue
        require(note["status"] == "OPEN", "ANNOTATION_RESOLVED", "Annotation already resolved")
        require(reason.strip(), "INVALID_ARGUMENT", "A resolution reason is required")
        resolved = {**note, "status": "RESOLVED", "resolution": {**identity, "reason": reason}}
        return [*notes[:index], resolved, *notes[index + 1 :]], annotation_id
    require(False, "ANNOTATION_NOT_FOUND", "Annotation unavailable")
