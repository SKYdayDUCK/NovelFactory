"""Private branch workspaces, shared by the desktop and the author MCP binding."""

from uuid import UUID

from novel_factory.application.kernel import require
from novel_factory.domain.errors import DomainError


class AuthorWorkspace:
    KIND = "AUTHOR_WORKSPACE_STATE"

    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.key = {"work_id": desk.work_id,
                    "selection_kind": f"{self.KIND}:{desk.branch_id}:{desk.principal.principal_id}"}

    def _current(self, repo):
        pointer = repo.one("selections", self.key)
        if pointer is None:
            return 0, {}
        row = self.kernel.artifact(repo, pointer["artifact_ref"], self.desk.work_id, kind=self.KIND)
        return pointer["epoch"], row["payload"]

    def _check_location(self, location):
        if not location:
            return
        world = location["world_ref"]
        require((world["work_id"], world["branch_id"]) == (self.desk.work_id, self.desk.branch_id),
                "VIEW_DENIED", "Workspace location is outside this branch")
        with self.kernel.db.uow(write=False) as repo:
            grant = self.desk.authorize(repo)
            require({"WORLD", "BELIEF"}.intersection(grant["planes"]),
                    "VIEW_DENIED", "Workspace world revision unavailable")
            require(repo.author_world_revision_exists(world),
                    "VIEW_DENIED", "Workspace world revision unavailable")
        if selection := location.get("selection"):
            self.desk.atlas_event(world_ref=world, **selection, limit=1)
        if entity := location.get("entity_id"):
            self.desk.atlas_entity(world_ref=world, entity_id=entity, limit=1)

    def _visible(self, epoch, state):
        try:
            self._check_location(state.get("location"))
        except DomainError as error:
            if error.code != "VIEW_DENIED":
                raise
            return {"epoch": epoch, "state": {**state, "location": None}, "location_unavailable": True}
        return {"epoch": epoch, "state": state, "location_unavailable": False}

    def read(self):
        with self.kernel.db.uow(write=False) as repo:
            self.desk.authorize(repo)
            epoch, state = self._current(repo)
        return self._visible(epoch, state)

    def save(self, patch, expected_epoch):
        def normalize_ids(value):
            if isinstance(value, dict):
                return {key: normalize_ids(item) for key, item in value.items()}
            return str(UUID(value))

        if location := patch.get("location"):
            location = normalize_ids(location)
            self._check_location(location)
            patch = {**patch, "location": location}
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            self.desk.authorize(repo)
            repo.one("branches", {"work_id": self.desk.work_id, "branch_id": self.desk.branch_id}, lock="update")
            epoch, current = self._current(repo)
            state = {**current, **patch}
            if "panels" in patch:
                state["panels"] = {**current.get("panels", {}), **patch["panels"]}
                state["panels"] = {name: panel for name, panel in state["panels"].items() if panel is not None}
                require(sum(panel["state"] == "fullscreen" for panel in state["panels"].values()) <= 1,
                        "INVALID_ARGUMENT", "Only one workspace panel can be fullscreen")
            if state != current:
                require(epoch == expected_epoch, "STALE_VERSION", "Read the current workspace before changing it")
                ref = self.kernel._blob(state)
                self.kernel._register_artifact(repo, ref, self.desk.work_id, state, self.KIND,
                                               self.desk.principal.principal_id)
                if epoch:
                    repo.change("selections", self.key, {"epoch": epoch + 1, "artifact_ref": ref})
                else:
                    repo.add("selections", {**self.key, "epoch": 1, "artifact_ref": ref})
                epoch += 1
        if "location" in patch:
            return {"epoch": epoch, "state": state, "location_unavailable": False}
        return self._visible(epoch, state)
