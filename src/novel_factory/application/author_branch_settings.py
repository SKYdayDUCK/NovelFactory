"""Selectively adopt one reviewed setting across an authorized editorial fork."""

from uuid import UUID

from .author_branch_scenes import branch_transfer_scope
from .kernel import require, world_ref
from .library_settings import pin_setting, setting_version, source_material
from ..domain.canonical import fingerprint


class AuthorBranchSettings:
    def __init__(self, library):
        self.library = library
        self.kernel = library.kernel

    def _scope(self, repo, universe_id, setting_id, source_branch_id, target_membership_id, *, editing=False):
        self.library.authorize(repo)
        universe_id, setting_id, source_branch_id, target_membership_id = (
            str(UUID(value)) for value in (universe_id, setting_id, source_branch_id, target_membership_id))
        universe = self.library._universe(repo, universe_id, editing=editing)
        entry = repo.one("library_settings", {"universe_id": universe_id, "setting_id": setting_id})
        require(entry, "VIEW_DENIED", "Library resource unavailable")
        target_member, _ = self.library._membership(repo, target_membership_id, universe_id=universe_id)
        work = target_member["work_id"]
        source, target, child, _, grant = branch_transfer_scope(
            self.library, repo, work, source_branch_id, target_member["branch_id"])
        require(repo.library_memberships(universe_id, [(work, source_branch_id)], order="reading_order", limit=1),
                "VIEW_DENIED", "The source branch must belong to this universe")
        return universe, entry, source, target, child, grant

    def _version(self, repo, entry, version_id):
        _, version = setting_version(repo, entry["universe_id"], entry["setting_id"], version_id)
        _, _, grant = self.library._desk(repo, version["work_id"], version["branch_id"])
        content = source_material(self.library, repo, version, grant)
        return {"setting_version_id": version_id, "version_number": version["version_number"],
                "source_world_ref": world_ref(version), "dossier_ref": version["dossier_ref"],
                "review_ref": version["review_ref"], "content": content}

    def _preview(self, repo, scope):
        universe, entry, source, target, child, grant = scope
        setting_id = entry["setting_id"]
        worlds = [self.kernel.head(repo, desk.work_id, desk.branch_id) for desk in (source, target)]
        pins = [repo.one("library_setting_pins", {"work_id": desk.work_id, "branch_id": desk.branch_id,
                                                 "setting_id": setting_id}) for desk in (source, target)]
        left, right = [self._version(repo, entry, pin["setting_version_id"]) if pin else None for pin in pins]
        baseline = repo.author_branch_setting_base(child["branch_id"], setting_id)
        recorded = bool(baseline and baseline["recorded"])
        if left is None:
            status = "SOURCE_UNPINNED"
        elif left == right:
            status = "ALREADY_SAME"
        elif right is None or (recorded and baseline["version_id"] == right["setting_version_id"]):
            status = "READY"
        else:
            status = "CONFLICT"
        pin_cuts = [[pin["setting_version_id"], pin["target_world_revision_id"]] if pin else None for pin in pins]
        scope_hash = fingerprint([entry["universe_id"], setting_id, worlds, pin_cuts, recorded,
                                  baseline["version_id"] if recorded else None])
        return {"setting_id": setting_id, "title": entry["title"], "source_world_ref": worlds[0],
                "target_world_ref": worlds[1], "source": left, "target": right, "status": status,
                "baseline_recorded": recorded, "preview_sha256": scope_hash,
                "can_submit": (self.library.binding.writable and universe["owner_principal_id"] == self.library.principal.principal_id
                               and target._can_submit(repo, grant))}

    def preview(self, **selection):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            return self._preview(repo, self._scope(repo, **selection))

    def apply(self, preview_sha256, acknowledge_conflict, reason, idempotency_key, **selection):
        principal = self.library.principal
        request = {**selection, "preview_sha256": preview_sha256, "acknowledge_conflict": acknowledge_conflict, "reason": reason}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            require(self.library.binding.writable, "VIEW_DENIED", "Library writing is unavailable")
            scope = self._scope(repo, **selection, editing=True)
            universe, entry, source, target, _, _ = scope
            target.authorize(repo, "ARTIFACT_WRITE", allow_replay=True)
            work = target.work_id
            branches = {branch: repo.one("branches", {"work_id": work, "branch_id": branch}, lock="update")
                        for branch in sorted((source.branch_id, target.branch_id))}
            command = "BRANCH_SETTING_ADOPT"
            if prior := self.kernel._prior(repo, principal, work, command, idempotency_key, request):
                self._version(repo, entry, prior["setting_version_id"])
                if prior["previous_setting_version_id"] is not None:
                    self._version(repo, entry, prior["previous_setting_version_id"])
                return prior
            target.require_editable(branches[target.branch_id])
            preview = self._preview(repo, scope)
            require(preview["preview_sha256"] == preview_sha256, "SETTING_PIN_CONFLICT", "Refresh the setting comparison")
            require(preview["status"] == "READY" or (preview["status"] == "CONFLICT" and acknowledge_conflict),
                    "SETTING_PIN_CONFLICT", "Choose a transferable setting and explicitly resolve any conflicting pin")
            world = preview["target_world_ref"]
            incoming = preview["source"]["setting_version_id"]
            result, _ = pin_setting(self.library, repo, universe["universe_id"], {
                "setting_id": entry["setting_id"], "setting_version_id": incoming,
                "target_membership_id": selection["target_membership_id"], "target_world_ref": world,
            })
            result |= {"setting_id": entry["setting_id"], "source_world_ref": preview["source_world_ref"],
                       "previous_setting_version_id": preview["target"]["setting_version_id"] if preview["target"] else None,
                       "reason": reason, "resolved_conflict": preview["status"] == "CONFLICT",
                       "epoch": universe["epoch"] + 1}
            repo.change("library_universes", {"universe_id": universe["universe_id"]}, {"epoch": result["epoch"]})
            self.kernel._receipt(repo, principal, world, command, idempotency_key, request, result)
            repo.outbox("author.branch_setting_adopted", "branch", target.branch_id,
                        {"world_ref": world, **result}, "branch-setting:" + fingerprint([principal.principal_id, work, idempotency_key]))
            return result
