"""Preview manuscript slices, then commit approved slices in resumable chunks."""

from hashlib import sha256
from uuid import UUID, uuid5

from novel_factory.application.kernel import require
from novel_factory.application.tool_catalog import SCENE_TEXT_LIMIT, TITLE_LIMIT
from novel_factory.domain.canonical import fingerprint
from novel_factory.domain.errors import DomainError
from novel_factory.domain.manuscript_import import split_manuscript


def _slot(entry):
    return entry["volume"], entry["chapter"], entry["position"]


class AuthorImport:
    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.scope = {"work_id": desk.work_id, "branch_id": desk.branch_id}

    def _world(self, repo, world_ref):
        require(all(world_ref[key] == value for key, value in self.scope.items()),
                "VIEW_DENIED", "The manuscript belongs to a different branch")
        require(self.kernel.head(repo, **self.scope) == world_ref,
                "HEAD_CONFLICT", "Refresh the world before importing a manuscript")

    def _key(self, batch_id):
        return {"work_id": self.desk.work_id,
                "selection_kind": f"AUTHOR_IMPORT:{self.desk.branch_id}:{UUID(batch_id)}"}

    def _batch(self, repo, batch_id):
        pointer = repo.one("selections", self._key(batch_id))
        require(pointer is not None, "VIEW_DENIED", "Manuscript import unavailable")
        record = self.kernel.artifact(repo, pointer["artifact_ref"], self.desk.work_id,
                                      kind="AUTHOR_IMPORT_CHECKPOINT")["payload"]
        return pointer, record

    def _store(self, repo, payload, kind):
        reference = self.kernel._blob(payload)
        self.kernel._register_artifact(repo, reference, self.desk.work_id, payload, kind,
                                       self.desk.principal.principal_id)
        return reference

    def _plan(self, world_ref, source, start_volume, start_chapter, placements):
        try:
            source_hash = sha256(source.encode("utf-8")).hexdigest()
        except UnicodeEncodeError:
            raise DomainError("INVALID_ARGUMENT", "Manuscript source must be valid Unicode") from None
        entries = split_manuscript(source, int(start_volume), int(start_chapter))
        changes = {}
        for change in placements:
            index = int(change["index"])
            require(index < len(entries) and index not in changes,
                    "INVALID_ARGUMENT", "An edited scene index is missing or repeated")
            changes[index] = {key: int(value) if key != "title" else value
                              for key, value in change.items() if key != "index"}
        entries = [{**entry, **changes.get(index, {})} for index, entry in enumerate(entries)]
        slots = {_slot(entry) for entry in entries}
        require(len(slots) == len(entries), "INVALID_ARGUMENT", "Import places multiple scenes in one slot")
        return {"world_ref": world_ref, "source_sha256": source_hash,
                "entries": entries}

    def _problems(self, repo, plan):
        problems = []
        occupied = repo.occupied_author_scene_slots(**self.scope, slots=[_slot(entry) for entry in plan["entries"]])
        for index, entry in enumerate(plan["entries"]):
            if _slot(entry) in occupied:
                problems.append({"index": index, "code": "PLACEMENT_OCCUPIED"})
            if entry["end"] - entry["start"] > SCENE_TEXT_LIMIT:
                problems.append({"index": index, "code": "SCENE_TOO_LONG"})
            if not entry["title"].strip() or len(entry["title"]) > TITLE_LIMIT:
                problems.append({"index": index, "code": "INVALID_TITLE"})
        return problems

    def preview(self, world_ref, source, start_volume=1, start_chapter=1, placements=()):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            self._world(repo, world_ref)
            plan = self._plan(world_ref, source, start_volume, start_chapter, placements)
            problems = self._problems(repo, plan)
        return {**plan, "preview_sha256": fingerprint(plan), "problems": problems}

    def stage(self, world_ref, source, preview_sha256, start_volume=1, start_chapter=1, placements=()):
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            require(all(world_ref[key] == value for key, value in self.scope.items()),
                    "VIEW_DENIED", "The manuscript belongs to a different branch")
            repo.one("branches", self.scope, lock="update")
            plan = self._plan(world_ref, source, start_volume, start_chapter, placements)
            require(fingerprint(plan) == preview_sha256, "IMPORT_PREVIEW_CONFLICT",
                    "Preview the exact source and placements before staging")
            batch_id = str(uuid5(UUID(self.desk.branch_id), preview_sha256))
            key = self._key(batch_id)
            pointer = repo.one("selections", key)
            if pointer:
                return self._summary(self._batch(repo, batch_id)[1])
            self._world(repo, world_ref)
            problems = self._problems(repo, plan)
            require(not problems, "IMPORT_PREVIEW_CONFLICT", "Resolve the manuscript preview findings first")
            manifest = self._store(repo, {**plan, "source": source, "batch_id": batch_id}, "AUTHOR_IMPORT_MANIFEST")
            state = {"batch_id": batch_id, "world_ref": world_ref, "manifest_ref": manifest,
                     "source_sha256": plan["source_sha256"], "total": len(plan["entries"]), "next_index": 0,
                     "created": [], "withdrawn": False}
            repo.add("selections", {**key, "epoch": 1,
                                    "artifact_ref": self._store(repo, state, "AUTHOR_IMPORT_CHECKPOINT")})
            self._log(repo, "staged", state)
            return self._summary(state)

    @staticmethod
    def _summary(state):
        return {**{key: state[key] for key in ("batch_id", "world_ref", "source_sha256", "total", "next_index")},
                "withdrawn": state.get("withdrawn", False)}

    def _log(self, repo, action, state):
        repo.outbox(f"author.import_{action}", "branch", self.desk.branch_id,
                    self._summary(state), f"author-import:{state['batch_id']}:{action}:"
                    f"{state['next_index']}:{state['world_ref']['world_revision_id']}")

    def _advance(self, repo, pointer, state):
        repo.change("selections", self._key(state["batch_id"]), {
            "epoch": pointer["epoch"] + 1,
            "artifact_ref": self._store(repo, state, "AUTHOR_IMPORT_CHECKPOINT"),
        })

    def status(self, batch_id, entry_index=None):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            _, state = self._batch(repo, batch_id)
            info = self._summary(state)
            if entry_index is not None:
                entry_index = int(entry_index)
                require(entry_index < state["total"], "INVALID_ARGUMENT", "The scene index is outside this import")
                manifest = self.kernel.artifact(repo, state["manifest_ref"], self.desk.work_id,
                                               kind="AUTHOR_IMPORT_MANIFEST")["payload"]
                entry = manifest["entries"][entry_index]
                info["source_excerpt"] = {**entry, "text": manifest["source"][entry["start"]:entry["end"]]}
            return info

    def _withdraw_plan(self, repo, pointer, state):
        created = state.get("created", [])
        require(len(created) == state["next_index"], "IMPORT_WITHDRAW_UNAVAILABLE",
                "Imported revisions must be known before withdrawing")
        by_scene = {row["scene_id"]: row["artifact_ref"] for row in repo.many("author_scene_drafts", {
            **self.scope, "scene_id": [entry["scene_id"] for entry in created],
        })}
        dependencies = repo.author_draft_dependencies(
            self.desk.work_id, [entry["revision_ref"]["artifact_revision_id"] for entry in created],
        )
        setting_scenes = repo.author_setting_usage_scenes(**self.scope, scene_ids=by_scene)
        rows = []
        for item in created:
            active = by_scene.get(item["scene_id"])
            links = dependencies.get(item["revision_ref"]["artifact_revision_id"], [])
            if item["scene_id"] in setting_scenes:
                links = [*links, "SETTING_USAGE"]
            status = ("MISSING" if active is None else "EDITED" if active != item["revision_ref"]
                      else "REFERENCED" if links else "READY")
            rows.append({**item, "current_ref": active, "dependencies": links, "status": status})
        return {"checkpoint_ref": pointer["artifact_ref"], "items": rows}

    def withdraw_preview(self, batch_id):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            pointer, state = self._batch(repo, batch_id)
            require(not state.get("withdrawn"), "IMPORT_WITHDRAW_UNAVAILABLE", "Import was already withdrawn")
            plan = self._withdraw_plan(repo, pointer, state)
            return {**plan, "preview_sha256": fingerprint(plan)}

    def withdraw(self, batch_id, preview_sha256):
        batch_id = str(UUID(batch_id))
        request = {"batch_id": batch_id, "preview_sha256": preview_sha256}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.scope, lock="update")
            pointer, state = self._batch(repo, batch_id)
            command = "AUTHOR_IMPORT_WITHDRAW"
            prior = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, command, batch_id, request)
            if prior:
                return prior
            require(not state.get("withdrawn"), "IMPORT_WITHDRAW_UNAVAILABLE", "Import was already withdrawn")
            plan = self._withdraw_plan(repo, pointer, state)
            require(fingerprint(plan) == preview_sha256, "IMPORT_PREVIEW_CONFLICT", "Refresh the withdrawal preview")
            for item in plan["items"]:
                if item["status"] == "READY":
                    require(repo.remove_current_author_scene(**self.scope, scene_id=item["scene_id"],
                            reference=item["revision_ref"]) == 1,
                            "IMPORT_PREVIEW_CONFLICT", "A scene changed after withdrawal preview")
            state["withdrawn"] = True
            self._advance(repo, pointer, state)
            result = {**self._summary(state), "items": plan["items"]}
            self.kernel._receipt(repo, self.desk.principal, state["world_ref"], command, batch_id, request, result)
            self._log(repo, "withdrawn", state)
            return result

    def rebase(self, batch_id, expected_index, prior_world_ref, world_ref):
        batch_id, expected_index = str(UUID(batch_id)), int(expected_index)
        key = f"{batch_id}:{expected_index}:{world_ref['world_revision_id']}"
        request = {"batch_id": batch_id, "expected_index": expected_index,
                   "prior_world_ref": prior_world_ref, "world_ref": world_ref}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.scope, lock="update")
            pointer, state = self._batch(repo, batch_id)
            command = "AUTHOR_IMPORT_REBASE"
            old = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, command, key, request)
            if old:
                return old
            require(not state.get("withdrawn"), "IMPORT_WITHDRAW_UNAVAILABLE", "Import was already withdrawn")
            require(state["next_index"] == expected_index and state["world_ref"] == prior_world_ref,
                    "IMPORT_CHECKPOINT_CONFLICT", "Refresh the import checkpoint")
            require(expected_index < state["total"] and world_ref != prior_world_ref,
                    "INVALID_ARGUMENT", "Rebasing requires remaining scenes and a new world")
            self._world(repo, world_ref)
            state["world_ref"] = world_ref
            self._advance(repo, pointer, state)
            result = self._summary(state)
            self.kernel._receipt(repo, self.desk.principal, world_ref, command, key, request, result)
            self._log(repo, "rebased", state)
            return result

    def apply(self, batch_id, expected_index, world_ref, limit=8):
        from .world_drafts import WorldDraftService

        batch_id, expected_index, limit = str(UUID(batch_id)), int(expected_index), int(limit)
        request = {"batch_id": batch_id, "expected_index": expected_index, "world_ref": world_ref, "limit": limit}
        key = f"manuscript:{batch_id}:{expected_index}"
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            repo.one("branches", self.scope, lock="update")
            pointer, state = self._batch(repo, batch_id)
            old = self.kernel._prior(repo, self.desk.principal, self.desk.work_id, "AUTHOR_IMPORT_APPLY", key, request)
            if old:
                return old
            require(not state.get("withdrawn"), "IMPORT_WITHDRAW_UNAVAILABLE", "Import was already withdrawn")
            require(expected_index == state["next_index"] and world_ref == state["world_ref"],
                    "IMPORT_CHECKPOINT_CONFLICT", "Refresh the import checkpoint")
            if expected_index == state["total"]:
                return self._summary(state)
            self._world(repo, state["world_ref"])
            manifest = self.kernel.artifact(repo, state["manifest_ref"], self.desk.work_id,
                                           kind="AUTHOR_IMPORT_MANIFEST")["payload"]
            bound = WorldDraftService(self.kernel.in_transaction(repo), self.desk.principal, **self.scope)
            end = min(state["total"], expected_index + limit)
            entries = manifest["entries"][expected_index:end]
            occupied = repo.occupied_author_scene_slots(**self.scope, slots=[_slot(entry) for entry in entries])
            require(not occupied, "IMPORT_PLACEMENT_CONFLICT", "An author filled a planned scene position")
            for index, entry in enumerate(entries, expected_index):
                placement = {field: entry[field] for field in ("volume", "chapter", "position", "title")}
                scene_id = str(uuid5(UUID(batch_id), str(index)))
                created = bound.submit(state["world_ref"], None, {
                    "placement": placement, "scene_text": manifest["source"][entry["start"]:entry["end"]],
                }, "从已确认的旧稿批次导入", f"{key}:{index}", scene_id=scene_id,
                    _import_source={"batch_id": batch_id, "entry_index": index, "source_sha256": state["source_sha256"],
                                    "start": entry["start"], "end": entry["end"]})
                state.setdefault("created", []).append({"scene_id": scene_id, "title": placement["title"],
                                                        "revision_ref": created["revision_ref"]})
            state["next_index"] = end
            self._advance(repo, pointer, state)
            result = self._summary(state)
            self.kernel._receipt(repo, self.desk.principal, state["world_ref"],
                                 "AUTHOR_IMPORT_APPLY", key, request, result)
            self._log(repo, "applied", state)
            return result
