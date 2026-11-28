"""Read the immutable edition referenced by an authorized author history event."""

from novel_factory.application.kernel import require
from novel_factory.application.narrative import NarrativeService
from novel_factory.application.release import _payload
from novel_factory.application.story_history import CHECK_EVIDENCE, EDITORIAL_EVIDENCE, MANUSCRIPT_EVIDENCE, TOPICS
from novel_factory.contracts.registry import validate_contract
from novel_factory.domain.canonical import canonical_bytes, fingerprint
from novel_factory.domain.reconciliation import span_for
from novel_factory.domain.releasing import manifest_digest

CHECK_EVIDENCE_KINDS = frozenset(CHECK_EVIDENCE.values())
EDITORIAL_EVIDENCE_KINDS = frozenset(EDITORIAL_EVIDENCE.values())
MANUSCRIPT_EVIDENCE_KINDS = frozenset(MANUSCRIPT_EVIDENCE.values()) | CHECK_EVIDENCE_KINDS | EDITORIAL_EVIDENCE_KINDS

TEXT_LIMIT = 8000
SCENE_LIMIT = 50
CHECK_LIMIT = 20
ASSIGNMENT_PAGE_BYTES = 2 * 1024 * 1024


def _fields(record, *names):
    return {name: record[name] for name in names if name in record}


def _page(offset, limit, total, *, default, maximum):
    start = 0 if offset is None else offset
    size = default if limit is None else limit
    require(
        type(start) is int and 0 <= start < total and type(size) is int and 1 <= size <= maximum,
        "INVALID_ARGUMENT",
        "Invalid evidence page",
    )
    end = min(start + size, total)
    return start, end, end if end < total else None


def _passage(kernel, repo, work_id, text_ref, offset, limit):
    kernel.artifact(repo, text_ref, work_id, kind="TEXT")
    text = kernel.objects.read(text_ref["sha256"]).decode("utf-8")
    start, end, next_offset = _page(offset, limit, len(text), default=4000, maximum=TEXT_LIMIT)
    return {
        "text_ref": text_ref,
        "text": text[start:end],
        "span": span_for(text, start, end),
        "text_length": len(text),
        "next_offset": next_offset,
    }


def _draft_details(service, repo, wr, draft_ref):
    work = wr["work_id"]
    draft = service._draft(repo, draft_ref, work)
    source = draft["input_world_ref"]
    require(
        source == wr or repo.ancestor(source, wr), "VIEW_DENIED", "Manuscript evidence unavailable"
    )
    scene = service._scene(repo, draft["scene_ref"], work)
    contract = scene["scene_contract"]
    require(contract["input_world_ref"] == source, "VIEW_DENIED", "Manuscript evidence unavailable")
    return {
        **_fields(draft, "draft_id", "title", "prior_draft_ref", "scene_ref", "text_ref", "input_world_ref"),
        "draft_ref": draft_ref,
        "scene_id": contract["scene_id"],
        "ordinal": contract["reader_cut_ordinal"],
        "plan_ref": scene["plan_ref"],
    }


def _narrative(kernel, repo, event, kind, ref, offset, limit):
    service = NarrativeService(kernel)
    wr = event["world_ref"]
    if kind == "NARRATIVE_DRAFT":
        draft = _draft_details(service, repo, wr, ref)
        require(draft["input_world_ref"] == wr, "VIEW_DENIED", "Manuscript evidence unavailable")
        acceptance_details = {}
    else:
        acceptance = service._artifact(repo, ref, wr["work_id"], kind)
        require(acceptance["world_ref"] == wr, "VIEW_DENIED", "Manuscript evidence unavailable")
        draft = _draft_details(service, repo, wr, acceptance["draft_ref"])
        require(
            all(acceptance[field] == draft[field] for field in ("scene_ref", "text_ref", "plan_ref")),
            "VIEW_DENIED",
            "Manuscript evidence unavailable",
        )
        acceptance_details = {
            "acceptance_ref": ref,
            **_fields(acceptance, "acceptance_id", "reconciliation_ref", "alignment_ref", "world_effects_applied"),
        }
    return {
        **draft, **acceptance_details,
        **_passage(kernel, repo, wr["work_id"], draft["text_ref"], offset, limit),
    }


def _release_index(record, manifest, index):
    item = manifest["ordered_artifacts"][index]
    return {
        "scene_index": index,
        "scene_id": item["scene_id"],
        "ordinal": item["ordinal"],
        "text_ref": item["artifact_ref"],
        "scene_ref": record["ordered_scene_refs"][index],
        "draft_ref": record["ordered_draft_refs"][index],
        "acceptance_ref": record["ordered_acceptance_refs"][index],
    }


def frozen_release(kernel, repo, work, ref):
    record = _payload(repo, kernel, ref, work, "RELEASE_RECORD", "ReleaseRecord")
    manifest = _payload(repo, kernel, record["manifest_ref"], work, "RELEASE_MANIFEST")
    require(
        manifest["release_id"] == record["release_id"], "PROJECTION_CORRUPT", "Frozen release and record differ",
    )
    require(
        manifest_digest(manifest) == manifest["manifest_sha256"],
        "PROJECTION_CORRUPT",
        "Release manifest digest differs",
    )
    total = len(manifest["ordered_artifacts"])
    require(
        all(len(record[field]) == total for field in ("ordered_scene_refs", "ordered_draft_refs", "ordered_acceptance_refs")),
        "PROJECTION_CORRUPT",
        "Release scene references differ from the manifest",
    )
    return record, manifest


def _release(kernel, repo, event, ref, scene_index, offset, limit):
    wr = event["world_ref"]
    work = wr["work_id"]
    record, manifest = frozen_release(kernel, repo, work, ref)
    manifest_ref = record["manifest_ref"]
    require(manifest["world_ref"] == wr and event.get("manifest_ref", manifest_ref) == manifest_ref,
            "VIEW_DENIED", "Release evidence unavailable")
    total = len(manifest["ordered_artifacts"])
    content = {
        **_fields(record, "release_id", "volume_id", "manifest_ref", "plan_ref", "prior_release_ref", "revision_reason",
                  "editorial_approval_ref", "world_effects_applied", "delivery_status", "recorded_at"),
        **_fields(manifest, "manifest_sha256", "narrative_revision_id", "arrangement_version"),
        "total_scenes": total,
    }
    if scene_index is None:
        start, end, next_offset = _page(offset, limit, total, default=25, maximum=SCENE_LIMIT)
        page = [_release_index(record, manifest, index) for index in range(start, end)]
        drafts = {
            row["artifact_revision_id"]: row
            for row in repo.many("artifacts", {"work_id": work, "kind": "NARRATIVE_DRAFT",
                "artifact_revision_id": [item["draft_ref"]["artifact_revision_id"] for item in page]})
        }
        for item in page:
            ref = item["draft_ref"]
            draft = drafts.get(ref["artifact_revision_id"])
            require(draft and _fields(draft, *ref) == ref, "PROJECTION_CORRUPT", "Release scene title is unavailable")
            item["title"] = draft["payload"]["title"]
        return {
            **content,
            "scenes": page,
            "next_offset": next_offset,
        }

    require(type(scene_index) is int and 0 <= scene_index < total, "INVALID_ARGUMENT", "Invalid release scene index")
    item = _release_index(record, manifest, scene_index)
    acceptance = _payload(repo, kernel, item["acceptance_ref"], work, "NARRATIVE_ACCEPTANCE")
    draft = _draft_details(NarrativeService(kernel), repo, wr, item["draft_ref"])
    require(
        acceptance["world_ref"] == wr
        and all(acceptance[field] == item[field] for field in ("draft_ref", "scene_ref", "text_ref"))
        and all(draft[field] == item[field] for field in ("scene_id", "scene_ref", "text_ref", "ordinal")),
        "VIEW_DENIED",
        "Release evidence unavailable",
    )
    return {
        **content, **item, "title": draft["title"],
        **_passage(kernel, repo, work, item["text_ref"], offset, limit),
    }


def _decisions(kernel, repo, event, kind, ref):
    wr = event["world_ref"]
    record = _payload(repo, kernel, ref, wr["work_id"], kind)
    if kind == "BOOK_REVIEW_ROUND":
        require(
            record["world_ref"] == wr and record["state"] == event["review_state"],
            "VIEW_DENIED",
            "Review evidence unavailable",
        )
        return {
            **_fields(record, "round", "state", "reason", "text_sha256", "ordered_hash", "rubric_sha256",
                      "review_source", "previous_round_ref", "final_volume_id"),
            "scene_count": len(record["text_refs"]),
            "score_refs": [reader["score_ref"] for reader in record["readers"] if reader.get("score_ref")],
            "result": _fields(record["result"], "status", "scores", "average", "difference") if record.get("result") else None,
        }

    binding = record["binding"]
    advice = validate_contract("StoryCompletionAdvice", record["advice"], "production_profile")
    require(
        binding["world_ref"] == wr and advice["decision"] == event["decision"],
        "VIEW_DENIED",
        "Completion evidence unavailable",
    )
    return {
        **advice,
        **_fields(record, "checkpoint_ref", "sources_ref", "candidate_ref"),
        **_fields(binding, "plan_ref", "ordered_draft_refs", "ordered_acceptance_refs", "narrative_revision_id"),
    }


def _check_evidence(kernel, repo, event, kind, ref, offset, limit):
    wr = event["world_ref"]
    record = _payload(repo, kernel, ref, wr["work_id"], kind)
    if kind == "ASSERTION_EXTRACTION":
        draft = _draft_details(NarrativeService(kernel), repo, wr, record["draft_ref"])
        require(
            draft["text_ref"] == record["text_ref"] and draft["scene_ref"] == record["scene_ref"],
            "VIEW_DENIED",
            "Extraction evidence unavailable",
        )
        metadata = _fields(record, "draft_ref", "scene_ref", "text_ref", "coverage", "semantic_completeness")
        items = record["assertions"]
    else:
        require(
            record["adopted_world_ref"] == wr and record["status"] == event["status"],
            "VIEW_DENIED",
            "Reconciliation evidence unavailable",
        )
        metadata = _fields(record, "draft_ref", "scene_ref", "text_ref", "extraction_ref", "input_world_ref",
                           "status", "source_coverage", "semantic_completeness", "boundary_checks_sha256",
                           "world_binding", "world_effects_applied")
        sections = ("hard_blockers", "critical_commitment_checks", "pending_delta_refs",
                    "resolutions", "event_refs", "classified_assertion_ids")
        items = [{"section": field, "record": item} for field in sections for item in record[field]]
    start, end, after = _page(offset, limit, max(1, len(items)), default=10, maximum=CHECK_LIMIT)
    return {**metadata, "total_items": len(items), "items": items[start:end], "next_offset": after}


def _editorial_evidence(kernel, repo, event, kind, ref, offset, limit, view):
    wr = event["world_ref"]
    record = _payload(repo, kernel, ref, wr["work_id"], kind)
    if kind == "EXTERNAL_BOOK_COMPLETION_ASSIGNMENT":
        edition = record["edition"]
        require(edition["world_ref"] == wr and fingerprint(edition) == record["edition_sha256"],
                "VIEW_DENIED", "Completion assignment is outside the history scope")
        if view == "assignment_manifest":
            passages, commitments = edition["passages"], edition["commitments"]
            split = len(passages)
            total = split + len(commitments)
            start, end, _ = _page(offset, limit, total, default=200, maximum=500)
            size = 0
            for index in range(start, end):
                item = passages[index] if index < split else commitments[index - split]
                size += len(canonical_bytes(item)) + 1
                if size > ASSIGNMENT_PAGE_BYTES and index > start:
                    end = index
                    break
            manifest = {"assignment_ref": ref, **record,
                        "edition": {**edition, "passages": passages[start:min(end, split)],
                                    "commitments": commitments[max(0, start - split):max(0, end - split)]}}
            return {"manifest": manifest, "next_offset": end if end < total else None}
        require(offset is None and limit is None, "INVALID_ARGUMENT", "Select the assignment manifest to page")
        return {**_fields(record, "assignment_id", "edition_sha256", "recorded_at"),
                **_fields(edition, "continuity_ref", "retired_volumes", "reviewed_order_refs"),
                "volumes": edition["volumes"], "scene_count": len(edition["passages"])}
    if kind == "EXTERNAL_BOOK_COMPLETION_DECISION":
        require(record["world_ref"] == wr and record["advice"]["decision"] == event["decision"],
                "VIEW_DENIED", "Completion evidence is outside the history scope")
        review = _payload(repo, kernel, record["review_ref"], wr["work_id"], "EXTERNAL_BOOK_COMPLETION_REVIEW")
        if view == "original_review":
            stdout_ref = review["stdout_ref"]
            raw = kernel.artifact(repo, stdout_ref, wr["work_id"])
            require(raw["kind"] in {"EXTERNAL_BOOK_COMPLETION_STDOUT", "EVIDENCE"},
                    "VIEW_DENIED", "Original completion review is unavailable")
            text = kernel.objects.read(stdout_ref["sha256"]).decode("utf-8-sig")
            start, end, after = _page(offset, limit, len(text), default=4000, maximum=TEXT_LIMIT)
            return {"text": text[start:end], "text_length": len(text), "next_offset": after,
                    "title": "原始评审回复", "span": span_for(text, start, end), "stdout_ref": stdout_ref}
        start, end, after = _page(offset, limit, len(review["readings"]), default=10, maximum=CHECK_LIMIT)
        return {**record, **_fields(review, "stdout_ref", "stdout_sha256"),
                "items": review["readings"][start:end], "next_offset": after}
    detail = record.get("submission") or record.get("request") or record
    binding = detail.get("binding") or detail.get("after_binding")
    require(binding["world_ref"] == wr, "VIEW_DENIED", "Editorial evidence unavailable")
    content = _fields(detail, "summary", "dimension", "scale", "outcome", "phase", "unresolved_choices")
    if kind == "REVIEW_REPORT":
        content.update(_fields(detail, "counterinterpretations", "scope_draft_refs"))
        issues = detail["issues"]
        start, end, after = _page(offset, limit, max(1, len(issues)), default=10, maximum=CHECK_LIMIT)
        return {**content, "total_items": len(issues), "items": issues[start:end], "next_offset": after}
    if kind == "EDITORIAL_DECISION":
        entries = [{"section": name, "record": item}
                   for name in ("issue_decisions", "scene_functions", "considered_options") for item in detail[name]]
        start, end, after = _page(offset, limit, max(1, len(entries)), default=10, maximum=CHECK_LIMIT)
        return {**content, **_fields(record, "recorded_at", "round"),
                **_fields(detail, "expected_prior_decision_ref", "review_refs"),
                "total_items": len(entries), "items": entries[start:end], "next_offset": after}
    require(offset is None and limit is None, "INVALID_ARGUMENT", "This evidence has no issue pages")
    if kind == "EDITORIAL_APPROVAL":
        content.update(_fields(record["approval"], "approval_id", "disposition", "subject_sha256", "recorded_at"))
    return {**content, **_fields(record, "recorded_at", "round", "review_refs", "edit_decision_refs"),
            "scene_count": len(binding["ordered_draft_refs"])}


def read_manuscript_evidence(kernel, repo, event, kind, *, scene_index=None, offset=None, limit=None, view=None):
    """Project only the formal evidence selected by a visible, committed event."""
    topic, payload = event["topic"], event["payload"]
    ref = payload.get(TOPICS[topic][1])
    require(ref is not None, "VIEW_DENIED", "History evidence unavailable")
    require(view is None or (kind, view) in {("EXTERNAL_BOOK_COMPLETION_DECISION", "original_review"),
                                            ("EXTERNAL_BOOK_COMPLETION_ASSIGNMENT", "assignment_manifest")},
            "INVALID_ARGUMENT", "The evidence does not support this view")
    if kind == "RELEASE_RECORD":
        content = _release(kernel, repo, payload, ref, scene_index, offset, limit)
    elif kind in {"NARRATIVE_DRAFT", "NARRATIVE_ACCEPTANCE"}:
        require(scene_index is None, "INVALID_ARGUMENT", "Scene index is only available for a release")
        content = _narrative(kernel, repo, payload, kind, ref, offset, limit)
    elif kind in CHECK_EVIDENCE_KINDS:
        require(scene_index is None, "INVALID_ARGUMENT", "Scene index is only available for a release")
        content = _check_evidence(kernel, repo, payload, kind, ref, offset, limit)
    elif kind in EDITORIAL_EVIDENCE_KINDS:
        require(scene_index is None, "INVALID_ARGUMENT", "Scene index is only available for a release")
        content = _editorial_evidence(kernel, repo, payload, kind, ref, offset, limit, view)
    else:
        require(
            scene_index is None and offset is None and limit is None,
            "INVALID_ARGUMENT",
            "This evidence does not have manuscript pages",
        )
        content = _decisions(kernel, repo, payload, kind, ref)
    return {"kind": kind, "artifact_ref": ref, "content": {"world_ref": payload["world_ref"], **content}}
