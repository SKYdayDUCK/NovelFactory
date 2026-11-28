"""Channel schedules and reported publication receipts for frozen manuscript slices."""

from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid5

from novel_factory.application.author_manuscripts import frozen_release
from novel_factory.application.kernel import require
from novel_factory.domain.canonical import canonical_bytes, fingerprint


class AuthorPublication:
    KIND = "AUTHOR_PUBLICATION"

    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.scope = {"work_id": desk.work_id, "branch_id": desk.branch_id}
        self.prefix = f"AUTHOR_PUBLICATION:{desk.branch_id}:"

    def _authorize(self, repo, write=False):
        grant = self.desk.authorize(repo, "ARTIFACT_WRITE" if write else "READ")
        require("PLAN_READ" in grant["capabilities"] and "WORLD" in grant["planes"]
                and grant["actor_id"] is None, "VIEW_DENIED", "Publication requires full book evidence")

    def _key(self, entry_id):
        return {"work_id": self.desk.work_id, "selection_kind": self.prefix + str(UUID(entry_id))}

    def _payload(self, repo, ref):
        return self.kernel.artifact(repo, ref, self.desk.work_id, kind=self.KIND)["payload"]

    def _entry(self, repo, entry_id, revision_ref=None):
        entry_id = str(UUID(entry_id))
        pointer = repo.one("selections", self._key(entry_id))
        require(pointer is not None, "VIEW_DENIED", "Publication schedule unavailable")
        ref = revision_ref or pointer["artifact_ref"]
        value = self._payload(repo, ref)
        require(value["entry_id"] == entry_id and value["world_ref"]["branch_id"] == self.desk.branch_id,
                "VIEW_DENIED", "Publication schedule unavailable")
        return {**value, "revision_ref": ref}

    def _release(self, repo, release_ref):
        _, manifest = frozen_release(self.kernel, repo, self.desk.work_id, release_ref)
        require(all(manifest["world_ref"][key] == value for key, value in self.scope.items()),
                "VIEW_DENIED", "The frozen manuscript belongs to a different branch")
        return manifest

    def _file(self, repo, entry, format):
        manifest = self._release(repo, entry["release_ref"])
        require(manifest["manifest_sha256"] == entry["manifest_sha256"],
                "PROJECTION_CORRUPT", "The frozen manuscript differs from the schedule")
        items = [manifest["ordered_artifacts"][index] for index in entry["scene_indices"]]
        text = "\n\n".join(self.kernel.objects.read(item["artifact_ref"]["sha256"]).decode("utf-8") for item in items)
        extension = "md" if format == "MARKDOWN" else "txt"
        result = {"text": text, "sha256": sha256(text.encode("utf-8")).hexdigest(), "format": format,
                  "filename": f"{entry['entry_id']}.{extension}"}
        require(len(canonical_bytes(result)) <= 3_500_000, "CAPACITY_LIMIT", "Export fewer frozen scenes per publication")
        return result

    def _save(self, repo, value, pointer):
        key = self._key(value["entry_id"])
        ref = self.kernel._blob(value)
        self.kernel._register_artifact(repo, ref, self.desk.work_id, value, self.KIND, self.desk.principal.principal_id)
        fields = {"epoch": value["epoch"], "artifact_ref": ref}
        if pointer:
            repo.change("selections", key, fields)
        else:
            repo.add("selections", {**key, **fields})
        repo.outbox("author.publication_" + value["status"].lower(), "branch", self.desk.branch_id, {
            "world_ref": value["world_ref"], "publication_ref": ref,
            **{name: value[name] for name in ("entry_id", "channel", "unit", "status")},
        }, "author-publication:" + ref["artifact_revision_id"])
        return {**value, "revision_ref": ref}

    def list(self, limit=24):
        with self.kernel.db.uow(write=False) as repo:
            self._authorize(repo)
            return {"entries": repo.author_publications(self.desk.work_id, self.prefix, int(limit))}

    def read(self, entry_id, revision_ref=None):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self._authorize(repo)
            return self._entry(repo, entry_id, revision_ref)

    def schedule(self, channel, unit, planned_at, release_ref, scene_indices, expected_epoch, idempotency_key):
        channel, unit = channel.strip(), unit.strip()
        expected_epoch = int(expected_epoch)
        scene_indices = [int(index) for index in scene_indices]
        require(scene_indices == sorted(set(scene_indices)), "INVALID_ARGUMENT", "Select frozen scenes in reading order")
        entry_id = str(uuid5(UUID(self.desk.branch_id), fingerprint([channel.casefold(), unit.casefold()])))
        request = {"channel": channel, "unit": unit, "planned_at": planned_at,
                   "release_ref": release_ref, "scene_indices": scene_indices, "expected_epoch": expected_epoch}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self._authorize(repo, write=True)
            repo.one("branches", self.scope, lock="update")
            command = "AUTHOR_PUBLICATION_SCHEDULE"
            key = f"{self.desk.branch_id}:{idempotency_key}"
            prior = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, command, key, request)
            if prior:
                return prior
            pointer = repo.one("selections", self._key(entry_id))
            require((pointer["epoch"] if pointer else 0) == expected_epoch,
                    "PUBLICATION_EPOCH_CONFLICT", "Refresh the channel schedule")
            manifest = self._release(repo, release_ref)
            require(scene_indices[-1] < len(manifest["ordered_artifacts"]),
                    "INVALID_ARGUMENT", "The frozen manuscript does not contain a selected scene")
            world_ref = manifest["world_ref"]
            value = {**request, "entry_id": entry_id, "world_ref": world_ref,
                     "manifest_sha256": manifest["manifest_sha256"],
                     "prior_ref": pointer["artifact_ref"] if pointer else None,
                     "epoch": expected_epoch + 1, "status": "SCHEDULED", "updated_at": datetime.now(UTC).isoformat()}
            result = self._save(repo, value, pointer)
            self.kernel._receipt(repo, self.desk.principal, world_ref, command, key, request, result)
            return result

    def export(self, entry_id, revision_ref, format):
        with self.kernel.objects.lock(), self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self._authorize(repo)
            entry = self._entry(repo, entry_id, revision_ref)
            return self._file(repo, entry, format)

    def record(self, entry_id, revision_ref, expected_epoch, external_id, published_at, evidence, format,
               export_sha256, idempotency_key):
        entry_id, expected_epoch = str(UUID(entry_id)), int(expected_epoch)
        require(datetime.fromisoformat(published_at.upper().replace("Z", "+00:00")) <= datetime.now(UTC),
                "INVALID_ARGUMENT", "Publication time cannot be in the future")
        request = {"entry_id": entry_id, "revision_ref": revision_ref, "expected_epoch": expected_epoch, "external_id": external_id,
                   "published_at": published_at, "evidence": evidence, "format": format, "export_sha256": export_sha256}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self._authorize(repo, write=True)
            repo.one("branches", self.scope, lock="update")
            command = "AUTHOR_PUBLICATION_RECORD"
            key = f"{self.desk.branch_id}:{idempotency_key}"
            prior = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, command, key, request)
            if prior:
                return prior
            pointer = repo.one("selections", self._key(entry_id))
            current = self._entry(repo, entry_id)
            require(current["revision_ref"] == revision_ref and current["epoch"] == expected_epoch
                    and current["status"] == "SCHEDULED",
                    "PUBLICATION_EPOCH_CONFLICT", "Refresh the channel schedule")
            require(self._file(repo, current, format)["sha256"] == export_sha256,
                    "PUBLICATION_VERSION_CONFLICT", "Receipt does not match this frozen export")
            prior_ref = current.pop("revision_ref")
            value = {**current, "prior_ref": prior_ref, "epoch": expected_epoch + 1,
                     "status": "REPORTED", "updated_at": datetime.now(UTC).isoformat(),
                     "receipt": {**request, "reported_by": self.desk.principal.principal_id}}
            result = self._save(repo, value, pointer)
            self.kernel._receipt(repo, self.desk.principal, current["world_ref"], command, key, request, result)
            return result
