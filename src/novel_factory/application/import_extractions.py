"""Editorial setting proposals extracted from fixed spans in an imported manuscript."""

from uuid import UUID, uuid5

from novel_factory.application.author_import import AuthorImport
from novel_factory.application.kernel import require
from novel_factory.domain.canonical import fingerprint


class ImportExtractions:
    KIND = "AUTHOR_IMPORT_EXTRACTION"

    def __init__(self, desk):
        self.desk = desk
        self.manuscript = AuthorImport(desk)
        self.kernel = desk.kernel

    def _prefix(self, batch_id):
        return f"AUTHOR_EXTRACTION:{self.desk.branch_id}:{UUID(batch_id)}:"

    def _key(self, batch_id, candidate_id):
        return {"work_id": self.desk.work_id, "selection_kind": self._prefix(batch_id) + str(UUID(candidate_id))}

    def _payload(self, repo, pointer):
        ref = pointer["artifact_ref"]
        value = self.kernel.artifact(repo, ref, self.desk.work_id, kind=self.KIND)["payload"]
        return {**value, "revision_ref": ref}

    def _store(self, repo, key, payload, pointer=None):
        ref = self.kernel._blob(payload)
        self.kernel._register_artifact(repo, ref, self.desk.work_id, payload,
                                       self.KIND, self.desk.principal.principal_id)
        if pointer:
            repo.change("selections", key, {"epoch": pointer["epoch"] + 1, "artifact_ref": ref})
        else:
            repo.add("selections", {**key, "epoch": 1, "artifact_ref": ref})
        return {**payload, "revision_ref": ref}

    def list(self, batch_id, after=None, limit=24):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            self.manuscript._batch(repo, batch_id)
            after = self._key(batch_id, after)["selection_kind"] if after else None
            rows = repo.author_import_extractions(self.desk.work_id, self._prefix(batch_id), after, int(limit) + 1)
            items = rows[:int(limit)]
            return {"items": items, "next_cursor": items[-1]["candidate_id"] if len(rows) > int(limit) else None}

    def submit(self, batch_id, candidates):
        batch_id = str(UUID(batch_id))
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.manuscript.scope, lock="update")
            _, state = self.manuscript._batch(repo, batch_id)
            manifest = self.kernel.artifact(repo, state["manifest_ref"], self.desk.work_id,
                                            kind="AUTHOR_IMPORT_MANIFEST")["payload"]
            checked = []
            for proposal in candidates:
                index, start, end = (int(proposal[name]) for name in ("entry_index", "start", "end"))
                require(index < len(manifest["entries"]), "INVALID_ARGUMENT", "Extraction scene is missing")
                entry = manifest["entries"][index]
                require(entry["start"] <= start < end <= entry["end"]
                        and manifest["source"][start:end] == proposal["quote"],
                        "EXTRACTION_SOURCE_MISMATCH", "Extraction must quote the indicated exact original span")
                claim = {**proposal, "entry_index": index, "start": start, "end": end}
                candidate_id = str(uuid5(UUID(batch_id), fingerprint(claim)))
                checked.append((candidate_id, claim))
            results = []
            for candidate_id, claim in checked:
                key = self._key(batch_id, candidate_id)
                pointer = repo.one("selections", key)
                if pointer:
                    results.append(self._payload(repo, pointer))
                    continue
                value = {**claim, "candidate_id": candidate_id, "batch_id": batch_id,
                         "world_ref": state["world_ref"], "source_sha256": state["source_sha256"],
                         "status": "PENDING", "submitted_by": self.desk.principal.principal_id}
                created = self._store(repo, key, value)
                self._log(repo, "proposed", created)
                results.append(created)
            return {"items": results}

    def _log(self, repo, action, value):
        repo.outbox(f"author.import_extraction_{action}", "branch", self.desk.branch_id, {
            **{key: value[key] for key in ("world_ref", "batch_id", "candidate_id", "category", "title", "status")},
            "extraction_ref": value["revision_ref"],
        }, "author-extraction:" + value["revision_ref"]["artifact_revision_id"])

    def review(self, batch_id, candidate_id, expected_ref, decision, reason):
        key = self._key(batch_id, candidate_id)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            grant = self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.manuscript.scope, lock="update")
            pointer = repo.one("selections", key)
            require(pointer is not None, "VIEW_DENIED", "Extraction unavailable")
            current = self._payload(repo, pointer)
            reviewer = self.desk.principal.principal_id
            require(grant["role_id"] == "human_editor" or current["submitted_by"] != reviewer,
                    "VIEW_DENIED", "An author Agent needs a separate review identity")
            if (current.get("prior_ref") == expected_ref and current["status"] == decision
                    and current.get("review_reason") == reason and current.get("reviewed_by") == reviewer):
                return current
            require(current["revision_ref"] == expected_ref and current["status"] == "PENDING",
                    "EXTRACTION_VERSION_CONFLICT", "Refresh the extraction review")
            current.pop("revision_ref")
            value = {**current, "status": decision, "prior_ref": expected_ref,
                     "review_reason": reason, "reviewed_by": reviewer}
            reviewed = self._store(repo, key, value, pointer)
            self._log(repo, "reviewed", reviewed)
            return reviewed
