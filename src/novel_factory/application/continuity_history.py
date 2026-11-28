"""Resolve the fixed evidence behind continuity history without issuing a reading receipt."""

import re
from datetime import datetime

from novel_factory.application.author_manuscripts import TEXT_LIMIT, _page
from novel_factory.application.kernel import require
from novel_factory.application.release import _payload
from novel_factory.application.story_history import CONTINUITY_EVIDENCE, TOPICS
from novel_factory.domain.canonical import fingerprint, strict_json_loads
from novel_factory.domain.errors import DomainError
from novel_factory.domain.reconciliation import span_for

LEGACY_ORIGINAL_PREFIX = "\nAGY Neon High 审读原件 "
_LEGACY_ORIGINAL = re.compile(re.escape(LEGACY_ORIGINAL_PREFIX) +
                              r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\Z")


class ContinuityHistory:
    def __init__(self, kernel, repo, work_id, *, verify=False):
        self.kernel, self.repo, self.work_id = kernel, repo, work_id
        self.verify = verify
        self.artifacts = {}

    def load(self, ref, kind):
        key = (ref["artifact_revision_id"], ref["artifact_id"], ref["sha256"], kind)
        if key not in self.artifacts:
            self.artifacts[key] = (
                _payload(self.repo, self.kernel, ref, self.work_id, kind) if self.verify
                else self.kernel.artifact(self.repo, ref, self.work_id, kind=kind)["payload"]
            )
        return self.artifacts[key]

    def subject(self, event):
        topic, payload = event["topic"], event["payload"]
        kind = CONTINUITY_EVIDENCE[topic]
        ref = payload[TOPICS[topic][1]]
        record = self.load(ref, kind)
        review_ref = (ref if kind == "CONTINUITY_REVIEW" else record.get("review_ref"))
        review = self.load(review_ref, "CONTINUITY_REVIEW") if review_ref else None
        candidate_ref = (ref if kind == "CONTINUITY_CANDIDATE"
                         else review["request"]["candidate_ref"])
        candidate = (record if kind == "CONTINUITY_CANDIDATE"
                     else self.load(candidate_ref, "CONTINUITY_CANDIDATE"))
        request = candidate["request"]
        require(request["world_ref"] == payload["world_ref"], "VIEW_DENIED", "Continuity history unavailable")
        if review:
            require(review["world_ref"] == request["world_ref"] and candidate_ref["sha256"] == review["candidate_sha256"]
                    and review["impact_sha256"] == fingerprint(candidate["impact"]),
                    "PROJECTION_CORRUPT", "Continuity review differs from its candidate")
            if kind == "CONTINUITY_REVIEW":
                require(payload["candidate_ref"] == candidate_ref and payload["decision"] == review["request"]["decision"],
                        "PROJECTION_CORRUPT", "Continuity review differs from the history record")
            else:
                require(record["candidate_ref"] == candidate_ref and record["request"] == request
                        and review["request"]["decision"] == "APPROVED",
                        "PROJECTION_CORRUPT", "Continuity publication differs from its approval")
        return ref, record, candidate_ref, candidate, review_ref, review

    def source_worlds(self, request):
        prior_ref = request["expected_prior_ref"]
        requests = [request]
        if prior_ref:
            prior = self.load(prior_ref, "CONTINUITY_SNAPSHOT")["request"]
            require(prior["series_id"] == request["series_id"], "PROJECTION_CORRUPT",
                    "Continuity source belongs to another series")
            requests.append(prior)
        worlds = {}

        def add(world):
            require(world["work_id"] == self.work_id, "VIEW_DENIED", "Continuity source belongs to another work")
            worlds[world["world_revision_id"]] = world

        for body in requests:
            add(body["world_ref"])
            for ref in body["ordered_release_refs"]:
                record = self.load(ref, "RELEASE_RECORD")
                add(self.load(record["manifest_ref"], "RELEASE_MANIFEST")["world_ref"])
            for item in body["entries"]:
                for source in item["source_events"]:
                    add(source["world_ref"])
                for source in item["source_texts"]:
                    record = self.load(source["release_ref"], "RELEASE_RECORD")
                    add(self.load(record["manifest_ref"], "RELEASE_MANIFEST")["world_ref"])
        return list(worlds.values())

    def sources(self, event, desk_branch, subject=None):
        request = (subject or self.subject(event))[3]["request"]
        return [{"world_ref": world, "through": None} for world in self.source_worlds(request)
                if world["branch_id"] != desk_branch]

    def _legacy_original(self, review, reading):
        match = _LEGACY_ORIGINAL.search(review["request"]["reason"])
        if not match:
            return None
        row = self.repo.one("artifacts", {"work_id": self.work_id, "kind": "EVIDENCE",
                                        "created_by": review["principal_id"], "artifact_revision_id": match[1]})
        if row is None or row["created_at"] > datetime.fromisoformat(review["recorded_at"]):
            return None
        ref = {key: row[key] for key in ("artifact_id", "artifact_revision_id", "sha256")}
        try:
            raw = read_continuity_review_original(self.kernel, self.repo, self.work_id, ref, review["principal_id"])
        except DomainError as error:
            if error.code != "INVALID_EVIDENCE":
                raise
            return None
        reason = review["request"]["reason"][:match.start()].strip()
        return ref if matches_continuity_original(
            self.kernel, raw, review["request"], reading, reason=reason
        ) else None

    def evidence(self, event, subject, *, offset=None, limit=None, view=None, scene_index=None):
        ref, record, candidate_ref, candidate, review_ref, review = subject
        request = candidate["request"]
        kind = CONTINUITY_EVIDENCE[event["topic"]]
        require(scene_index is None, "INVALID_ARGUMENT", "Continuity evidence is paged by entry")
        result = {"candidate_ref": candidate_ref, "series_id": request["series_id"], "operation": request["operation"],
                  "release_refs": request["ordered_release_refs"], "prior_snapshot_ref": request["expected_prior_ref"],
                  "revision_reason": request["revision_reason"], "recorded_at": record["recorded_at"]}
        if kind == "CONTINUITY_SNAPSHOT":
            result["selection_epoch"] = record["selection_epoch"]
            result["historical_release_ordinals"] = record["historical_release_ordinals"]
        if review is not None:
            decision = review["request"]
            reading = self.load(decision["reading_ref"], "CONTINUITY_READING")
            require(reading["candidate_ref"] == candidate_ref and reading["input_sha256"] == candidate["input_sha256"]
                    and reading["world_ref"] == request["world_ref"] and reading["principal_id"] == review["principal_id"]
                    and reading["grant_id"] == review["grant_id"] and reading["grant_epoch"] == review["grant_epoch"]
                    and reading["mode"] == "COMPLETE_ORIGINALS_DELIVERED",
                    "PROJECTION_CORRUPT", "Continuity reading differs from its reviewed candidate")
            original = decision.get("original_review_ref") or self._legacy_original(review, reading)
            result.update(review_ref=review_ref, reading_ref=decision["reading_ref"], decision=decision["decision"],
                          reason=decision["reason"], read_scene_count=len(reading["text_refs"]),
                          delivered_sha256=reading["delivered_sha256"])
            if original:
                result["original_review_ref"] = original
            if view == "original_review":
                require(original, "VIEW_DENIED", "Original continuity review is unavailable")
                text = read_continuity_review_original(self.kernel, self.repo, self.work_id, original,
                                                        review["principal_id"])
                start, end, after = _page(offset, limit, len(text), default=4000, maximum=TEXT_LIMIT)
                result = {"text": text[start:end], "text_length": len(text), "next_offset": after,
                          "span": span_for(text, start, end), "original_review_ref": original}
                return {"kind": kind, "artifact_ref": ref, "content": result}
        require(view is None, "INVALID_ARGUMENT", "Select an available continuity evidence view")
        entries = request["entries"]
        start, end, after = _page(offset, limit, max(1, len(entries)), default=8, maximum=20)
        items = entries[start:end]
        if kind == "CONTINUITY_SNAPSHOT":
            items = [{**item, "evidence_status": record["entry_evidence_status"][item["entry_id"]]} for item in items]
        result.update(total_items=len(entries), items=items, next_offset=after)
        return {"kind": kind, "artifact_ref": ref, "content": result}


def read_continuity_review_original(kernel, repo, work_id, ref, reviewer):
    row = kernel.artifact(repo, ref, work_id, kind="EVIDENCE")
    require(row["created_by"] == reviewer, "VIEW_DENIED", "Original continuity review belongs to another reviewer")
    raw = kernel.objects.read(ref["sha256"])
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        text = ""
    require(text.strip(), "INVALID_EVIDENCE", "Original continuity review must contain UTF-8 text")
    return text


def matches_continuity_original(kernel, raw, review, reading, *, reason):
    try:
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw.strip(), re.S)
        report = strict_json_loads(fenced[1] if fenced else raw)
        expected = {"APPROVED": "PASS", "CHANGES_REQUIRED": "RETURN"}[review["decision"]]
        if (report["candidate_sha256"] != review["candidate_ref"]["sha256"] or report["verdict"] != expected
                or report["reason"].strip() != reason):
            return False
        if [item["text_sha256"] for item in report["readings"]] != [ref["sha256"] for ref in reading["text_refs"]]:
            return False
        for item, ref in zip(report["readings"], reading["text_refs"], strict=True):
            quote = item["quote"]
            if not isinstance(quote, str) or not quote.strip():
                return False
            text = kernel.objects.read(ref["sha256"]).decode("utf-8")
            start = text.find(quote)
            if start < 0 or text.find(quote, start + 1) >= 0:
                return False
    except DomainError as error:
        if error.code != "INVALID_ARGUMENT":
            raise
        return False
    except (ValueError, TypeError, KeyError, AttributeError):
        return False
    return True
