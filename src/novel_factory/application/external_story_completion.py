"""Record an external editorial decision over a work's current frozen edition."""

from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select

from ..contracts.registry import validate_contract
from ..domain.canonical import fingerprint, strict_json_loads
from ..domain.errors import DomainError
from ..domain.reconciliation import span_for
from ..domain.temporal import point_key
from ..infrastructure.database import tables
from .continuity import prior_continuity_editions
from .kernel import require
from .planning import PlanningService
from .production_pipeline import _artifact
from .release import ReleaseService, _payload
from .story_completion import _historical_volume_read, _selected_release, plan_commitments
from .volume_successor import _selected

ASSIGNMENT = "EXTERNAL_BOOK_COMPLETION_ASSIGNMENT"
DECISION = "EXTERNAL_BOOK_COMPLETION_DECISION"
REVIEW = "EXTERNAL_BOOK_COMPLETION_REVIEW"
STDOUT = "EXTERNAL_BOOK_COMPLETION_STDOUT"
ASSIGN_TOPIC = "story.external_completion.assigned"
DECIDE_TOPIC = "story.external_completion.decided"
MAX_REPORT_BYTES = 16 * 1024 * 1024
MAX_REPORT_BASE64_CHARS = ((MAX_REPORT_BYTES + 2) // 3) * 4


def _key(world):
    return "EXTERNAL_BOOK_COMPLETION:" + world["branch_id"]


def _lock_edition(kernel, repo, principal, world):
    work, branch = world["work_id"], world["branch_id"]
    owner = repo.one("works", {"work_id": work}, lock="update")
    grant, _revision = ReleaseService(kernel)._authorize(repo, principal, world, "APPROVE")
    require(grant["role_id"] == "control_operator" and owner["canon_branch_id"] == branch,
            "VIEW_DENIED", "Completion requires canonical editorial control")
    repo.one("branches", {"branch_id": branch}, lock="update")


def _require_head(kernel, repo, world):
    require(kernel.head(repo, world["work_id"], world["branch_id"]) == world,
            "HEAD_CONFLICT", "Refresh the authoritative edition before review")


def _retired_frozen(kernel, repo, work, ref, snapshot, frozen):
    active = {volume["volume_id"] for volume in snapshot["volumes"]}
    missing = {volume: release for volume, release in frozen.items() if volume not in active}
    if not missing:
        return {}
    newer_ref, newer = ref, snapshot
    retired = {}
    for prior_ref, prior in prior_continuity_editions(kernel, repo, work, snapshot["request"]):
        if newer["request"]["operation"] == "REVISE":
            retained = {volume["release_ref"]["artifact_revision_id"] for volume in newer["volumes"]}
            for volume in prior["volumes"]:
                volume_id, release = volume["volume_id"], volume["release_ref"]
                if missing.get(volume_id) == release and release["artifact_revision_id"] not in retained:
                    retired[volume_id] = {**volume, "retired_by": newer_ref,
                                          "retired_by_world_ref": newer["request"]["world_ref"]}
                    del missing[volume_id]
        if not missing:
            break
        newer_ref, newer = prior_ref, prior
    return retired


def _historical_source(kernel, repo, principal, world):
    _, revision = ReleaseService(kernel)._authorize(repo, principal, world)
    return {"world_ref": world, "through": max(revision["frontiers"].values(), key=point_key, default=None)}


def _authorize_saved_edition(kernel, repo, principal, work, assignment_ref):
    assignment = _payload(repo, kernel, assignment_ref, work, ASSIGNMENT)
    for source in assignment["edition"].get("historical_sources", ()):
        _historical_source(kernel, repo, principal, source["world_ref"])


def _edition(kernel, repo, principal, world, release_refs, continuity_ref=None):
    work = world["work_id"]
    history = {}
    snapshot = None
    if continuity_ref is not None:
        snapshot = _payload(repo, kernel, continuity_ref, work, "CONTINUITY_SNAPSHOT")
        body = snapshot["request"]
        require(_selected(repo, work, "CONTINUITY:" + body["series_id"]) == continuity_ref
                and body["world_ref"] == world and body["ordered_release_refs"] == release_refs,
                "CONTINUITY_CONFLICT", "Use the currently reviewed series edition and its exact reading order")
        history = {ordinal: snapshot["volumes"][ordinal - 1]
                   for ordinal in snapshot["historical_release_ordinals"]}
    selections = tables["selections"]
    prefix = f"PLAN:{world['branch_id']}:"
    selected = repo.conn.execute(select(selections.c.selection_kind, selections.c.artifact_ref).where(
        selections.c.work_id == work,
        selections.c.selection_kind.like("RELEASE:%") | selections.c.selection_kind.like("CONTINUITY:%")
        | selections.c.selection_kind.like(prefix + "%") | (
            selections.c.selection_kind.like("PLAN:%") & ~selections.c.selection_kind.like("PLAN:%:%")
        ),
    )).all()
    frozen = {key.removeprefix("RELEASE:"): ref for key, ref in selected if key.startswith("RELEASE:")}
    other_series = [ref for key, ref in selected if key.startswith("CONTINUITY:") and ref != continuity_ref]
    retired = _retired_frozen(kernel, repo, work, continuity_ref, snapshot, frozen) if snapshot else {}
    requested = {ref["artifact_revision_id"] for ref in release_refs}
    require(all(ref["artifact_revision_id"] in requested or volume in retired for volume, ref in frozen.items()),
            "RELEASE_INCOMPLETE", "The review must include every selected frozen volume outside the reviewed retirement history")
    included = {volume: ref for volume, ref in frozen.items() if ref["artifact_revision_id"] in requested}
    reviewed_orders = []
    for ref in other_series:
        other = _payload(repo, kernel, ref, work, "CONTINUITY_SNAPSHOT")
        if snapshot:
            other_active = {volume["volume_id"] for volume in other["volumes"]}
            require(not retired.keys() & other_active and not _retired_frozen(kernel, repo, work, ref, other, included),
                    "CONTINUITY_CONFLICT", "Current reviewed series disagree about a volume retirement")
        else:
            require(not _retired_frozen(kernel, repo, work, ref, other, frozen),
                    "CONTINUITY_CONFLICT", "Choose a reviewed series edition after a volume retirement")
            order = other["request"]["ordered_release_refs"]
            applicable = [item for item in order if item["artifact_revision_id"] in requested]
            if applicable:
                require(applicable == [item for item in release_refs if item in applicable],
                        "CONTINUITY_CONFLICT", "Preserve the selected series reading order")
                reviewed_orders.append((ref, other["request"]["world_ref"]))
    plans = PlanningService(kernel)
    active = {volume: ref for volume in {key.rsplit(":", 1)[1] for key, _ in selected if key.startswith("PLAN:")}
              if (ref := plans.selected_plan(repo, world, volume)) is not None}
    volumes, passages, commitments = [], [], []
    historical_sources = []
    for ordinal, release in enumerate(release_refs, 1):
        historical = history.get(ordinal)
        source_world = historical["world_ref"] if historical else world
        record, manifest = _selected_release(kernel, repo, source_world, release)
        volume = record["volume_id"]
        if historical:
            require(volume not in active and historical["release_ref"] == release
                    and historical["volume_id"] == volume and manifest["world_ref"] == source_world
                    and historical["manifest_sha256"] == manifest["manifest_sha256"],
                    "RELEASE_SELECTION_CONFLICT", "Historical volume differs from the reviewed series edition")
            historical_sources.append(_historical_source(kernel, repo, principal, source_world))
        else:
            require(active.pop(volume, None) == record["plan_ref"], "RELEASE_SELECTION_CONFLICT",
                    "Every reviewed volume must use its current approved plan")
        _historical_volume_read(kernel, repo, work, release, record, manifest)
        commitments.extend(plan_commitments(kernel, repo, work, record["plan_ref"]))
        volume_evidence = {"volume_id": volume, "release_ref": release, "plan_ref": record["plan_ref"],
                           "manifest_ref": record["manifest_ref"], "manifest_sha256": manifest["manifest_sha256"]}
        if historical:
            volume_evidence["historical_world_ref"] = source_world
        volumes.append(volume_evidence)
        for item, draft in zip(manifest["ordered_artifacts"], record["ordered_draft_refs"], strict=True):
            passages.append({"scene_id": item["scene_id"], "text_ref": item["artifact_ref"],
                             "draft_ref": draft, "release_ref": release})
    retired_volumes = []
    for volume_id, volume in sorted(retired.items(), key=lambda item: (item[1]["ordinal"], item[0])):
        source = volume["world_ref"]
        record, manifest = _selected_release(kernel, repo, source, volume["release_ref"])
        require(record["volume_id"] == volume_id and manifest["world_ref"] == source
                and manifest["manifest_sha256"] == volume["manifest_sha256"],
                "RELEASE_SELECTION_CONFLICT", "Retired volume differs from the reviewed series edition")
        if active.get(volume_id) == record["plan_ref"]:
            del active[volume_id]
        for source_world in (source, volume["retired_by_world_ref"]):
            proof = _historical_source(kernel, repo, principal, source_world)
            if source_world["branch_id"] != world["branch_id"] and proof not in historical_sources:
                historical_sources.append(proof)
        retired_volumes.append({**volume, "plan_ref": record["plan_ref"]})
    require(not active and len(volumes) == len({item["volume_id"] for item in volumes}) and passages,
            "RELEASE_INCOMPLETE", "The review must contain every planned volume exactly once")
    require(len(passages) == len({item["scene_id"] for item in passages}),
            "RELEASE_INCOMPLETE", "The reviewed edition contains a repeated scene")
    edition = {"world_ref": world, "volumes": volumes, "passages": passages, "commitments": commitments}
    if continuity_ref is not None:
        edition["continuity_ref"] = continuity_ref
        edition["historical_sources"] = historical_sources
    if reviewed_orders:
        reviewed_orders.sort(key=lambda item: item[0]["artifact_revision_id"])
        edition["reviewed_order_refs"] = [ref for ref, _ in reviewed_orders]
        for _, basis in reviewed_orders:
            proof = _historical_source(kernel, repo, principal, basis)
            if basis["branch_id"] != world["branch_id"] and proof not in historical_sources:
                historical_sources.append(proof)
        if historical_sources:
            edition["historical_sources"] = historical_sources
    if retired_volumes:
        edition["retired_volumes"] = retired_volumes
    return edition


def prepare(kernel, principal, world, release_refs, idempotency_key, *, continuity_ref=None):
    """Fix the branch, all selected volumes in reading order, and original text references."""
    validate_contract("WorldRef", world)
    ReleaseService._key(idempotency_key)
    require(isinstance(release_refs, list) and 1 <= len(release_refs) <= 100, "INVALID_ARGUMENT", "Invalid volume selection")
    for ref in release_refs:
        validate_contract("ArtifactRef", ref)
    request = {"world_ref": world, "release_refs": release_refs}
    if continuity_ref is not None:
        validate_contract("ArtifactRef", continuity_ref)
        request["continuity_ref"] = continuity_ref
    with kernel.objects.lock(), kernel.db.uow() as repo:
        _lock_edition(kernel, repo, principal, world)
        work = world["work_id"]
        old = kernel._prior(repo, principal, work, "EXTERNAL_COMPLETION_PREPARE", idempotency_key, request)
        if old:
            _authorize_saved_edition(kernel, repo, principal, work, old["assignment_ref"])
            return old
        _require_head(kernel, repo, world)
        edition = _edition(kernel, repo, principal, world, release_refs, continuity_ref)
        assignment = {"assignment_id": str(uuid4()), "edition": edition, "edition_sha256": fingerprint(edition),
                      "prior_decision_ref": _selected(repo, work, _key(world)), "recorded_at": repo.now().isoformat()}
        ref = _artifact(kernel, repo, work, principal, ASSIGNMENT, assignment)
        scope = {"historical_sources": edition["historical_sources"]} if edition.get("historical_sources") else {}
        event_id = repo.outbox(ASSIGN_TOPIC, "artifact", ref["artifact_revision_id"],
                               {"world_ref": world, "assignment_ref": ref, **scope},
                               "external-completion-assignment:" + ref["artifact_revision_id"])
        result = {"assignment_ref": ref, "event_id": event_id, **assignment}
        kernel._receipt(repo, principal, world, "EXTERNAL_COMPLETION_PREPARE", idempotency_key, request, result)
        return result


def _review_from_stdout(stdout):
    try:
        response = stdout.decode("utf-8-sig").strip()
        if response.startswith("```") and response.endswith("```"):
            response = response[3:-3].removeprefix("json").strip()
        value = strict_json_loads(response)
    except (ValueError, RecursionError):
        raise DomainError("INVALID_ARGUMENT", "External review needs a JSON response") from None
    require(isinstance(value, dict) and set(value) == {"assignment_id", "edition_sha256", "advice", "readings"}
            and isinstance(value["readings"], list), "INVALID_ARGUMENT", "Incomplete external review response")
    validate_contract("StoryCompletionAdvice", value["advice"], "production_profile")
    return value


def _quote_span(text, quote):
    start = text.find(quote)
    require(start >= 0 and text.find(quote, start + 1) == -1,
            "INVALID_EVIDENCE", "Reading witness must locate exact original text once")
    return span_for(text, start, start + len(quote))


def _unfulfilled(kernel, edition, findings):
    for finding in findings:
        draft = finding["draft_ref"]
        passage = next((item for item in edition["passages"] if item["draft_ref"] == draft), None)
        source = {key: finding[key] for key in ("source_ref", "source_path", "commitment")}
        require(source in edition["commitments"] and passage, "INVALID_EVIDENCE",
                "An open commitment must cite this edition's approved plan and manuscript")
        text = kernel.objects.read(passage["text_ref"]["sha256"]).decode("utf-8")
        _quote_span(text, finding["quote"])


def decide(kernel, principal, world, assignment_ref, stdout, reviewer, idempotency_key):
    """Import exact review evidence, recheck the edition, and record its completion decision."""
    validate_contract("WorldRef", world)
    validate_contract("ArtifactRef", assignment_ref)
    ReleaseService._key(idempotency_key)
    require(isinstance(reviewer, str) and reviewer.isprintable() and 1 <= len(reviewer.strip()) <= 80,
            "INVALID_ARGUMENT", "Provide the external reviewer label")
    require(isinstance(stdout, bytes) and 0 < len(stdout) <= MAX_REPORT_BYTES, "INVALID_ARGUMENT", "Invalid external review size")
    review_hash = sha256(stdout).hexdigest()
    request = {"world_ref": world, "assignment_ref": assignment_ref, "report_sha256": review_hash,
               "reviewer": reviewer.strip()}
    with kernel.objects.lock(), kernel.db.uow() as repo:
        _lock_edition(kernel, repo, principal, world)
        work = world["work_id"]
        old = kernel._prior(repo, principal, work, "EXTERNAL_COMPLETION_DECIDE", idempotency_key, request)
        if old:
            _authorize_saved_edition(kernel, repo, principal, work, assignment_ref)
            return old
        _require_head(kernel, repo, world)
        report = _review_from_stdout(stdout)
        assignment = _payload(repo, kernel, assignment_ref, work, ASSIGNMENT)
        edition = assignment["edition"]
        releases = [item["release_ref"] for item in edition["volumes"]]
        require(edition == _edition(kernel, repo, principal, world, releases, edition.get("continuity_ref"))
                and fingerprint(edition) == assignment["edition_sha256"]
                and report["assignment_id"] == assignment["assignment_id"] and report["edition_sha256"] == assignment["edition_sha256"],
                "RELEASE_SELECTION_CONFLICT", "The external review references another edition")
        require(_selected(repo, work, _key(world)) == assignment["prior_decision_ref"],
                "RELEASE_SELECTION_CONFLICT", "A newer completion decision already exists")
        passages = edition["passages"]
        require(len(report["readings"]) == len(passages), "READING_COVERAGE_INCOMPLETE", "Every scene needs a reading witness")
        readings = []
        for reading, passage in zip(report["readings"], passages, strict=True):
            require(isinstance(reading, dict) and set(reading) == {"scene_id", "text_sha256", "quote"}
                    and reading["scene_id"] == passage["scene_id"] and reading["text_sha256"] == passage["text_ref"]["sha256"]
                    and isinstance(reading["quote"], str) and 1 <= len(reading["quote"].strip()) <= 2000,
                    "INVALID_EVIDENCE", "Reading witness differs from the assigned passage")
            text = kernel.objects.read(passage["text_ref"]["sha256"]).decode("utf-8")
            quote = reading["quote"]
            readings.append({**passage, "quote": quote, "span": _quote_span(text, quote)})
        advice = report["advice"]
        _unfulfilled(kernel, edition, advice["unfulfilled_commitments"])
        stdout_ref = kernel._blob(stdout)
        kernel._register_artifact(repo, stdout_ref, work, stdout, STDOUT, principal.principal_id)
        review = {"assignment_ref": assignment_ref, "reviewer": reviewer.strip(), "stdout_ref": stdout_ref,
                  "stdout_sha256": review_hash, "readings": readings}
        evidence_ref = _artifact(kernel, repo, work, principal, REVIEW, review)
        data = {"world_ref": world, "edition_sha256": assignment["edition_sha256"], "release_refs": releases,
                "scene_count": len(passages), "assignment_ref": assignment_ref, "review_ref": evidence_ref,
                "reviewer": reviewer.strip(), "advice": advice, "recorded_at": repo.now().isoformat()}
        if "continuity_ref" in edition:
            data["continuity_ref"] = edition["continuity_ref"]
        if "reviewed_order_refs" in edition:
            data["reviewed_order_refs"] = edition["reviewed_order_refs"]
        if "retired_volumes" in edition:
            data["retired_volumes"] = edition["retired_volumes"]
        ref = _artifact(kernel, repo, work, principal, DECISION, data)
        PlanningService(kernel)._select(repo, world, _key(world), ref)
        result = {"decision_ref": ref, "review_ref": evidence_ref, "edition_sha256": data["edition_sha256"]}
        kernel._receipt(repo, principal, world, "EXTERNAL_COMPLETION_DECIDE", idempotency_key, request, result)
        scope = {"historical_sources": edition["historical_sources"]} if edition.get("historical_sources") else {}
        repo.outbox(DECIDE_TOPIC, "artifact", ref["artifact_revision_id"],
                    {"world_ref": world, "decision_ref": ref, "decision": advice["decision"], **scope},
                    "external-completion-decision:" + ref["artifact_revision_id"])
        return result
