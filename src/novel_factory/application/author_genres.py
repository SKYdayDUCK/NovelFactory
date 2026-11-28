"""Branch-scoped type profiles and immutable template selections."""

from novel_factory.application.kernel import require
from novel_factory.application.release import _payload
from novel_factory.domain.canonical import fingerprint
from novel_factory.domain.genre_profiles import TEMPLATES, compare, compose, empty_profile, label_conflicts, restore_profile


class AuthorGenres:
    KIND = "AUTHOR_GENRE_PROFILE"
    TOPIC = "author.genre_profile_saved"

    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.scope = {"work_id": desk.work_id, "branch_id": desk.branch_id}
        self.slot = {"work_id": desk.work_id, "selection_kind": f"AUTHOR_GENRE_PROFILE:{desk.branch_id}"}

    def _revision(self, repo, ref):
        value = _payload(repo, self.kernel, ref, self.desk.work_id, self.KIND)
        require(all(value["world_ref"][key] == identity for key, identity in self.scope.items()),
                "VIEW_DENIED", "Genre profile is outside the configured branch")
        return value

    def read(self, revision_ref=None):
        with self.kernel.objects.lock(), self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            grant = self.desk.authorize(repo)
            pointer = repo.one("selections", self.slot)
            current = pointer["artifact_ref"] if pointer else None
            ref = revision_ref or current
            saved = self._revision(repo, ref) if ref else {"profile": empty_profile()}
            return {"world_ref": self.kernel.head(repo, **self.scope), "current_ref": current,
                    "revision_ref": ref, "recorded_at": saved.get("recorded_at"), "profile": saved["profile"],
                    "templates": TEMPLATES, "can_submit": self.desk._can_submit(repo, grant)}

    def _preview(self, repo, world_ref, expected_ref, change):
        require(all(world_ref[key] == value for key, value in self.scope.items()), "VIEW_DENIED",
                "Genre profile is outside the configured branch")
        require(self.kernel.head(repo, **self.scope) == world_ref, "HEAD_CONFLICT", "Refresh the author branch")
        pointer = repo.one("selections", self.slot)
        current = pointer["artifact_ref"] if pointer else None
        require(current == expected_ref, "GENRE_PROFILE_CONFLICT", "The work's genre profile has changed")
        before = self._revision(repo, current)["profile"] if current else empty_profile()
        if change["kind"] == "restore":
            require(change["revision_ref"] != current, "INVALID_ARGUMENT", "Choose an earlier profile version")
            ref = change["revision_ref"]
            target = self._revision(repo, ref)["profile"] if ref else empty_profile()
            profile = restore_profile(target, before)
            conflicts = {}
        else:
            profile, conflicts = compose(before, change)
        duplicate_labels = label_conflicts(profile)
        return {"world_ref": world_ref, "expected_ref": current, "profile": profile, "conflicts": conflicts,
                "label_conflicts": duplicate_labels,
                "changes": compare(before, profile),
                "preview_sha256": fingerprint([world_ref, current, change, profile, conflicts, duplicate_labels])}, pointer

    def preview(self, world_ref, expected_ref, change):
        with self.kernel.objects.lock(), self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            preview, _ = self._preview(repo, world_ref, expected_ref, change)
            return preview

    def apply(self, world_ref, expected_ref, change, preview_sha256, idempotency_key):
        principal, work = self.desk.principal, self.desk.work_id
        request = {"world_ref": world_ref, "expected_ref": expected_ref, "change": change, "preview_sha256": preview_sha256}
        command = self.KIND
        key = f"{self.desk.branch_id}:{idempotency_key}"
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE", allow_replay=True)
            branch = repo.one("branches", self.scope, lock="update")
            prior = self.kernel._prior(repo, principal, work, command, key, request)
            if prior:
                return prior
            self.desk.require_editable(branch)
            preview, pointer = self._preview(repo, world_ref, expected_ref, change)
            require(preview["preview_sha256"] == preview_sha256, "GENRE_PROFILE_CONFLICT", "Recheck the genre preview")
            require(not (preview["conflicts"] or preview["label_conflicts"]),
                    "GENRE_FIELD_CONFLICT", "Resolve each shared field before saving")
            profile = preview["profile"]
            require(any(preview["changes"].values()), "INVALID_ARGUMENT", "The profile is unchanged")
            value = {"world_ref": world_ref, "profile": profile, "prior_ref": expected_ref,
                     "operation": change["kind"], "restored_from_ref": change.get("revision_ref"),
                     "recorded_at": repo.now().isoformat()}
            ref = self.kernel._blob(value)
            self.kernel._register_artifact(repo, ref, work, value, self.KIND, principal.principal_id)
            if pointer:
                repo.change("selections", self.slot, {"artifact_ref": ref, "epoch": pointer["epoch"] + 1})
            else:
                repo.add("selections", {**self.slot, "artifact_ref": ref, "epoch": 1})
            event_id = repo.outbox(self.TOPIC, "branch", self.desk.branch_id,
                                   {"world_ref": world_ref, "profile_ref": ref, "restored": change["kind"] == "restore"},
                                   "genre-profile:" + ref["artifact_revision_id"])
            result = {"revision_ref": ref, "event_id": event_id, **value}
            self.kernel._receipt(repo, principal, world_ref, command, key, request, result)
            return result
