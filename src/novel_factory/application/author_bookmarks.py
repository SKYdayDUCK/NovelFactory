"""Personal bookmarks for precise editorial scene revisions."""

from uuid import UUID, uuid5

from novel_factory.application.kernel import require
from novel_factory.application.scene_annotations import paragraphs_of
from novel_factory.domain.canonical import fingerprint


class AuthorBookmarks:
    KIND = "AUTHOR_SCENE_BOOKMARK"

    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.prefix = f"AUTHOR_BOOKMARK:{desk.branch_id}:{desk.principal.principal_id}:"

    def _key(self, bookmark_id):
        return {"work_id": self.desk.work_id, "selection_kind": self.prefix + str(UUID(bookmark_id))}

    def save(self, scene_id, revision_ref, paragraph=None):
        scene_id = str(UUID(scene_id))
        paragraph = int(paragraph) if paragraph is not None else None
        bookmark_id = str(uuid5(UUID(scene_id), fingerprint([revision_ref, paragraph])))
        key = self._key(bookmark_id)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo)
            repo.one("branches", {"work_id": self.desk.work_id, "branch_id": self.desk.branch_id}, lock="update")
            draft = self.desk._artifact(repo, revision_ref, "AUTHOR_SCENE_DRAFT", scene_id)
            ref = repo.one("selections", key)
            if ref:
                return self.kernel.artifact(repo, ref["artifact_ref"], self.desk.work_id, kind=self.KIND)["payload"]
            excerpt = ""
            if paragraph is not None:
                paragraphs = paragraphs_of(draft["fields"].get("scene_text", ""))
                require(0 <= paragraph < len(paragraphs), "INVALID_ARGUMENT", "This paragraph is outside the draft")
                excerpt = paragraphs[paragraph][:160]
            bookmark = {
                "bookmark_id": bookmark_id, "scene_id": scene_id, "revision_ref": revision_ref,
                "world_ref": draft["world_ref"], "placement": draft["fields"]["placement"],
                "paragraph": paragraph, "excerpt": excerpt,
            }
            reference = self.kernel._blob(bookmark)
            self.kernel._register_artifact(repo, reference, self.desk.work_id, bookmark, self.KIND,
                                           self.desk.principal.principal_id)
            repo.add("selections", {**key, "epoch": 1, "artifact_ref": reference})
            return bookmark

    def list(self, limit=20, after=None):
        with self.kernel.db.uow(write=False) as repo:
            self.desk.authorize(repo)
            after = self._key(after)["selection_kind"] if after else None
            rows = repo.author_private_bookmarks(self.desk.work_id, self.prefix, after, int(limit) + 1)
            items = rows[:int(limit)]
            return {"bookmarks": items, "next_cursor": items[-1]["bookmark_id"] if len(rows) > int(limit) else None}

    def remove(self, bookmark_id):
        with self.kernel.db.uow() as repo:
            self.desk.authorize(repo)
            repo.one("branches", {"work_id": self.desk.work_id, "branch_id": self.desk.branch_id}, lock="update")
            repo.remove_bookmark(**self._key(bookmark_id))
        return {"bookmark_id": str(UUID(bookmark_id)), "status": "REMOVED"}
