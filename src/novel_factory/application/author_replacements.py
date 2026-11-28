"""Exact, versioned replacements across a bounded group of scene drafts."""

from uuid import UUID, uuid5

from novel_factory.application.kernel import require
from novel_factory.application.tool_catalog import SCENE_TEXT_LIMIT
from novel_factory.domain.canonical import fingerprint


class AuthorReplacements:
    KIND = "AUTHOR_REPLACEMENT_BATCH"
    LIMIT = 20

    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.scope = {"work_id": desk.work_id, "branch_id": desk.branch_id}

    def _world(self, repo, world_ref):
        require(self.kernel.head(repo, **self.scope) == world_ref,
                "HEAD_CONFLICT", "Review this batch at the current world version")

    def _key(self, batch_id):
        return {"work_id": self.desk.work_id,
                "selection_kind": f"AUTHOR_REPLACEMENT:{self.desk.branch_id}:{UUID(batch_id)}"}

    def _preview(self, repo, world_ref, find, replace, volume=None, chapter=None, scene_ids=None):
        self._world(repo, world_ref)
        require(find != replace, "INVALID_ARGUMENT", "Replacement is identical to the source")
        rows = repo.author_replacement_targets(**self.scope, needle=find, volume=volume, chapter=chapter,
                                               scene_ids=scene_ids, limit=self.LIMIT + 1)
        items = []
        for row in rows[:self.LIMIT]:
            original = row["fields"]["scene_text"]
            occurrences = original.count(find)
            valid = 0 < len(original) + occurrences * (len(replace) - len(find)) <= SCENE_TEXT_LIMIT
            start = original.index(find)
            lower, upper = max(0, start - 28), min(len(original), start + len(find) + 36)
            excerpt = original[lower:upper]
            items.append({
                "scene_id": row["scene_id"], "prior_ref": row["artifact_ref"], "draft_world_ref": row["world_ref"],
                "title": row["title"], "occurrences": occurrences,
                "before": excerpt[:240], "after": excerpt.replace(find, replace)[:240] if valid else "",
                "valid": valid,
            })
        plan = {"world_ref": world_ref, "items": items, "has_more": len(rows) > self.LIMIT}
        return {**plan, "preview_sha256": fingerprint({"plan": plan, "find": find, "replace": replace})}

    def preview(self, **args):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            return self._preview(repo, **args)

    def apply(self, preview_sha256, reason, idempotency_key, **args):
        from .world_drafts import WorldDraftService

        world_ref = args["world_ref"]
        request = {**args, "preview_sha256": preview_sha256, "reason": reason}
        namespace = f"{self.desk.principal.principal_id}:{idempotency_key}"
        batch_id = str(uuid5(UUID(self.desk.branch_id), namespace))
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.scope, lock="update")
            command = "AUTHOR_REPLACEMENT_APPLY"
            prior = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, command, batch_id, request)
            if prior:
                return prior
            preview = self._preview(repo, **args)
            require(preview["preview_sha256"] == preview_sha256, "REPLACEMENT_PREVIEW_CONFLICT", "Refresh this replacement preview")
            require(preview["items"] and not preview["has_more"] and all(item["valid"] for item in preview["items"]),
                    "INVALID_ARGUMENT", "Select at most twenty valid replacements")
            bound = WorldDraftService(self.kernel.in_transaction(repo), self.desk.principal, **self.scope)
            changed = []
            for item in preview["items"]:
                scene_id = item["scene_id"]
                output = bound.submit(world_ref, item["prior_ref"], {"scene_text_replacement": {
                    "find": args["find"], "replace": args["replace"], "occurrences": item["occurrences"],
                }}, reason, f"replacement:{batch_id}:{scene_id}",
                    reviewed_draft_world_ref=item["draft_world_ref"], scene_id=scene_id)
                changed.append({"scene_id": scene_id, "title": item["title"], "prior_ref": item["prior_ref"],
                                "revision_ref": output["revision_ref"]})
            result = {"batch_id": batch_id, "world_ref": world_ref, "items": changed}
            artifact = self.kernel._blob(result)
            self.kernel._register_artifact(repo, artifact, self.desk.work_id, result, self.KIND,
                                           self.desk.principal.principal_id)
            repo.add("selections", {**self._key(batch_id), "artifact_ref": artifact, "epoch": 1})
            self.kernel._receipt(repo, self.desk.principal, world_ref, command, batch_id, request, result)
            self._log(repo, "applied", result)
            return result

    def _log(self, repo, action, result):
        batch_id = result["batch_id"]
        repo.outbox(f"author.replacement_{action}", "branch", self.desk.branch_id, {
            "world_ref": result["world_ref"], "batch_id": batch_id, "scene_count": len(result["items"]),
        }, f"author-replacement:{batch_id}:{action}")

    def undo(self, batch_id, world_ref, reason):
        from .world_drafts import WorldDraftService

        batch_id = str(UUID(batch_id))
        key = self._key(batch_id)
        request = {"batch_id": batch_id, "world_ref": world_ref, "reason": reason}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.scope, lock="update")
            command = "AUTHOR_REPLACEMENT_UNDO"
            prior = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, command, batch_id, request)
            if prior:
                return prior
            source = repo.one("selections", key)
            require(source is not None, "VIEW_DENIED", "Replacement batch unavailable")
            require(source["epoch"] == 1, "REPLACEMENT_ALREADY_UNDONE", "This replacement was already undone")
            self._world(repo, world_ref)
            batch = self.kernel.artifact(repo, source["artifact_ref"], self.desk.work_id, kind=self.KIND)["payload"]
            bound = WorldDraftService(self.kernel.in_transaction(repo), self.desk.principal, **self.scope)
            restored = []
            for item in batch["items"]:
                scene = item["scene_id"]
                original = self.desk._artifact(repo, item["prior_ref"], "AUTHOR_SCENE_DRAFT", scene)
                receipt = bound.submit(world_ref, item["revision_ref"], {"scene_text": original["fields"]["scene_text"]},
                                       reason, f"replace-undo:{batch_id}:{scene}",
                                       reviewed_draft_world_ref=batch["world_ref"], scene_id=scene)
                restored.append({"scene_id": scene, "revision_ref": receipt["revision_ref"]})
            result = {"batch_id": batch_id, "world_ref": world_ref, "items": restored}
            repo.change("selections", key, {"epoch": 2})
            self.kernel._receipt(repo, self.desk.principal, world_ref, command, batch_id, request, result)
            self._log(repo, "undone", result)
            return result
