"""Split and merge editorial scene drafts while retaining their source revisions."""

from uuid import UUID, uuid5

from novel_factory.application.kernel import require
from novel_factory.application.scene_annotations import display_annotations, paragraphs_of
from novel_factory.application.tool_catalog import SCENE_TEXT_LIMIT
from novel_factory.domain.canonical import fingerprint


class SceneStructure:
    KIND = "AUTHOR_SCENE_STRUCTURE"

    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.scope = {"work_id": desk.work_id, "branch_id": desk.branch_id}

    def _current(self, repo, source):
        scene = str(UUID(source["scene_id"]))
        pointer = repo.one("author_scene_drafts", {**self.scope, "scene_id": scene})
        require(pointer is not None and pointer["artifact_ref"] == source["revision_ref"],
                "DRAFT_VERSION_CONFLICT", "Review the current source scenes")
        draft = self.desk._artifact(repo, source["revision_ref"], "AUTHOR_SCENE_DRAFT", scene)
        require(draft["fields"].get("scene_text"), "INVALID_ARGUMENT", "A source scene has no prose")
        return {**source, "scene_id": scene, "draft": draft}

    def _key(self, operation_id):
        return {"work_id": self.desk.work_id,
                "selection_kind": f"AUTHOR_SCENE_STRUCTURE:{self.desk.branch_id}:{UUID(operation_id)}"}

    def _plan(self, repo, world_ref, action, first, second=None, split_offset=None, new_placement=None):
        require(self.kernel.head(repo, **self.scope) == world_ref, "HEAD_CONFLICT", "Check the current world version")
        initial = self._current(repo, first)
        original = initial["draft"]["fields"]["scene_text"]
        sources = [initial]
        dependencies = []
        if action == "SPLIT":
            require(second is None and split_offset is not None and new_placement is not None,
                    "INVALID_ARGUMENT", "A split needs a paragraph boundary and a new scene placement")
            cut = int(split_offset)
            require(0 < cut < len(original) and original[cut - 1] == "\n",
                    "INVALID_ARGUMENT", "Split at the start of a new line, preserving the original line break")
            slot = tuple(new_placement[key] for key in ("volume", "chapter", "position"))
            require(not repo.occupied_author_scene_slots(**self.scope, slots=[slot]), "SCENE_PLACEMENT_CONFLICT",
                    "The new scene position is already occupied")
            bodies = [original[:cut], original[cut:]]
        else:
            require(second is not None and split_offset is None and new_placement is None,
                    "INVALID_ARGUMENT", "A merge needs two distinct existing scenes")
            next_scene = self._current(repo, second)
            require(next_scene["scene_id"] != initial["scene_id"], "INVALID_ARGUMENT", "Merge two distinct scenes")
            sources.append(next_scene)
            bodies = [original + "\n\n" + next_scene["draft"]["fields"]["scene_text"]]
            revision = second["revision_ref"]["artifact_revision_id"]
            dependencies = repo.author_draft_dependencies(self.desk.work_id, [revision]).get(revision, [])
            if repo.author_setting_usage_scenes(**self.scope, scene_ids=[next_scene["scene_id"]]):
                dependencies = [*dependencies, "SETTING_USAGE"]
        require(all(body.strip() and len(body) <= SCENE_TEXT_LIMIT for body in bodies), "INVALID_ARGUMENT",
                "Resulting scenes must contain prose and fit within the scene text limit")
        destinations = [paragraphs_of(body) for body in bodies]
        annotations = []
        for source in sources:
            payload = source["draft"]
            paragraphs = paragraphs_of(payload["fields"]["scene_text"])
            for note in display_annotations(payload.get("annotations", []), paragraphs):
                paragraph = note["current_paragraph"]
                matches = [] if paragraph is None else [
                    {"result_index": index, "paragraph": i}
                    for index, output in enumerate(destinations)
                    for i, text in enumerate(output)
                    if text == paragraphs[paragraph]
                ]
                annotations.append({"source_scene_id": source["scene_id"], "annotation_id": note["annotation_id"],
                                    "anchor": note["anchor"], "target": matches[0] if len(matches) == 1 else None,
                                    "status": "LOCATABLE" if len(matches) == 1 else "NEEDS_REBIND"})
        return {"world_ref": world_ref, "action": action, "sources": sources, "result_bodies": bodies,
                "new_placement": new_placement, "annotations": annotations, "dependencies": dependencies}

    def _result(self, plan):
        data = {**plan, "sources": [
            {key: source[key] for key in ("scene_id", "revision_ref")} for source in plan["sources"]
        ]}
        return {**data, "preview_sha256": fingerprint(data)}

    def preview(self, **args):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            return self._result(self._plan(repo, **args))

    def read(self, operation_id):
        with self.kernel.db.uow(write=False) as repo:
            self.desk.authorize(repo)
            pointer = repo.one("selections", self._key(operation_id))
            require(pointer is not None, "VIEW_DENIED", "Scene structure record unavailable")
            return self.kernel.artifact(repo, pointer["artifact_ref"], self.desk.work_id, kind=self.KIND)["payload"]

    def apply(self, preview_sha256, reason, idempotency_key, **args):
        from .world_drafts import WorldDraftService

        world_ref = args["world_ref"]
        key = str(uuid5(UUID(self.desk.branch_id), f"{self.desk.principal.principal_id}:{idempotency_key}"))
        request = {**args, "preview_sha256": preview_sha256, "reason": reason}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.scope, lock="update")
            command = "AUTHOR_SCENE_STRUCTURE"
            prior = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, command, key, request)
            if prior:
                return prior
            plan = self._plan(repo, **args)
            review = self._result(plan)
            require(review["preview_sha256"] == preview_sha256, "STRUCTURE_PREVIEW_CONFLICT", "Refresh this structure preview")
            require(not plan["dependencies"], "SCENE_HAS_DEPENDENCIES", "The source scene is still referenced")
            bound = WorldDraftService(self.kernel.in_transaction(repo), self.desk.principal, **self.scope)
            first = plan["sources"][0]
            bodies = plan["result_bodies"]
            revised = bound.submit(world_ref, first["revision_ref"], {"scene_text": bodies[0]}, reason, f"structure:{key}:0",
                                   scene_id=first["scene_id"], reviewed_draft_world_ref=first["draft"]["world_ref"])
            outputs = [revised]
            if plan["action"] == "SPLIT":
                scene_id = str(uuid5(UUID(key), "split"))
                outputs.append(bound.submit(world_ref, None, {
                    "scene_text": bodies[1], "placement": plan["new_placement"],
                }, reason, f"structure:{key}:1", scene_id=scene_id))
            else:
                second = plan["sources"][1]
                require(repo.remove_current_author_scene(**self.scope, scene_id=second["scene_id"],
                        reference=second["revision_ref"]) == 1, "DRAFT_VERSION_CONFLICT", "The merged source changed")
            result = {"operation_id": key, "world_ref": world_ref, "action": plan["action"],
                      "sources": review["sources"], "outputs": outputs, "annotations": plan["annotations"]}
            ref = self.kernel._blob(result)
            self.kernel._register_artifact(repo, ref, self.desk.work_id, result, self.KIND,
                                           self.desk.principal.principal_id)
            repo.add("selections", {**self._key(key), "epoch": 1, "artifact_ref": ref})
            self.kernel._receipt(repo, self.desk.principal, world_ref, command, key, request, result)
            repo.outbox("author.scene_restructured", "branch", self.desk.branch_id, {
                "world_ref": world_ref, "structure_ref": ref, "operation_id": key, "action": plan["action"],
            }, f"author-structure:{key}")
            return result
