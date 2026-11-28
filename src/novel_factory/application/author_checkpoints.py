"""Private scene recovery copies, pinned to the original editorial baseline."""

from uuid import UUID, uuid5

from novel_factory.application.kernel import require
from novel_factory.domain.canonical import fingerprint


class AuthorCheckpoints:
    KIND = "AUTHOR_SCENE_CHECKPOINT"

    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel

    def _prefix(self, scene_id):
        return f"AUTHOR_CHECKPOINT:{self.desk.branch_id}:{self.desk.principal.principal_id}:{UUID(scene_id)}:"

    def _key(self, scene_id, checkpoint_id):
        return {"work_id": self.desk.work_id, "selection_kind": self._prefix(scene_id) + str(UUID(checkpoint_id))}

    def save(self, scene_id, base_ref, world_ref, body, note, reason, cursor=None):
        scene_id = str(UUID(scene_id))
        content = {"scene_id": scene_id, "base_ref": base_ref, "world_ref": world_ref,
                   "body": body, "note": note, "reason": reason}
        if cursor is not None:
            content["cursor"] = {name: int(value) for name, value in cursor.items()}
        checkpoint_id = str(uuid5(UUID(scene_id), fingerprint(content)))
        key = self._key(scene_id, checkpoint_id)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo, "ARTIFACT_WRITE")
            scope = {"work_id": self.desk.work_id, "branch_id": self.desk.branch_id}
            require(all(world_ref[field] == value for field, value in scope.items()),
                    "VIEW_DENIED", "The recovery copy belongs to a different branch")
            require(repo.author_world_revision_exists(world_ref), "VIEW_DENIED", "World version unavailable")
            self.desk._artifact(repo, base_ref, "AUTHOR_SCENE_DRAFT", scene_id)
            repo.one("branches", scope, lock="update")
            found = repo.one("selections", key)
            if not found:
                payload = {**content, "checkpoint_id": checkpoint_id}
                ref = self.kernel._blob(payload)
                self.kernel._register_artifact(repo, ref, self.desk.work_id, payload, self.KIND,
                                               self.desk.principal.principal_id)
                repo.add("selections", {**key, "epoch": 1, "artifact_ref": ref})
        return {"checkpoint_id": checkpoint_id, "scene_id": scene_id}

    def read(self, scene_id, checkpoint_id):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.desk.authorize(repo)
            pointer = repo.one("selections", self._key(scene_id, checkpoint_id))
            require(pointer is not None, "VIEW_DENIED", "Recovery copy unavailable")
            return self.kernel.artifact(repo, pointer["artifact_ref"], self.desk.work_id, kind=self.KIND)["payload"]

    def list(self, scene_id, limit=12):
        with self.kernel.db.uow(write=False) as repo:
            self.desk.authorize(repo)
            return {"checkpoints": repo.author_checkpoints(self.desk.work_id, self._prefix(scene_id), int(limit))}
