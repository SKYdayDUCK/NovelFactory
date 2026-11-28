"""Compare and selectively submit working prose across an authorized fork."""

from uuid import UUID

from novel_factory.application.kernel import require
from novel_factory.domain.canonical import fingerprint


def branch_transfer_scope(library, repo, work_id, source_branch_id, target_branch_id):
    source, source_row, _ = library._desk(repo, work_id, source_branch_id)
    target, target_row, target_grant = library._desk(repo, work_id, target_branch_id)
    require(source_branch_id != target_branch_id, "INVALID_ARGUMENT", "Compare distinct editorial branches")
    if (source_row.get("fork_ref") or {}).get("branch_id") == target_branch_id:
        child, parent, parent_desk = source_row, target_row, target
    else:
        child, parent, parent_desk = target_row, source_row, source
    can_transfer = child["kind"] == "CANDIDATE" or (
        target_branch_id == child["branch_id"] and child["kind"] == "REPAIR"
        and repo.one("works", {"work_id": work_id})["canon_branch_id"] == target_branch_id
    )
    require(can_transfer and (child.get("fork_ref") or {}).get("branch_id") == parent["branch_id"],
            "INVALID_ARGUMENT", "Choose a direct editorial fork or transfer into its promoted repair")
    return source, target, child, parent_desk, target_grant


class AuthorBranchScenes:
    def __init__(self, library):
        self.library = library
        self.kernel = library.kernel

    def branches(self, work_id, branch_id):
        from novel_factory.application.world_drafts import allows_editorial_branch

        work_id, branch_id = str(UUID(work_id)), str(UUID(branch_id))
        scopes = {scope: principal for scope, principal in self.library.scopes.items() if scope[0] == work_id}
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.library.authorize(repo)
            _, here, _ = self.library._desk(repo, work_id, branch_id)
            canonical = repo.one("works", {"work_id": work_id})["canon_branch_id"]
            allowed = [row["branch_id"] for row in repo.library_grants(scopes)
                       if row["branch_id"] != branch_id and allows_editorial_branch(row, row["branch_id"])]
            neighbors = repo.many("branches", {"work_id": work_id, "branch_id": allowed}, order=("created_at", "branch_id"))
            titles = repo.author_branch_titles(allowed)
            result = []
            for row in neighbors:
                if (row.get("fork_ref") or {}).get("branch_id") == branch_id:
                    if row["kind"] == "CANDIDATE":
                        relationship = "CANDIDATE"
                    elif self._canonical_repair(row, canonical):
                        relationship = "REPAIR_SUCCESSOR"
                    else:
                        continue
                elif (here.get("fork_ref") or {}).get("branch_id") == row["branch_id"]:
                    if here["kind"] == "CANDIDATE":
                        relationship = "PARENT"
                    elif self._canonical_repair(here, canonical):
                        relationship = "REPAIR_PARENT"
                    else:
                        continue
                else:
                    continue
                result.append({"branch_id": row["branch_id"], "relationship": relationship,
                               "world_revision_id": row["head_revision_id"], "title": titles.get(row["branch_id"]),
                               "archived": row["author_archived"]})
            return {"branches": result}

    @staticmethod
    def _canonical_repair(branch, canon_branch_id):
        return branch["kind"] == "REPAIR" and branch["branch_id"] == canon_branch_id

    def _scope(self, repo, work_id, source_branch_id, target_branch_id, scene_id):
        self.library.authorize(repo)
        work_id, source_branch_id, target_branch_id, scene_id = (
            str(UUID(value)) for value in (work_id, source_branch_id, target_branch_id, scene_id)
        )
        source, target, child, parent_desk, target_grant = branch_transfer_scope(
            self.library, repo, work_id, source_branch_id, target_branch_id)
        return work_id, scene_id, source, target, child, parent_desk, target_grant

    @staticmethod
    def _passage(repo, desk, scene_id, revision_ref=None):
        _, slot, kind = desk._slot(scene_id)
        if revision_ref is None:
            pointer = repo.one("author_scene_drafts", slot)
            revision_ref = pointer["artifact_ref"] if pointer else None
        draft = desk._artifact(repo, revision_ref, kind, scene_id) if revision_ref else None
        return {"revision_ref": revision_ref, "draft_world_ref": draft["world_ref"] if draft else None,
                "scene_text": draft["fields"].get("scene_text", "") if draft else "",
                "placement": draft["fields"].get("placement") if draft else None}

    def _preview(self, repo, scope):
        work, scene_id, source, target, child, parent_desk, target_grant = scope
        frozen = repo.author_branch_base(child["branch_id"], scene_id)
        last = repo.author_branch_last_transfer(work, source.branch_id, target.branch_id, scene_id)
        baseline = parent_desk
        base_ref = frozen["revision_ref"] if frozen is not None else None
        if last is not None:
            baseline = target if last["world_ref"]["branch_id"] == target.branch_id else source
            base_ref = last["revision_ref"]
        initial = self._passage(repo, baseline, scene_id, base_ref) if base_ref else None
        left, right = self._passage(repo, source, scene_id), self._passage(repo, target, scene_id)
        source_world = self.kernel.head(repo, work, source.branch_id)
        target_world = self.kernel.head(repo, work, target.branch_id)
        source_text, target_text = left["scene_text"], right["scene_text"]
        base_text = initial["scene_text"] if initial else ""
        world_differs = (repo.author_world_state_hash(source_world) != repo.author_world_state_hash(target_world)
                         or bool(left["draft_world_ref"] and left["draft_world_ref"] != source_world)
                         or bool(right["draft_world_ref"] and right["draft_world_ref"] != target_world))
        if not source_text:
            status = "SOURCE_EMPTY"
        elif source_text == target_text:
            status = "ALREADY_SAME"
        elif frozen is None:
            status = "BASE_UNAVAILABLE"
        elif not right["revision_ref"] and repo.author_scene_has_history(work, target.branch_id, scene_id):
            status = "CONFLICT"
        elif right["revision_ref"] and source_text == base_text:
            status = "SOURCE_UNCHANGED"
        elif right["revision_ref"] and target_text != base_text:
            status = "CONFLICT"
        else:
            status = "READY"
        snapshot = {"source_world_ref": source_world, "target_world_ref": target_world,
                    "fork_world_ref": child["fork_ref"],
                    "base_world_ref": initial["draft_world_ref"] if initial else None, "scene_id": scene_id,
                    "base_revision_ref": base_ref, "source_revision_ref": left["revision_ref"],
                    "target_revision_ref": right["revision_ref"], "base_recorded": frozen is not None,
                    "base_kind": "LAST_TRANSFER" if last is not None else "FORK"}
        return {**snapshot, "preview_hash": fingerprint(snapshot), "status": status,
                "base": initial, "source": left, "target": right, "world_differs": world_differs,
                "can_submit": self.library.binding.writable and target._can_submit(repo, target_grant)}

    def compare(self, **selection):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            return self._preview(repo, self._scope(repo, **selection))

    def apply(self, preview_hash, acknowledge_world_difference, reason, idempotency_key, **selection):
        request = {**selection, "preview_hash": preview_hash,
                   "acknowledge_world_difference": acknowledge_world_difference, "reason": reason}
        principal = self.library.principal
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            scope = self._scope(repo, **selection)
            work, scene_id, source, target, _, _, _ = scope
            require(self.library.binding.writable, "VIEW_DENIED", "Library writing is unavailable")
            target.authorize(repo, "ARTIFACT_WRITE", allow_replay=True)
            locked = {branch: repo.one("branches", {"work_id": work, "branch_id": branch}, lock="update")
                      for branch in sorted((source.branch_id, target.branch_id))}
            prior = self.kernel._prior(repo, principal, work, "BRANCH_SCENE_ADOPT", idempotency_key, request)
            if prior:
                return prior
            target.require_editable(locked[target.branch_id])
            preview = self._preview(repo, scope)
            require(preview["preview_hash"] == preview_hash, "DRAFT_VERSION_CONFLICT",
                    "A branch or draft changed; compare again before submitting")
            require(preview["status"] == "READY", "DRAFT_VERSION_CONFLICT",
                    "This comparison has no transferable draft")
            require(not preview["world_differs"] or acknowledge_world_difference, "DRAFT_WORLD_REVIEW_REQUIRED",
                    "Review differences in the branches' world states")
            before = preview["target"]
            incoming = preview["source"]
            world = preview["target_world_ref"]
            changes = {"scene_text": incoming["scene_text"]}
            if before["revision_ref"] is None:
                placement = incoming["placement"]
                slot = tuple(placement[key] for key in ("volume", "chapter", "position"))
                require(not repo.occupied_author_scene_slots(work, target.branch_id, [slot]),
                        "SCENE_PLACEMENT_CONFLICT", "The source scene's placement is occupied in the target branch")
                changes["placement"] = placement
            draft = target.submit(world, before["revision_ref"], changes, reason,
                                  "branch-scene:" + fingerprint([principal.principal_id, idempotency_key]),
                                  scene_id=scene_id, reviewed_draft_world_ref=before["draft_world_ref"])
            result = {"target_world_ref": world, "source_world_ref": preview["source_world_ref"],
                      "source_revision_ref": incoming["revision_ref"], **draft}
            self.kernel._receipt(repo, principal, world, "BRANCH_SCENE_ADOPT", idempotency_key, request, result)
            repo.outbox("author.branch_scene_adopted", "branch", target.branch_id,
                        {**result, "world_ref": world}, "branch-scene:" + draft["revision_ref"]["artifact_revision_id"])
            return result
