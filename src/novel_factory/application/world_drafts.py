"""Branch-local working copy for an agent author and a human editor."""

from datetime import datetime
from uuid import UUID

from novel_factory.application.audit_log import LogService
from novel_factory.application.author_atlas import AuthorAtlas
from novel_factory.application.author_bookmarks import AuthorBookmarks
from novel_factory.application.author_checkpoints import AuthorCheckpoints
from novel_factory.application.author_genres import AuthorGenres
from novel_factory.application.author_import import AuthorImport
from novel_factory.application.author_publication import AuthorPublication
from novel_factory.application.author_replacements import AuthorReplacements
from novel_factory.application.author_workspace import AuthorWorkspace
from novel_factory.application.author_search import search_drafts
from novel_factory.application.continuity_history import ContinuityHistory
from novel_factory.application.import_extractions import ImportExtractions
from novel_factory.application.kernel import require
from novel_factory.application.planning import can_read_plan_evidence, require_plan_evidence_planes
from novel_factory.application.queries import WorldQueryService
from novel_factory.application.release import _payload
from novel_factory.application.scene_annotations import (
    apply_annotation,
    display_annotations,
    paragraphs_of,
)
from novel_factory.application.scene_structure import SceneStructure
from novel_factory.application.story_history import (
    CONTINUITY_EVIDENCE, MANUSCRIPT_TOPICS, TOPICS, can_read_evidence, entry, evidence_kind,
)
from novel_factory.application.tool_catalog import AUTHOR_DRAFT_OPERATIONS, LIBRARY_OPERATIONS, SCENE_TEXT_LIMIT, _VALIDATORS
from novel_factory.domain.canonical import MAX_SAFE_INTEGER
from novel_factory.domain.errors import DomainError

# Untagged editorial prose can reveal the ending even when the world head is at tick zero.
FULL_STORY = {"tick": MAX_SAFE_INTEGER, "phase": 2147483647}
_UNSPECIFIED = object()


def allows_editorial_branch(grant, branch_id):
    return (
        grant["role_id"] in {"author_agent", "human_editor"}
        and grant["branch_ids"] == [branch_id]
        and "PLAN" in grant["planes"]
        and "READ" in grant["capabilities"]
        and grant["max_story_time"] == FULL_STORY
    )


class WorldDraftService:
    def __init__(self, kernel, principal, work_id, branch_id, *, history_works=()):
        self.kernel = kernel
        self.principal = principal
        self.work_id = work_id
        self.branch_id = branch_id
        self.history_scopes = {(item.work_id, item.branch_id): item.principal for item in history_works
                               if item.work_id == work_id and item.branch_id != branch_id}

    def _slot(self, scene_id):
        if scene_id is None:
            return (
                "selections",
                {
                    "work_id": self.work_id,
                    "selection_kind": "AUTHOR_WORLD_DRAFT:" + self.branch_id,
                },
                "AUTHOR_WORLD_DRAFT",
            )
        return (
            "author_scene_drafts",
            {
                "work_id": self.work_id,
                "branch_id": self.branch_id,
                "scene_id": scene_id,
            },
            "AUTHOR_SCENE_DRAFT",
        )

    def _artifact(self, repo, ref, kind, scene_id):
        row = repo.one("artifacts", {**ref, "work_id": self.work_id, "kind": kind})
        require(row is not None, "VIEW_DENIED", "Draft unavailable")
        payload = row["payload"]
        require(
            payload["world_ref"]["branch_id"] == self.branch_id
            and payload.get("scene_id") == scene_id,
            "VIEW_DENIED",
            "Draft unavailable",
        )
        return payload

    def _world_draft_ref(self, repo):
        table, slot, _ = self._slot(None)
        pointer = repo.one(table, slot)
        return pointer["artifact_ref"] if pointer else None

    def authorize(self, repo, capability="READ", *, allow_replay=False):
        grant = self.kernel.authorize(
            repo, self.principal, self.work_id, capability, self.branch_id
        )
        require(
            allows_editorial_branch(grant, self.branch_id),
            "VIEW_DENIED",
            "A branch-bound editorial grant is required",
        )
        if capability == "ARTIFACT_WRITE" and not allow_replay:
            branch = repo.one("branches", {"work_id": self.work_id, "branch_id": self.branch_id}, lock="update")
            self.require_editable(branch)
        return grant

    @staticmethod
    def require_editable(branch):
        require(branch and not branch["author_archived"], "BRANCH_ARCHIVED", "Open the archived branch before editing")

    def _can_submit(self, repo, grant):
        return "ARTIFACT_WRITE" in grant["capabilities"] and not repo.one(
            "branches", {"work_id": self.work_id, "branch_id": self.branch_id}
        )["author_archived"]

    def list_scenes(self, cursor=None, limit=50):
        args = {"limit": limit}
        if cursor is not None:
            args["cursor"] = cursor
        require(
            _VALIDATORS["nf_scene_draft_list"].is_valid(args),
            "INVALID_ARGUMENT",
            "Invalid scene page",
        )
        limit = int(limit)
        with self.kernel.db.uow(write=False) as repo:
            grant = self.authorize(repo)
            scenes = repo.author_scene_page(self.work_id, self.branch_id, cursor, limit + 1)
            more = len(scenes) > limit
            page = scenes[:limit]
            return {
                "scenes": page,
                "next_cursor": {
                    field: page[-1][field]
                    for field in ("volume", "chapter", "position", "scene_id")
                }
                if more
                else None,
                "can_submit": self._can_submit(repo, grant),
            }

    def activity(self):
        with self.kernel.db.uow(write=False) as repo:
            self.authorize(repo)
            return {
                "entries": LogService.author_activity(repo, self.work_id, self.branch_id,
                                                      [*AUTHOR_DRAFT_OPERATIONS, *LIBRARY_OPERATIONS])
            }

    def workflow(self):
        from novel_factory.application.author_workflow import author_workflow_status
        return author_workflow_status(self)

    def genre_read(self, **args):
        return AuthorGenres(self).read(**args)

    def genre_preview(self, **args):
        return AuthorGenres(self).preview(**args)

    def genre_apply(self, **args):
        return AuthorGenres(self).apply(**args)

    def _history_grants(self, repo, sources):
        scopes = {scope: self.history_scopes[scope] for scope in sources & self.history_scopes.keys()}
        if not scopes:
            return {}
        return {(grant["work_id"], grant["branch_id"]): grant for grant in repo.library_grants(scopes)
                if allows_editorial_branch(grant, grant["branch_id"])}

    def _lineage_history(self, repo, scope):
        if scope is None or not self.history_scopes:
            return {}, {}
        cuts = repo.prior_canon_history_cuts(self.work_id, self.branch_id)
        grants = self._history_grants(repo, {(self.work_id, branch) for branch in cuts})
        return {branch: cuts[branch] for _, branch in grants}, grants

    def _history_evidence_grants(self, repo, rows):
        sources = set()
        for event in rows:
            payload = event["payload"]
            worlds = [source["world_ref"] for source in payload.get("historical_sources", ())]
            if event["topic"] == "author.branch_scene_adopted":
                worlds.append(payload["source_world_ref"])
            sources.update((world["work_id"], world["branch_id"]) for world in worlds)
        return self._history_grants(repo, sources)

    @staticmethod
    def _restricted_history_grant(grant, source):
        if source is None:
            return grant
        return {**grant, "planes": set(grant["planes"]) & set(source["planes"]),
                "capabilities": set(grant["capabilities"]) & set(source["capabilities"]),
                "actor_id": grant["actor_id"] or source["actor_id"]}

    def _history_entry_grant(self, grant, history, payload):
        return self._restricted_history_grant(
            grant, history.get((self.work_id, payload["world_ref"]["branch_id"]))
        )

    def _history_entries(self, repo, page, grant, lineage):
        continuity = ContinuityHistory(self.kernel, repo, self.work_id)
        scoped_page = []
        for row in page:
            payload = row["payload"]
            kind = CONTINUITY_EVIDENCE.get(row["topic"])
            if kind and can_read_evidence(kind, self._history_entry_grant(grant, lineage, payload)):
                sources = continuity.sources(row, self.branch_id)
                row = {**row, "payload": {**payload, "historical_sources": sources}}
            scoped_page.append(row)
        page = scoped_page
        historical = self._history_evidence_grants(repo, page)
        entries, restricted_plans = [], []
        for row in page:
            payload = row["payload"]
            event_grant = self._history_entry_grant(grant, lineage, payload)
            item = entry(row, event_grant, historical)
            if item["world_ref"]["branch_id"] != self.branch_id:
                item["historical_canon"] = True
            if (item.get("can_read_evidence") and evidence_kind(row["topic"], payload) == "PLAN_REVISION"
                    and (event_grant["actor_id"] is not None
                         or not {"WORLD", "BELIEF"} <= set(event_grant["planes"]))):
                restricted_plans.append((item, event_grant))
            entries.append(item)
        if restricted_plans:
            plan_ids = [item["revision_ref"]["artifact_revision_id"] for item, _ in restricted_plans]
            plans = {plan["artifact_revision_id"]: plan["payload"]
                     for plan in repo.many("artifacts", {"work_id": self.work_id, "kind": "PLAN_REVISION",
                                                        "artifact_revision_id": plan_ids})}
            for item, event_grant in restricted_plans:
                plan = plans.get(item["revision_ref"]["artifact_revision_id"])
                if plan is None or not can_read_plan_evidence(event_grant, plan):
                    del item["can_read_evidence"]
        return entries

    def history(self, cursor=None, limit=50, section=None, topic=None, scope=None):
        args = {"limit": limit, **{key: value for key, value in
                                 (("cursor", cursor), ("section", section), ("topic", topic), ("scope", scope))
                                 if value is not None}}
        require(
            _VALIDATORS["nf_world_draft_history"].is_valid(args),
            "INVALID_ARGUMENT",
            "Invalid story history page",
        )
        limit = int(limit)
        position = None
        if cursor is not None:
            try:
                created_at = datetime.fromisoformat(cursor["created_at"].upper())
            except ValueError:
                raise DomainError("INVALID_ARGUMENT", "Invalid history cursor timestamp") from None
            require(
                created_at.tzinfo is not None,
                "INVALID_ARGUMENT",
                "History cursor requires a timezone",
            )
            position = {"created_at": created_at, "outbox_id": cursor["event_id"]}
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            grant = self.authorize(repo)
            cuts, lineage = self._lineage_history(repo, scope)
            topics = MANUSCRIPT_TOPICS if section else TOPICS
            rows = repo.author_history_page(
                self.work_id, self.branch_id, [key for key in topics if topic is None or key == topic],
                position, limit + 1, scene_drafts_only=section == "MANUSCRIPT", prior_cuts=cuts,
            )
            entries = self._history_entries(repo, rows[:limit], grant, lineage)
            next_cursor = (
                {key: entries[-1][key] for key in ("created_at", "event_id")}
                if len(rows) > limit
                else None
            )
            return {"entries": entries, "next_cursor": next_cursor}

    def evidence(self, event_id, scene_index=None, offset=None, limit=None, view=None, scope=None):
        from novel_factory.application.author_manuscripts import (
            MANUSCRIPT_EVIDENCE_KINDS, read_manuscript_evidence,
        )
        page = {key: value for key, value in {"scene_index": scene_index, "offset": offset, "limit": limit, "view": view}.items()
                if value is not None}
        require(
            _VALIDATORS["nf_world_draft_evidence"].is_valid(
                {"event_id": event_id, **page, **({"scope": scope} if scope is not None else {})}
            ),
            "INVALID_ARGUMENT",
            "Invalid history event",
        )
        with self.kernel.objects.lock(), self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            grant = self.authorize(repo)
            cuts, lineage = self._lineage_history(repo, scope)
            event = repo.author_history_event(self.work_id, self.branch_id, event_id, prior_cuts=cuts)
            require(event is not None, "VIEW_DENIED", "History evidence unavailable")
            payload = event["payload"]
            grant = self._history_entry_grant(grant, lineage, payload)
            kind = evidence_kind(event["topic"], payload)
            if event["topic"] in CONTINUITY_EVIDENCE:
                require(can_read_evidence(kind, grant), "VIEW_DENIED", "History evidence unavailable")
                continuity = ContinuityHistory(self.kernel, repo, self.work_id, verify=True)
                subject = continuity.subject(event)
                payload = {**payload, "historical_sources": continuity.sources(event, self.branch_id, subject)}
                event = {**event, "payload": payload}
                historical = self._history_evidence_grants(repo, (event,))
                require(can_read_evidence(kind, grant, payload, historical),
                        "VIEW_DENIED", "History evidence unavailable")
                return continuity.evidence(event, subject, **page)
            historical = self._history_evidence_grants(repo, (event,))
            if view == "source_draft":
                require(event["topic"] == "author.branch_scene_adopted" and len(page) == 1,
                        "INVALID_ARGUMENT", "Select the source of a manuscript transfer")
                source = payload["source_world_ref"]
                source_grant = historical.get((source["work_id"], source["branch_id"]))
                require(source_grant and can_read_evidence(
                    "AUTHOR_SCENE_DRAFT", self._restricted_history_grant(grant, source_grant)
                ), "VIEW_DENIED", "History evidence unavailable")
                return self._historical_author_draft(
                    repo, "AUTHOR_SCENE_DRAFT", payload["source_revision_ref"], source, payload["scene_id"]
                )
            require(can_read_evidence(kind, grant, payload, historical),
                    "VIEW_DENIED", "History evidence unavailable")
            if kind in MANUSCRIPT_EVIDENCE_KINDS:
                return read_manuscript_evidence(self.kernel, repo, event, kind, **page)
            require(not page, "INVALID_ARGUMENT", "This evidence has no passage selection")
            ref = payload[TOPICS[event["topic"]][1]]
            if kind in {"AUTHOR_SCENE_DRAFT", "AUTHOR_WORLD_DRAFT"}:
                return self._historical_author_draft(repo, kind, ref, payload["world_ref"], payload.get("scene_id"))
            artifact = _payload(repo, self.kernel, ref, self.work_id, kind)
            if kind == "PLAN_REVISION":
                require_plan_evidence_planes(grant, artifact)
            return {"kind": kind, "artifact_ref": ref, "content": artifact}

    def _historical_author_draft(self, repo, kind, ref, through, scene_id):
        draft = _payload(repo, self.kernel, ref, self.work_id, kind)
        saved_at = draft["world_ref"]
        require(draft.get("scene_id") == scene_id and repo.ancestor(saved_at, through),
                "VIEW_DENIED", "History evidence unavailable")
        content = {key: draft[key] for key in ("fields", "reason", "world_ref")}
        if scene_id is not None:
            content["annotations"] = display_annotations(
                draft.get("annotations", []), paragraphs_of(draft["fields"].get("scene_text", ""))
            )
        return {"kind": kind, "artifact_ref": ref, "content": content}

    def world_query(self, **request):
        require(
            _VALIDATORS["nf_world_draft_query"].is_valid(request),
            "INVALID_ARGUMENT",
            "Invalid world view",
        )
        request["page_size"] = int(request["page_size"])
        return WorldQueryService(self.kernel).author_view(self, request)

    def world_subjects(self, **request):
        require(
            _VALIDATORS["nf_world_draft_subjects"].is_valid(request),
            "INVALID_ARGUMENT",
            "Invalid subject search",
        )
        return WorldQueryService(self.kernel).author_subjects(
            self, request.get("search", ""), request.get("world_ref")
        )

    def atlas_versions(self, **request):
        return self._atlas("atlas_versions", request)

    def atlas_entity(self, **request):
        return self._atlas("atlas_entity", request)

    def atlas_neighbors(self, **request):
        return self._atlas("atlas_neighbors", request)

    def atlas_event(self, **request):
        return self._atlas("atlas_event", request)

    def _atlas(self, operation, request):
        require(_VALIDATORS[f"nf_world_draft_{operation}"].is_valid(request),
                "INVALID_ARGUMENT", "Invalid atlas request")
        return getattr(AuthorAtlas(self), operation)(**request)

    def read(self, revision_ref=None, *, scene_id=None, include_world_draft=False):
        args = {"revision_ref": revision_ref}
        tool = "nf_world_draft_read"
        if scene_id is not None:
            tool = "nf_scene_draft_read"
            args["scene_id"] = scene_id
            args["include_world_draft"] = include_world_draft
        require(
            _VALIDATORS[tool].is_valid(args),
            "INVALID_ARGUMENT",
            "Invalid draft reference",
        )
        require(
            not include_world_draft or (scene_id is not None and revision_ref is None),
            "INVALID_ARGUMENT",
            "Read current drafts together to prepare an authoring context",
        )
        scene_id = str(UUID(scene_id)) if scene_id is not None else None
        table, slot, kind = self._slot(scene_id)
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            grant = self.authorize(repo)
            wr = self.kernel.head(repo, self.work_id, self.branch_id)
            pointer = repo.one(table, slot)
            current = pointer["artifact_ref"] if pointer else None
            ref = revision_ref or current
            payload = self._artifact(repo, ref, kind, scene_id) if ref else None
            result = {
                "world_ref": wr,
                "editor_id": self.principal.principal_id,
                "current_ref": current,
                "revision_ref": ref,
                "draft": payload,
                "world_changed": bool(payload and payload["world_ref"] != wr),
                "can_submit": self._can_submit(repo, grant),
            }
            if scene_id is not None:
                paragraphs = paragraphs_of(
                    payload["fields"].get("scene_text", "") if payload else ""
                )
                result["paragraphs"] = paragraphs
                result["annotations"] = display_annotations(
                    payload.get("annotations", []) if payload else [], paragraphs
                )
            else:
                result["work_title"] = repo.one("works", {"work_id": self.work_id})["name"]
                result["world_access"] = {
                    "world": "WORLD" in grant["planes"],
                    "belief": "BELIEF" in grant["planes"],
                    "actor_id": str(grant["actor_id"]) if grant["actor_id"] and "BELIEF" in grant["planes"] else None,
                    "graph": "GRAPH_READ" in grant["capabilities"] and "WORLD" in grant["planes"],
                    "plan_check": "PLAN_READ" in grant["capabilities"] and "WORLD" in grant["planes"]
                    and grant["actor_id"] is None,
                }
            if include_world_draft:
                world_draft_ref = self._world_draft_ref(repo)
                world_draft = (
                    self._artifact(repo, world_draft_ref, "AUTHOR_WORLD_DRAFT", None)
                    if world_draft_ref
                    else None
                )
                result["world_draft"] = {
                    "revision_ref": world_draft_ref,
                    "fields": world_draft["fields"] if world_draft else {},
                    "world_ref": world_draft["world_ref"] if world_draft else None,
                }
            return result

    def compare(self, left_ref, right_ref, *, scene_id=None):
        if scene_id is not None:
            scene_id = str(UUID(scene_id))
        _, _, kind = self._slot(scene_id)
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            left = self._artifact(repo, left_ref, kind, scene_id)
            right = self._artifact(repo, right_ref, kind, scene_id)
        keys = sorted(left["fields"].keys() | right["fields"].keys())
        return {
            "left": {"revision_ref": left_ref, "draft": left},
            "right": {"revision_ref": right_ref, "draft": right},
            "changed_fields": [key for key in keys if left["fields"].get(key) != right["fields"].get(key)],
            "annotations_changed": left.get("annotations", []) != right.get("annotations", []),
        }

    def plan_preview(self, plan):
        from .planning import PlanningService

        self._authorize_plan(repo_capability="PLAN_READ", plan=plan)
        return PlanningService(self.kernel).preview_plan(self.principal, plan, editorial=True)

    def plan_submit(self, plan, idempotency_key):
        from .planning import PlanningService

        self._authorize_plan(repo_capability="ARTIFACT_WRITE", plan=plan)
        service = PlanningService(self.kernel)
        review = service.preview_plan(self.principal, plan, editorial=True)
        if review["invalid_viability_claims"]:
            return {"status": "CHECK_FAILED", "artifact_ref": None, "review": review}
        ref = service.save_plan(self.principal, plan, idempotency_key, editorial=True)
        return {"status": "SAVED_CANDIDATE", "artifact_ref": ref, "review": review}

    def _authorize_plan(self, *, repo_capability, plan):
        world = plan["input_world_ref"]
        require((world["work_id"], world["branch_id"]) == (self.work_id, self.branch_id),
                "VIEW_DENIED", "Plan candidate is outside the author branch")
        with self.kernel.db.uow(write=False) as repo:
            self.authorize(repo, repo_capability, allow_replay=True)

    def import_preview(self, **args):
        return AuthorImport(self).preview(**args)

    def import_stage(self, **args):
        return AuthorImport(self).stage(**args)

    def import_status(self, **args):
        return AuthorImport(self).status(**args)

    def import_apply(self, **args):
        return AuthorImport(self).apply(**args)

    def import_rebase(self, **args):
        return AuthorImport(self).rebase(**args)

    def import_withdraw_preview(self, **args):
        return AuthorImport(self).withdraw_preview(**args)

    def import_withdraw(self, **args):
        return AuthorImport(self).withdraw(**args)

    def import_extractions(self, **args):
        return ImportExtractions(self).list(**args)

    def import_extractions_submit(self, **args):
        return ImportExtractions(self).submit(**args)

    def import_extraction_review(self, **args):
        return ImportExtractions(self).review(**args)

    def checkpoint_save(self, **args):
        return AuthorCheckpoints(self).save(**args)

    def checkpoint_read(self, **args):
        return AuthorCheckpoints(self).read(**args)

    def checkpoint_list(self, **args):
        return AuthorCheckpoints(self).list(**args)

    def publication_list(self, **args):
        return AuthorPublication(self).list(**args)

    def publication_read(self, **args):
        return AuthorPublication(self).read(**args)

    def publication_schedule(self, **args):
        return AuthorPublication(self).schedule(**args)

    def publication_export(self, **args):
        return AuthorPublication(self).export(**args)

    def publication_record(self, **args):
        return AuthorPublication(self).record(**args)

    def search(self, keyword, after=None, limit=20):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            return search_drafts(repo, [(self.work_id, self.branch_id)], keyword, limit, after)

    def replace_preview(self, **args):
        return AuthorReplacements(self).preview(**args)

    def replace_apply(self, **args):
        return AuthorReplacements(self).apply(**args)

    def replace_undo(self, **args):
        return AuthorReplacements(self).undo(**args)

    def structure_preview(self, **args):
        return SceneStructure(self).preview(**args)

    def structure_apply(self, **args):
        return SceneStructure(self).apply(**args)

    def structure_read(self, **args):
        return SceneStructure(self).read(**args)

    def bookmark_save(self, **args):
        return AuthorBookmarks(self).save(**args)

    def bookmark_list(self, **args):
        return AuthorBookmarks(self).list(**args)

    def bookmark_remove(self, **args):
        return AuthorBookmarks(self).remove(**args)

    def workspace_read(self):
        return AuthorWorkspace(self).read()

    def workspace_save(self, **args):
        require(_VALIDATORS["nf_world_draft_workspace_save"].is_valid(args),
                "INVALID_ARGUMENT", "Invalid workspace layout")
        return AuthorWorkspace(self).save(**args)

    def submit(
        self,
        world_ref,
        expected_ref,
        changes,
        reason,
        idempotency_key,
        reviewed_draft_world_ref=None,
        *,
        scene_id=None,
        expected_world_draft_ref=_UNSPECIFIED,
        _import_source=None,
    ):
        request = {
            "world_ref": world_ref,
            "expected_ref": expected_ref,
            "changes": changes,
            "reason": reason,
            "idempotency_key": idempotency_key,
        }
        if reviewed_draft_world_ref is not None:
            request["reviewed_draft_world_ref"] = reviewed_draft_world_ref
        if expected_world_draft_ref is not _UNSPECIFIED:
            request["expected_world_draft_ref"] = expected_world_draft_ref
        tool = "nf_world_draft_submit"
        if scene_id is not None:
            tool = "nf_scene_draft_submit"
            request["scene_id"] = scene_id
        require(
            _VALIDATORS[tool].is_valid(request),
            "INVALID_ARGUMENT",
            "Invalid draft patch",
        )
        annotation = changes.get("annotation")
        if annotation and annotation["action"] == "add":
            require(
                type(annotation["paragraph"]) is int,
                "INVALID_ARGUMENT",
                "Paragraph index must be a JSON integer",
            )
        if scene_id is not None:
            scene_id = request["scene_id"] = str(UUID(scene_id))
        if _import_source is not None:
            require(scene_id is not None and expected_ref is None, "INVALID_ARGUMENT",
                    "An import source can only be assigned during scene creation")
            request["import_source"] = _import_source
        table, slot, kind = self._slot(scene_id)
        command = "SCENE_DRAFT_SUBMIT" if scene_id is not None else "WORLD_DRAFT_SUBMIT"
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            grant = self.authorize(repo, "ARTIFACT_WRITE", allow_replay=True)
            require(
                world_ref["work_id"] == self.work_id and world_ref["branch_id"] == self.branch_id,
                "VIEW_DENIED",
                "Draft unavailable",
            )
            branch = repo.one(
                "branches", {"work_id": self.work_id, "branch_id": self.branch_id}, lock="update"
            )
            wr = self.kernel.head(repo, self.work_id, self.branch_id)
            prior = self.kernel._prior(
                repo, self.principal, self.work_id, command, idempotency_key, request
            )
            if prior:
                return prior
            self.require_editable(branch)
            require(
                wr == world_ref, "HEAD_CONFLICT", "Refresh the world before applying a draft edit"
            )
            pointer = repo.one(table, slot)
            current = pointer["artifact_ref"] if pointer else None
            require(
                current == expected_ref,
                "DRAFT_VERSION_CONFLICT",
                "Another author submitted a newer revision",
            )
            if expected_world_draft_ref is not _UNSPECIFIED:
                require(
                    expected_world_draft_ref == self._world_draft_ref(repo),
                    "WORLD_DRAFT_VERSION_CONFLICT",
                    "The world draft changed since this scene was read",
                )
            epoch = pointer["epoch"] + 1 if pointer else 1
            fields, sources, annotations = {}, {}, []
            if current:
                previous = self._artifact(repo, current, kind, scene_id)
                require(
                    previous["world_ref"] == wr
                    or reviewed_draft_world_ref == previous["world_ref"],
                    "DRAFT_WORLD_REVIEW_REQUIRED",
                    "Review the draft against the new world before submitting",
                )
                fields.update(previous["fields"])
                sources.update(previous.get("field_sources", {}))
                annotations = previous.get("annotations", [])
            replacement = changes.get("scene_text_replacement")
            if replacement is not None:
                require("scene_text" not in changes, "INVALID_ARGUMENT",
                        "Supply full text or a literal replacement")
                prose, find = fields.get("scene_text", ""), replacement["find"]
                require(prose.count(find) == replacement["occurrences"], "TEXT_REPLACEMENT_MISMATCH",
                        "The selected prose does not have the expected number of literal matches")
                revised = prose.replace(find, replacement["replace"])
                require(0 < len(revised) <= SCENE_TEXT_LIMIT, "INVALID_ARGUMENT",
                        "Replacement must produce a scene within the scene text limit")
                changes = {key: value for key, value in changes.items() if key != "scene_text_replacement"}
                changes["scene_text"] = revised
            annotation_id = None
            if annotation:
                require(
                    current is not None,
                    "INVALID_ANNOTATION_ANCHOR",
                    "Save the scene before adding annotations",
                )
                require(
                    annotation["action"] != "add" or "scene_text" not in changes,
                    "INVALID_ANNOTATION_ANCHOR",
                    "Add the annotation against saved prose before editing the scene",
                )
                annotations, annotation_id = apply_annotation(
                    annotations,
                    annotation,
                    fields.get("scene_text", ""),
                    current,
                    {"principal_id": self.principal.principal_id, "role": grant["role_id"]},
                    reason,
                )
            changed = {
                field: value
                for field, value in changes.items()
                if field != "annotation" and fields.get(field) != value
            }
            require(
                changed or annotation_id,
                "NO_CHANGES",
                "The draft fields already contain these values",
            )
            fields.update(changed)
            if scene_id is not None:
                require(
                    "placement" in fields, "INVALID_ARGUMENT", "A new scene requires its placement"
                )
            for field in changed:
                sources[field] = {"role": grant["role_id"], "revision_number": epoch}
            findings = []
            budget = fields.get("resource_plan")
            if budget:
                remaining = budget["opening"]
                for entry in budget["uses"]:
                    remaining -= entry["amount"]
                    if remaining < 0:
                        findings.append(
                            {
                                "rule": "RESOURCE_DEFICIT",
                                "scene": entry["scene"],
                                "balance": remaining,
                                "unit": budget["unit"],
                                "resource": budget["resource"],
                            }
                        )
            payload = {
                "world_ref": wr,
                "prior_ref": current,
                "fields": fields,
                "field_sources": sources,
                "submitted_by": self.principal.principal_id,
                "role": grant["role_id"],
                "reason": reason,
                "changed_fields": sorted(changed),
                "findings": findings,
                "checked": ["declared_resource_plan"] if budget else [],
            }
            if current and previous["world_ref"] != wr:
                payload["reviewed_draft_world_ref"] = previous["world_ref"]
            if scene_id is not None:
                payload["scene_id"] = scene_id
                import_source = previous.get("import_source") if current else _import_source
                if import_source is not None:
                    payload["import_source"] = import_source
                if expected_world_draft_ref is not _UNSPECIFIED:
                    payload["input_world_draft_ref"] = expected_world_draft_ref
                if annotations:
                    payload["annotations"] = annotations
                if annotation_id:
                    payload["annotation_change"] = {
                        "annotation_id": annotation_id,
                        "action": annotation["action"],
                    }
            ref = self.kernel._blob(payload)
            self.kernel._register_artifact(
                repo, ref, self.work_id, payload, kind, self.principal.principal_id
            )
            values = {"artifact_ref": ref, "epoch": epoch}
            if scene_id is not None:
                values.update(fields["placement"])
            if pointer:
                repo.change(table, slot, values)
            else:
                repo.add(table, {**slot, **values})
            receipt = {
                "revision_ref": ref,
                "prior_ref": current,
                "revision_number": epoch,
                "role": grant["role_id"],
                "findings": findings,
                "checked": payload["checked"],
            }
            if scene_id is not None:
                receipt["scene_id"] = scene_id
                if import_source is not None:
                    receipt["import_source"] = import_source
            if annotation_id:
                receipt["annotation_id"] = annotation_id
            self.kernel._receipt(
                repo, self.principal, wr, command, idempotency_key, request, receipt
            )
            repo.outbox(
                "author.draft_submitted",
                "branch",
                self.branch_id,
                {**receipt, "world_ref": wr},
                "author-draft:" + ref["artifact_revision_id"],
            )
            return receipt
