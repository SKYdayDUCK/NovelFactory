"""Application boundary for a server-provisioned stdio binding."""
from base64 import b64decode
from dataclasses import dataclass

from novel_factory.application.dynamic_runtime import (
    assignment_from_inputs,
    matching_inputs,
    refresh,
)
from novel_factory.application.kernel import require
from novel_factory.application.library import LibraryBinding, LibraryService, LibraryWork
from novel_factory.application.planning import validate_task_plan_binding
from novel_factory.application.queries import WorldQueryService
from novel_factory.application.query_policy import check_profile
from novel_factory.application.tool_catalog import (
    AUTHOR_DRAFT_OPERATIONS, LIBRARY_OPERATIONS, LIBRARY_WRITE_OPERATIONS, WORKSPACE_BACKUP_OPERATIONS,
)
from novel_factory.application.workspace_backup import WorkspaceBackupBinding, WorkspaceBackupDesk
from novel_factory.domain.canonical import fingerprint
from novel_factory.domain.errors import DomainError
from novel_factory.domain.temporal import point_key
from novel_factory.infrastructure.database import tables
from novel_factory.infrastructure.repository import KernelRepository
from novel_factory.orchestration.workflow import WorkflowService


@dataclass(frozen=True)
class AuthorDeskBinding:
    work_id: str
    branch_id: str
    agent_label: str | None = None
    history_works: tuple[LibraryWork, ...] = ()


@dataclass(frozen=True)
class ProjectBinding:
    work_id: str
    branch_id: str


@dataclass(frozen=True)
class CreativeControllerBinding:
    work_id: str
    branch_id: str


@dataclass(frozen=True)
class TaskBinding:
    task_id: str
    generation: int
    worker_id: str


class McpRuntime:
    def __init__(self, kernel, principal, binding):
        self.kernel = kernel
        self.principal = principal
        self.binding = binding
        self.queries = WorldQueryService(kernel)

    def available_tools(self):
        with self.kernel.db.uow(write=False) as repo:
            if isinstance(self.binding, WorkspaceBackupBinding):
                self.workspace_backup().authorize(repo)
                return list(WORKSPACE_BACKUP_OPERATIONS)
            if isinstance(self.binding, LibraryBinding):
                self.library().authorize(repo)
                return [name for name, operation in LIBRARY_OPERATIONS.items()
                        if operation not in LIBRARY_WRITE_OPERATIONS or self.binding.writable]
            if isinstance(self.binding, AuthorDeskBinding):
                grant = self.author_desk().authorize(repo)
                capabilities = grant["capabilities"]
                planes = set(grant["planes"])
                required = {"submit": "ARTIFACT_WRITE", "evidence": "PLAN_READ",
                            "genre_apply": "ARTIFACT_WRITE",
                            "plan_preview": "PLAN_READ", "plan_submit": "ARTIFACT_WRITE",
                            "import_stage": "ARTIFACT_WRITE", "import_apply": "ARTIFACT_WRITE",
                            "import_rebase": "ARTIFACT_WRITE", "import_withdraw": "ARTIFACT_WRITE",
                            "import_extractions_submit": "ARTIFACT_WRITE", "import_extraction_review": "ARTIFACT_WRITE",
                            "checkpoint_save": "ARTIFACT_WRITE",
                            "replace_apply": "ARTIFACT_WRITE", "replace_undo": "ARTIFACT_WRITE",
                            "structure_apply": "ARTIFACT_WRITE",
                            "publication_schedule": "ARTIFACT_WRITE", "publication_record": "ARTIFACT_WRITE"}
                return [name for name, op in AUTHOR_DRAFT_OPERATIONS.items()
                        if required.get(op, "READ") in capabilities
                        and (op not in {"world_query", "atlas_versions", "atlas_event"}
                             or planes & {"WORLD", "BELIEF"})
                        and (op not in {"world_subjects", "atlas_entity", "atlas_neighbors"} or "WORLD" in planes)
                        and (op != "atlas_neighbors" or "GRAPH_READ" in capabilities)
                        and (not (op in {"plan_preview", "plan_submit"} or op.startswith("publication_"))
                             or ("WORLD" in planes and "PLAN_READ" in capabilities))]
            if isinstance(self.binding, CreativeControllerBinding):
                from novel_factory.infrastructure.creative_config import CreativeHarnessConfig

                self._creative_authority(repo)
                configuration = CreativeHarnessConfig.from_env()
                if not configuration.enabled:
                    return []
                names = ["nf_harness_metrics", "nf_harness_simulate", "nf_harness_plan_decide", "nf_harness_review_independence",
                         "nf_harness_review_decide"]
                if configuration.dynamic_agents:
                    names.extend(("nf_harness_agent_register", "nf_harness_agent_select",
                                  "nf_harness_agent_retire", "nf_harness_agent_history"))
                if configuration.adaptive_instructions:
                    names.extend(("nf_harness_instruction_propose", "nf_harness_instruction_evaluate",
                                  "nf_harness_instruction_case", "nf_harness_instruction_decide",
                                  "nf_harness_instruction_monitor", "nf_harness_instruction_rollback"))
                    if configuration.auto_promote:
                        names.append("nf_harness_instruction_policy")
                    names.append("nf_harness_instruction_revoke_policy")
                return names
            if isinstance(self.binding, ProjectBinding):
                row = repo.one("grants", {"grant_id": self.principal.grant_id})
                operations = {"ADMIN": ("nf_project_task_cancel", "nf_project_queue_intake", "nf_project_task_priority",
                                         "nf_project_branch_archive"),
                              "APPROVE": ("nf_project_plan_adopt",)}
                names = []
                for permission, allowed in operations.items():
                    if row and permission in row["capabilities"]:
                        self.kernel.authorize(repo, self.principal, self.binding.work_id, permission, self.binding.branch_id)
                        names.extend(allowed)
                if row and {"ADMIN", "BRANCH"} <= set(row["capabilities"]):
                    names.append("nf_project_branch_fork")
                if (row and row["role_id"] == "control_operator" and row["actor_id"] is None
                        and {"ADMIN", "APPROVE", "PLAN_READ"} <= set(row["capabilities"])
                        and {"PLAN", "WORLD"} <= set(row["planes"])):
                    work = repo.one("works", {"work_id": self.binding.work_id})
                    if work and work["canon_branch_id"] == self.binding.branch_id:
                        names.extend(("nf_project_completion_prepare", "nf_project_completion_decide"))
                if names:
                    return names
                self._project_auth(repo.conn)
                return ["nf_project_status", "nf_resume_project"]
            state = self._bound_state(repo)
            task, _, _, spec = state
            inputs = matching_inputs(repo, task, spec)
            ref = assignment_from_inputs(inputs)
            if ref is None:
                return self._task_tools(repo, state, inputs)
        live = refresh(self.kernel, self.principal, task["task_id"], task["generation"], ref)
        with self.kernel.db.uow(write=False) as repo:
            state = self._bound_state(repo)
            inputs = matching_inputs(repo, state[0], state[3])
            require(assignment_from_inputs(inputs) == ref, "TASK_REBIND_REQUIRED", "Runtime assignment changed")
            return self._task_tools(repo, state, inputs, dynamic_ref=ref, dynamic_live=live)

    def author_desk(self):
        from .world_drafts import WorldDraftService
        require(isinstance(self.binding, AuthorDeskBinding), "VIEW_DENIED", "Author desk unavailable")
        return WorldDraftService(self.kernel, self.principal, self.binding.work_id, self.binding.branch_id,
                                 history_works=self.binding.history_works)

    def library(self):
        require(isinstance(self.binding, LibraryBinding), "VIEW_DENIED", "Library binding unavailable")
        return LibraryService(self.kernel, self.principal, self.binding)

    def workspace_backup(self):
        require(isinstance(self.binding, WorkspaceBackupBinding), "VIEW_DENIED", "Workspace backup operator required")
        return WorkspaceBackupDesk(self.kernel, self.principal, self.binding)

    def _task_tools(self, repo, state, inputs, *, dynamic_ref=None, dynamic_live=None):
        task, grant, context, identity = state
        # Evaluate the frozen role/skill ceiling from this authorized snapshot.
        adaptive_enabled = False
        creative_enabled = False
        requested = set()
        skills = set()
        for data in inputs:
            snapshot = self.kernel.artifact(repo, data["runtime_ref"], task["work_id"], kind="AGENT_RUNTIME")["payload"]
            if fingerprint(snapshot) == identity["runtime_contract_version"]:
                # Pre-P5 text-only snapshots never declared MCP tool ceilings.
                requested.update(snapshot.get("mcp_requested_tools", []))
                skills.add(snapshot["skill_name"])
                if "creative_harness" in data:
                    from novel_factory.infrastructure.creative_config import CreativeHarnessConfig
                    config = CreativeHarnessConfig.parse(data["creative_harness"])
                    creative_enabled = config.enabled
                    adaptive_enabled = config.adaptive_instructions
        caps = set(grant["capabilities"])
        if dynamic_ref is not None:
            from .dynamic_runtime import verified

            record, caps = verified(self.kernel, repo, self.principal, task, grant, dynamic_ref, dynamic_live,
                                    plane=context["read_cut"]["knowledge_cut"]["plane"])
            requested.intersection_update(record["requested_tools"])
        ceiling = {"task_get": "READ", "context_get": "READ", "query_batch": "READ",
                   "artifact_put": "ARTIFACT_WRITE"}
        names = ["nf_" + name for name, cap in ceiling.items()
                 if name in requested and cap in caps]
        job = repo.one("supervisor_jobs", {"task_id": task["task_id"]})
        if job and job["config"].get("review_mcp_blind"):
            names = [name for name in names if name == "nf_context_get"]
        if ("READ" in caps and "evidence_read" in requested
                and grant["role_id"] in {"reviewer", "evidence_maintainer", "chief_editor", "literary_editor"}):
            names.append("nf_review_material")
        if creative_enabled and "ARTIFACT_WRITE" in caps:
            role = grant["role_id"]
            if role in {"reviewer", "literary_editor", "chief_editor", "writer"} and "evidence_read" in requested:
                names.append("nf_harness_review_read")
            if role in {"reviewer", "literary_editor", "chief_editor"} and "review_submit" in requested:
                names.extend(("nf_harness_review_submit", "nf_harness_review_withdraw"))
                if adaptive_enabled:
                    names.extend(("nf_harness_instruction_evidence", "nf_harness_instruction_review"))
            if (role == "writer" and task["task_kind"] == "targeted_revision"
                    and {"artifact_put", "draft_submit"} <= requested):
                names.extend(("nf_harness_revision_brief", "nf_harness_revise"))
        if {"PLAN_READ", "ARTIFACT_WRITE"} <= caps:
            if (creative_enabled and grant["role_id"] == "volume_director"
                    and "plan_propose" in requested and context["read_cut"]["knowledge_cut"]["plane"] == "PLAN"):
                names.append("nf_harness_plan_propose")
            if ((grant["role_id"], task["task_kind"]) == ("volume_director", "volume_review")
                    and "volume-director-review" in skills and "plan_propose" in requested):
                names.append("nf_change_point_request")
            if ((grant["role_id"], task["task_kind"]) == ("volume_director", "replan")
                    and "roll-window" in skills and "plan_propose" in requested):
                names.append("nf_rolling_window_submit")
            if ((grant["role_id"], task["task_kind"]) == ("chief_editor", "editorial_decision")
                    and "review-change-point" in skills and "review_submit" in requested):
                names.append("nf_change_point_review")
        return names

    def _role_proof(self):
        with self.kernel.db.uow(write=False) as repo:
            task, _, _, spec = self._bound_state(repo)
            ref = assignment_from_inputs(matching_inputs(repo, task, spec))
        if ref is None:
            return None
        live = refresh(self.kernel, self.principal, task["task_id"], task["generation"], ref)
        return ref, live

    def _role_task(self, repo, tool, proof, capability="READ"):
        state = self._bound_state(repo, capability)
        task, grant, context, spec = state
        inputs = matching_inputs(repo, task, spec)
        dynamic_ref, live = proof if proof is not None else (None, None)
        require(assignment_from_inputs(inputs) == dynamic_ref, "TASK_REBIND_REQUIRED", "Runtime assignment changed")
        tools = self._task_tools(repo, state, inputs, dynamic_ref=dynamic_ref, dynamic_live=live)
        require(tool in tools, "VIEW_DENIED", "Tool outside task authority")
        return task, grant, context

    def creative_review_call(self, tool, **arguments):
        from .creative_review import CreativeReviewService

        require(tool in self.available_tools(), "VIEW_DENIED", "Creative review operation unavailable")
        service = CreativeReviewService(self.kernel)
        if tool == "nf_harness_revision_brief":
            from .creative_revision_brief import CreativeRevisionBriefService

            method = CreativeRevisionBriefService(self.kernel).read
        elif tool == "nf_harness_review_withdraw":
            arguments["action"] = "WITHDRAW"
            method = service.decide
        else:
            method = {"nf_harness_review_read": service.read, "nf_harness_review_submit": service.review,
                      "nf_harness_revise": service.revise}[tool]
        return method(self.principal, self.binding.task_id, self.binding.generation,
                      worker_id=self.binding.worker_id, **arguments)

    def _creative_authority(self, repo, task_id=None):
        binding = self.binding
        require(isinstance(binding, CreativeControllerBinding), "VIEW_DENIED", "Creative controller binding required")
        grant = self.kernel.authorize(repo, self.principal, binding.work_id, "ADMIN", binding.branch_id)
        require(grant["role_id"] == "control_operator", "VIEW_DENIED", "Creative controller role required")
        if task_id is not None:
            task = repo.one("tasks", {"task_id": task_id, "work_id": binding.work_id, "branch_id": binding.branch_id})
            require(task is not None, "VIEW_DENIED", "Task unavailable in the bound branch")

    def propose_creative_plan(self, **arguments):
        from .creative_planning import CreativePlanningService

        require("nf_harness_plan_propose" in self.available_tools(), "VIEW_DENIED", "Creative planner unavailable")
        binding = self.binding
        return CreativePlanningService(self.kernel).propose(
            self.principal, binding.task_id, binding.generation, worker_id=binding.worker_id, **arguments)

    def _creative_controller_call(self, tool, operation, arguments):
        require(tool in self.available_tools(), "VIEW_DENIED", "Creative controller operation unavailable")
        with self.kernel.db.uow(write=False) as repo:
            self._creative_authority(repo, arguments["task_id"])
        return operation(self.principal, **arguments)

    def creative_metrics(self, *, world_ref, **window):
        from .creative_metrics import CreativeMetricsService

        require("nf_harness_metrics" in self.available_tools(), "VIEW_DENIED", "Harness metrics unavailable")
        require((world_ref["work_id"], world_ref["branch_id"]) == (self.binding.work_id, self.binding.branch_id),
                "VIEW_DENIED", "Metrics exceed the bound work or branch")
        return CreativeMetricsService(self.kernel).report(self.principal, world_ref, **window)

    def adaptive_instruction_call(self, tool, **arguments):
        from .adaptive_evaluation import AdaptiveEvaluationService
        from .adaptive_instructions import AdaptiveInstructionService
        from .adaptive_promotion import AdaptivePromotionService

        require(tool in self.available_tools(), "VIEW_DENIED", "Instruction operation unavailable")
        promotion = AdaptivePromotionService(self.kernel)
        if tool in {"nf_harness_instruction_evidence", "nf_harness_instruction_review"}:
            proof = self._role_proof()
            with self.kernel.db.uow(write=False) as repo:
                task, _, context = self._role_task(repo, tool, proof, "ARTIFACT_WRITE")
            method = promotion.evidence if tool == "nf_harness_instruction_evidence" else promotion.review
            return method(self.principal, context["read_cut"]["world_ref"], reviewer_task_id=task["task_id"],
                          reviewer_generation=task["generation"], **arguments)
        world = arguments["world_ref"]
        require((world["work_id"], world["branch_id"]) == (self.binding.work_id, self.binding.branch_id),
                "VIEW_DENIED", "Instruction operation exceeds the bound work or branch")
        with self.kernel.db.uow(write=False) as repo:
            self._creative_authority(repo, arguments.get("task_id", arguments.get("reviewer_task_id")))
        methods = {"nf_harness_instruction_propose": AdaptiveInstructionService(self.kernel).propose,
                   "nf_harness_instruction_evaluate": AdaptiveEvaluationService(self.kernel).run,
                   "nf_harness_instruction_case": promotion.describe_case,
                   "nf_harness_instruction_decide": promotion.decide, "nf_harness_instruction_policy": promotion.policy,
                   "nf_harness_instruction_revoke_policy": promotion.revoke_policy,
                   "nf_harness_instruction_monitor": promotion.monitor, "nf_harness_instruction_rollback": promotion.rollback}
        return methods[tool](self.principal, **arguments)

    def dynamic_agent_call(self, tool, **arguments):
        require(tool in self.available_tools(), "VIEW_DENIED", "Dynamic agent operation unavailable")
        binding = self.binding
        if tool == "nf_harness_agent_register":
            with self.kernel.db.uow(write=False) as repo:
                self._creative_authority(repo, arguments["task_id"])
        else:
            world = arguments["world_ref"]
            require((world["work_id"], world["branch_id"]) == (binding.work_id, binding.branch_id),
                    "VIEW_DENIED", "Dynamic operation exceeds the bound work or branch")

        from .dynamic_agents import DynamicAgentService

        service = DynamicAgentService(self.kernel)
        methods = {"nf_harness_agent_register": service.register_revision, "nf_harness_agent_select": service.select,
                   "nf_harness_agent_retire": service.retire, "nf_harness_agent_history": service.history}
        return methods[tool](self.principal, **arguments)

    def issue_review_independence(self, *, task_id, generation, manuscript_ref):
        from .review_independence import ReviewIndependenceService

        require("nf_harness_review_independence" in self.available_tools(), "VIEW_DENIED",
                "Review independence operation unavailable")
        with self.kernel.db.uow(write=False) as repo:
            self._creative_authority(repo, task_id)
        return ReviewIndependenceService(self.kernel).issue(self.principal, manuscript_ref=manuscript_ref,
                                                             reviewer_task_id=task_id, reviewer_generation=generation)

    def decide_creative_review(self, **arguments):
        from .creative_review import CreativeReviewService

        return self._creative_controller_call(
            "nf_harness_review_decide", CreativeReviewService(self.kernel).decide, arguments)

    def simulate_creative_plan(self, **arguments):
        from .creative_simulation import CreativeSimulationService

        return self._creative_controller_call(
            "nf_harness_simulate", CreativeSimulationService(self.kernel).run, arguments)

    def decide_creative_plan(self, **arguments):
        from .creative_planning import CreativePlanningService

        return self._creative_controller_call(
            "nf_harness_plan_decide", CreativePlanningService(self.kernel).decide, arguments)

    def _project_auth(self, conn):
        repo = KernelRepository(conn, tables)
        b = self.binding
        grant = self.kernel.authorize(repo, self.principal, b.work_id, "PROJECT_RESUME", b.branch_id)
        require(grant["role_id"] == "resume_operator" and grant["branch_ids"] == [b.branch_id]
                and grant["capabilities"] == ["PROJECT_RESUME"],
                "VIEW_DENIED", "A branch-bound resume grant is required")

    def project(self, *, resume=False):
        require(isinstance(self.binding, ProjectBinding), "VIEW_DENIED", "Project grant required")
        service = WorkflowService(self.kernel.tasks)
        operation = service.resume_project if resume else service.status
        expiration = {}

        def authorize(conn):
            self._project_auth(conn)
            fence = KernelRepository(conn, tables).one("resume_grants", {"grant_id": self.principal.grant_id})
            expiration["resume_grant_expires_at"] = fence["expires_at"].isoformat()

        return {**operation(self.binding.work_id, self.binding.branch_id, authorize_in_tx=authorize),
                **expiration}

    def _project_admin(self, conn, task_id=None):
        require(isinstance(self.binding, ProjectBinding), "VIEW_DENIED", "Project grant required")
        scope = self.binding
        repo = KernelRepository(conn, tables)
        self.kernel.authorize(repo, self.principal, scope.work_id, "ADMIN", scope.branch_id)
        if task_id is not None:
            require(repo.one("tasks", {"task_id": task_id, "work_id": scope.work_id, "branch_id": scope.branch_id}),
                    "VIEW_DENIED", "Task is outside the configured branch")

    def cancel_project_task(self, task_id, generation, idempotency_key, reason):
        return self.kernel.tasks.cancel(task_id, int(generation), principal_id=self.principal.principal_id,
            idempotency_key=idempotency_key, reason=reason, authorize_in_tx=lambda conn: self._project_admin(conn, task_id))

    def change_queue_intake(self, paused, expected_version, idempotency_key):
        scope = self.binding
        require(isinstance(scope, ProjectBinding), "VIEW_DENIED", "Project grant required")
        return self.kernel.tasks.set_queue_paused(
            scope.work_id, scope.branch_id, paused=paused, expected_version=expected_version,
            principal_id=self.principal.principal_id, idempotency_key=idempotency_key,
            authorize_in_tx=self._project_admin)

    def change_task_priority(self, task_id, generation, priority, expected_version, idempotency_key):
        return self.kernel.tasks.set_task_priority(
            task_id, generation=generation, priority=priority, expected_version=expected_version,
            principal_id=self.principal.principal_id, idempotency_key=idempotency_key,
            authorize_in_tx=lambda conn: self._project_admin(conn, task_id))

    def create_project_fork(self, world_ref, title, idempotency_key):
        b = self.binding
        require(isinstance(b, ProjectBinding)
                and (world_ref["work_id"], world_ref["branch_id"]) == (b.work_id, b.branch_id),
                "VIEW_DENIED", "A fork must start from the configured branch")
        with self.kernel.db.uow() as repo:
            self._project_admin(repo.conn)
            return self.kernel.in_transaction(repo).fork(self.principal, world_ref, "CANDIDATE", idempotency_key,
                                                          author_title=title.strip())

    def archive_project_branch(self, archived, expected_version, idempotency_key):
        b = self.binding
        require(isinstance(b, ProjectBinding), "VIEW_DENIED", "Project grant required")
        return self.kernel.tasks.set_branch_archived(
            b.work_id, b.branch_id, archived=archived, expected_version=expected_version,
            principal_id=self.principal.principal_id, idempotency_key=idempotency_key,
            authorize_in_tx=self._project_admin)

    def adopt_project_plan(self, world_ref, **args):
        from .planning import PlanningService

        require(isinstance(self.binding, ProjectBinding)
                and (world_ref["work_id"], world_ref["branch_id"]) == (self.binding.work_id, self.binding.branch_id),
                "VIEW_DENIED", "Plan adoption is outside the configured project branch")
        return PlanningService(self.kernel).adopt_plan(self.principal, world_ref, **args)

    def _completion_scope(self, world_ref):
        b = self.binding
        require(isinstance(b, ProjectBinding)
                and (world_ref["work_id"], world_ref["branch_id"]) == (b.work_id, b.branch_id),
                "VIEW_DENIED", "Completion is outside the configured project branch")

    def prepare_project_completion(self, world_ref, release_refs, idempotency_key, continuity_ref=None, summary_only=False):
        from .external_story_completion import prepare

        self._completion_scope(world_ref)
        result = prepare(self.kernel, self.principal, world_ref, release_refs, idempotency_key,
                         continuity_ref=continuity_ref)
        if not summary_only:
            return result
        edition = result["edition"]
        return {**{key: result.get(key) for key in ("assignment_ref", "event_id", "assignment_id", "edition_sha256", "recorded_at")},
                "world_ref": edition["world_ref"], "volume_count": len(edition["volumes"]),
                "scene_count": len(edition["passages"])}

    def decide_project_completion(self, world_ref, assignment_ref, report_base64, reviewer, idempotency_key):
        from .external_story_completion import decide

        self._completion_scope(world_ref)
        try:
            stdout = b64decode(report_base64, validate=True)
        except ValueError:
            raise DomainError("INVALID_ARGUMENT", "Review attachment must be valid Base64") from None
        return decide(self.kernel, self.principal, world_ref, assignment_ref, stdout, reviewer, idempotency_key)

    def _task(self, repo, capability="READ"):
        task, grant, context, _ = self._bound_state(repo, capability)
        return task, grant, context

    def _bound_state(self, repo, capability="READ"):
        b = self.binding
        require(isinstance(b, TaskBinding), "VIEW_DENIED", "Task grant required")
        task, grant, spec = self.queries._task(repo, self.principal, b.task_id, b.generation, capability)
        require(task["state"] == "RUNNING" and task["lease_owner"] == b.worker_id
                and grant["role_id"] == spec["role_id"] and grant["role_id"] not in {"control_operator", "resume_operator"}
                and "ADMIN" not in grant["capabilities"], "VIEW_DENIED", "Runtime lease unavailable")
        validate_task_plan_binding(repo, self.kernel, task, spec)
        ctx = repo.one("contexts", {"context_bundle_id": task["context_bundle_id"], "task_id": b.task_id,
                    "generation": b.generation, "principal_id": self.principal.principal_id,
                    "grant_id": self.principal.grant_id})
        require(ctx is not None, "VIEW_DENIED", "Task context unavailable")
        bundle, cut = ctx["payload"], ctx["read_cut"]
        knowledge = cut["knowledge_cut"]
        require(spec["world_ref"] == bundle["world_ref"] == cut["world_ref"]
                and spec["story_time"] == bundle["story_time"] and grant["epoch"] == cut["permission_epoch"]
                and spec["policy_version"] == bundle["policy_version"] == cut["policy_version"]
                and task["dependency_fingerprint"] == ctx["dependency_fingerprint"] == bundle["dependency_fingerprint"]
                and bundle["role_id"] == spec["role_id"] and bundle["actor_id"] == knowledge.get("actor_id")
                and point_key(spec["story_time"]) <= point_key(grant["max_story_time"]),
                "VIEW_DENIED", "Task cut unavailable")
        check_profile(grant, knowledge["plane"])
        if grant["role_id"] == "character_actor" or knowledge["plane"] == "BELIEF":
            require(knowledge["plane"] == "BELIEF" and knowledge["actor_id"] == grant["actor_id"]
                    and point_key(knowledge["known_at"]) <= point_key(spec["story_time"]),
                    "VIEW_DENIED", "Task cut unavailable")
        return task, grant, ctx, spec

    def task_get(self):
        proof = self._role_proof()
        with self.kernel.db.uow(write=False) as repo:
            task, _, ctx = self._role_task(repo, "nf_task_get", proof)
            return {**{k: task[k] for k in ("task_id", "generation", "state", "context_bundle_id")},
                    "world_ref": ctx["payload"]["world_ref"]}

    def context_get(self):
        proof = self._role_proof()
        with self.kernel.db.uow(write=False) as repo:
            task, _, ctx = self._role_task(repo, "nf_context_get", proof)
            job = repo.one("supervisor_jobs", {"task_id": task["task_id"]})
            if job and job["config"].get("review_mcp_blind"):
                from .book_review import guard_job
                guard_job(self.kernel, repo, task, job["config"])
                return {"task_id": task["task_id"], "generation": task["generation"],
                        "context_bundle_id": task["context_bundle_id"], "world_ref": ctx["payload"]["world_ref"],
                        "material_refs": [job["config"]["book_review_packet"]], "blind_review": True}
            return ctx["payload"]

    def review_material(self, artifact_ref):
        """Use the same fixed material scope as model delivery; listing a UUID grants nothing."""
        import json

        from ..domain.reconciliation import span_for
        from .narrative import NarrativeService
        from .production_pipeline import production_material_reader
        from .rolling_facts import passage_index

        proof = self._role_proof()
        with self.kernel.db.uow(write=False) as repo:
            task, _, _ = self._role_task(repo, "nf_review_material", proof)
            require(any(artifact_ref in data["material_refs"]
                        for data in matching_inputs(repo, task, repo.one("task_inputs", {
                            "task_id": task["task_id"], "generation": task["generation"]})["spec"])),
                    "VIEW_DENIED", "Material is outside the fixed review inputs")
            identity = {"task_id": task["task_id"], "generation": task["generation"],
                        "context_bundle_id": task["context_bundle_id"]}
            job = repo.one("supervisor_jobs", {"task_id": task["task_id"]})
            config = job["config"] if job else {}
            if config.get("review_mcp_blind"):
                from .book_review import guard_job
                guard_job(self.kernel, repo, task, config)
                require(artifact_ref == config["book_review_packet"], "VIEW_DENIED", "Unbound blind reading packet")
                return self.kernel.artifact(repo, artifact_ref, task["work_id"], kind="BOOK_READER_PACKET")["payload"]
        if "frozen_editing" in config:
            from .frozen_editing import material
            raw = material(self.kernel, self.principal, task, artifact_ref, config["frozen_editing"])
        else:
            raw = production_material_reader(self.kernel)(self.principal, artifact_ref=artifact_ref, **identity)
        if raw is None:
            raw = NarrativeService(self.kernel).read_agent_material(self.principal, artifact_ref=artifact_ref, **identity)
        require(isinstance(raw, bytes), "VIEW_DENIED", "This material has no authorized review reader")
        result = json.loads(raw)
        if isinstance(result, dict) and isinstance(result.get("text"), str) and "text_ref" in result:
            extracting = (task["role_id"], task["task_kind"]) == ("evidence_maintainer", "assertion_extract")
            result["passages"] = [{"id": p["id"], "text": p["text"],
                                   **({} if extracting else {"span": span_for(result["text"], p["start"], p["end"])})}
                                  for p in passage_index(result["text"])]
        with self.kernel.db.uow(write=False) as repo:
            self._role_task(repo, "nf_review_material", proof)
        return result

    def query_batch(self, lookups):
        proof = self._role_proof()
        requests = {}
        with self.kernel.db.uow(write=False) as repo:
            task, grant, ctx = self._role_task(repo, "nf_query_batch", proof)
            cut = ctx["read_cut"]
            plan = cut["knowledge_cut"]["plane"] == "PLAN"
            check_profile(grant, cut["knowledge_cut"]["plane"], operation="TIMELINE" if plan else "STATE")
            compiled = self.kernel.artifact(repo, ctx["artifact_ref"], task["work_id"], kind="COMPILED_CONTEXT")
            manifest = self.kernel.artifact(repo, compiled["payload"]["input_manifest_ref"],
                                            task["work_id"], kind="INPUT_MANIFEST")["payload"]
            require(all(item["subject_id"] in manifest["subject_ids"] and item["predicate"] in manifest["predicates"]
                        for item in lookups), "VIEW_DENIED", "Requested material outside the task")
            for index, item in enumerate(lookups):
                knowledge = cut["knowledge_cut"]
                selected_plane = item.get("plane", knowledge["plane"])
                if selected_plane != knowledge["plane"]:
                    require(knowledge["plane"] == "WORLD" and selected_plane == "BELIEF"
                            and task["role_id"] == "reviewer" and task["task_kind"] in {"epistemic", "verification"},
                            "VIEW_DENIED", "This task cannot switch knowledge planes")
                if selected_plane == "BELIEF":
                    actor = item.get("actor_id", knowledge.get("actor_id"))
                    known_at = item.get("known_at", knowledge.get("known_at"))
                    require(known_at is not None, "VIEW_DENIED", "A fixed knowledge time is required")
                    if knowledge["plane"] == "BELIEF":
                        require(actor == knowledge["actor_id"] and point_key(known_at) <= point_key(knowledge["known_at"]),
                                "VIEW_DENIED", "Cannot extend the bound actor's knowledge")
                    else:
                        require(actor in manifest["subject_ids"], "VIEW_DENIED",
                                "The selected belief actor must be in the fixed reviewer scope")
                    knowledge = {"plane": "BELIEF", "actor_id": actor, "known_at": known_at}
                    check_profile(grant, "BELIEF", operation="STATE")
                else:
                    require("actor_id" not in item and "known_at" not in item, "INVALID_ARGUMENT",
                            "Actor knowledge selectors require BELIEF")
                at = item.get("at", ctx["payload"]["story_time"])
                require(point_key(at) <= point_key(ctx["payload"]["story_time"]), "VIEW_DENIED",
                        "MCP review cannot query beyond its bound story time")
                key = fingerprint(knowledge)
                request = requests.setdefault(key, {"schema_version": "2.1", "task_id": task["task_id"],
                    "generation": task["generation"], "knowledge_cut": knowledge,
                    "read_contract": {"revision": {"mode": "FIXED", "world_ref": cut["world_ref"]},
                                      "process_policy": "ALLOW_PARTIAL", "index_policy": "AUTHORITATIVE", "max_wait_ms": 0},
                    "items": []})
                request["items"].append({"item_id": str(index), "subject_time": {"kind": "POINT", "at": at},
                    "query": ({"kind": "TIMELINE", "subject_ids": [item["subject_id"]], "entry_kinds": ["PLAN"],
                               "time_axis": "TARGET", "include_inactive": False} if plan else
                              {"kind": "STATE", "subject_ids": [item["subject_id"]], "predicates": [item["predicate"]]}),
                    "page_size": 1})
        responses = [self.queries.batch(self.principal, request) for request in requests.values()]
        with self.kernel.db.uow(write=False) as repo:
            self._role_task(repo, "nf_query_batch", proof)
        return {"items": sorted([item for response in responses for item in response["items"]],
                                key=lambda item: int(item["item_id"])),
                "all_items_succeeded": all(response["all_items_succeeded"] for response in responses)}

    def artifact_put(self, content, idempotency_key):
        proof = self._role_proof()
        with self.kernel.db.uow(write=False) as repo:
            self._role_task(repo, "nf_artifact_put", proof, "ARTIFACT_WRITE")
        payload = {"task_id": self.binding.task_id, "generation": self.binding.generation, "content": content}
        ref = self.kernel._blob(payload)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            repo.one("tasks", {"task_id": self.binding.task_id}, lock="update")
            task, _, ctx = self._role_task(repo, "nf_artifact_put", proof, "ARTIFACT_WRITE")
            key = f"{task['task_id']}:{task['generation']}:{idempotency_key}"
            old = self.kernel._prior(repo, self.principal, task["work_id"], "MCP_ARTIFACT", key, payload)
            if old:
                return old
            self.kernel._register_artifact(repo, ref, task["work_id"], payload, "MCP_TASK_CANDIDATE",
                                           self.principal.principal_id)
            result = {"artifact_ref": ref, "status": "CANDIDATE_STORED"}
            self.kernel._receipt(repo, self.principal, ctx["payload"]["world_ref"], "MCP_ARTIFACT", key, payload, result)
            return result

    def _editorial_call(self, tool_name, operation, arguments):
        # Direct application calls and MCP transport share the frozen tool ceiling.
        require(tool_name in self.available_tools(), "VIEW_DENIED", "Unavailable editorial tool")
        with self.kernel.db.uow(write=False) as repo:
            task, _, ctx = self._task(repo, "ARTIFACT_WRITE")
        return operation(self.principal, ctx["payload"]["world_ref"], task_id=task["task_id"],
                         generation=task["generation"], worker_id=self.binding.worker_id, **arguments)

    def request_change(self, **arguments):
        from novel_factory.application.rolling_plans import RollingPlanning
        return self._editorial_call("nf_change_point_request", RollingPlanning(self.kernel).request_change, arguments)

    def review_change(self, **arguments):
        from novel_factory.application.rolling_plans import RollingPlanning
        return self._editorial_call("nf_change_point_review", RollingPlanning(self.kernel).review, arguments)

    def submit_window(self, **arguments):
        from novel_factory.application.rolling_plans import RollingPlanning
        return self._editorial_call("nf_rolling_window_submit", RollingPlanning(self.kernel).propose_window, arguments)
