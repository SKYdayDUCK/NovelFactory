"""Evidence-bound world preparation and conditional volume planning.

All content is immutable. Selecting a plan updates only editorial pointers and
their guards; no method in this service applies a world effect. World changes
still go through Kernel.propose/prepare/accept.
"""
from __future__ import annotations

from copy import deepcopy
from functools import partial
from uuid import uuid4

from novel_factory.application.kernel import require
from novel_factory.application.query_policy import check_profile
from novel_factory.contracts.registry import validate_contract
from novel_factory.domain.canonical import canonical_bytes, fingerprint
from novel_factory.domain.planning import affected_nodes, condition_result, future_manifest, replan_nodes, validate_graph
from novel_factory.domain.temporal import point_key


def _id():
    return str(uuid4())


def can_read_plan_evidence(grant, plan):
    needed = set()
    for node in plan["nodes"]:
        for condition in node["hard_preconditions"]:
            if condition["kind"] == "BELIEF_EQUALS":
                needed.update(("WORLD", "BELIEF"))
            elif condition["kind"] == "EVENT_BEFORE" or "at" in condition:
                needed.add("WORLD")
    return not needed or (needed <= set(grant["planes"]) and grant["actor_id"] is None)


def require_plan_evidence_planes(grant, plan):
    require(can_read_plan_evidence(grant, plan),
            "VIEW_DENIED", "Historical planning checks require access to their evidence planes")


def planning_condition_check(repo, revision, conditions):
    selected = revision["selection"]
    versions = {
        condition["event_ref"]["event_version_id"] for condition in conditions
        if condition["kind"] == "EVENT_BEFORE"
        and selected.get(condition["event_ref"]["occurrence_id"]) == condition["event_ref"]["event_version_id"]
    }
    rows = repo.many("events", {"work_id": revision["work_id"], "event_version_id": versions}) if versions else ()
    return partial(condition_result, snapshot=revision["snapshot"], selection=selected,
                   frontiers=revision["frontiers"],
                   event_times={row["event_version_id"]: row["payload"]["occurrence_time"] for row in rows})


def plan_impacts(repo, revision, plan, *, include_declared_blocks=False):
    evaluate = planning_condition_check(repo, revision, (condition for node in plan["nodes"]
                                        for condition in node["hard_preconditions"]))
    return affected_nodes(plan, revision["snapshot"], revision["selection"],
                          include_declared_blocks=include_declared_blocks, evaluate=evaluate)


def validate_task_plan_binding(repo, kernel, task, spec=None):
    """Synchronously reject stale plan inputs, even before replan workers run.

    Called by the existing task and acceptance boundary, inside its current
    transaction. An absent binding preserves P1 behavior. Registered bindings
    are never editable; unchanged plan nodes may survive an unrelated update.
    """
    binding_selection = repo.one("selections", {"work_id": task["work_id"],
        "selection_kind": "PLAN_TASK:" + task["task_id"] + ":" + str(task["generation"])})
    if binding_selection is None:
        return
    binding = kernel.artifact(repo, binding_selection["artifact_ref"], task["work_id"], kind="PLAN_TASK_BINDING")["payload"]
    require(binding["task_id"] == task["task_id"] and binding["generation"] == task["generation"],
            "STALE_PLAN", "Plan task binding does not match this execution")
    if spec is None:
        spec = repo.one("task_inputs", {"task_id": task["task_id"], "generation": task["generation"]})["spec"]
    require(binding["plan_ref"] in spec["input_artifacts"], "STALE_PLAN", "Plan is absent from immutable task inputs")
    original = kernel.artifact(repo, binding["plan_ref"], task["work_id"], kind="PLAN_REVISION")["payload"]
    require(original["input_world_ref"] == spec["world_ref"], "STALE_PLAN", "Plan and task world cuts differ")
    active = PlanningService(kernel).selected_plan(repo, spec["world_ref"], original["volume_id"])
    require(active is not None, "STALE_PLAN", "No selected plan remains")
    selected = kernel.artifact(repo, active, task["work_id"], kind="PLAN_REVISION")["payload"]
    require(selected["input_world_ref"]["branch_id"] == spec["world_ref"]["branch_id"],
            "STALE_PLAN", "Selected plan belongs to a different branch")
    original_nodes = {n["node_id"]: n for n in original["nodes"]}
    selected_nodes = {n["node_id"]: n for n in selected["nodes"]}
    require(all(selected_nodes.get(key) == original_nodes.get(key) for key in binding["node_ids"]),
            "STALE_PLAN", "A selected plan node changed")
    scope_versions = repo.scope_map(task["work_id"], spec["world_ref"]["branch_id"])
    require(all(scope_versions.get(s["scope_key"], 0) == s["version"] for s in binding["scope_versions"]),
            "STALE_PLAN", "Plan node selection guard changed")
    head = kernel.head(repo, task["work_id"], spec["world_ref"]["branch_id"])
    revision = kernel.revision(repo, head)
    branch = repo.one("branches", {"branch_id": head["branch_id"]})
    work = repo.one("works", {"work_id": task["work_id"]})
    if branch["kind"] == "CANON":
        require(work["canon_branch_id"] == head["branch_id"], "STALE_PLAN", "Canonical history changed")
    require(revision["interpretation_ref"] == work["interpretation_ref"],
            "STALE_PLAN", "World interpretation requires renewed plan review")
    impact = plan_impacts(repo, revision, selected)
    require(not set(binding["node_ids"]).intersection(impact["affected"]), "STALE_PLAN",
            "Accepted world changes invalidate or leave unresolved this plan input")
    # A realized prerequisite is not checked by affected_nodes (its history is
    # already fixed). Verify its evidence along the hard predecessor closure.
    closure = set(binding["node_ids"])
    while True:
        before = len(closure)
        closure.update(edge["source_node_id"] for edge in selected["dependencies"]
                       if edge["kind"] == "HARD_PREREQUISITE" and edge["target_node_id"] in closure)
        if before == len(closure):
            break
    for key in closure:
        node = selected_nodes[key]
        require(node["status"] not in {"BLOCKED", "ABANDONED", "REVIEW_REQUIRED"},
                "STALE_PLAN", "Plan prerequisite requires review or has been abandoned")
        require(all(revision["selection"].get(e["occurrence_id"]) == e["event_version_id"] for e in node["fulfillment_event_refs"]),
                "STALE_PLAN", "A realized planning prerequisite no longer has selected event evidence")


class PlanningService:
    def __init__(self, kernel):
        self.kernel = kernel

    def _authorize(self, repo, principal, wr, *, capability="ARTIFACT_WRITE", plane="PLAN", editorial=False):
        grant = self.kernel.authorize(repo, principal, wr["work_id"], capability, wr["branch_id"])
        if editorial:
            from .world_drafts import allows_editorial_branch

            require(allows_editorial_branch(grant, wr["branch_id"]) and grant["actor_id"] is None
                    and "PLAN_READ" in grant["capabilities"] and "WORLD" in grant["planes"],
                    "VIEW_DENIED", "Plan checking requires a scoped editor with world and plan access")
        else:
            check_profile(grant, plane)
        revision = self.kernel.revision(repo, wr)
        # A planning cut may contain late accepted facts. Restrict the entire
        # privileged planning input to the live grant instead of silently
        # answering feasibility questions using an unauthorized later state.
        require(all(point_key(p) <= point_key(grant["max_story_time"]) for p in revision["frontiers"].values()),
                "VIEW_DENIED", "Planning cut exceeds the authorized story horizon")
        return grant, revision

    @staticmethod
    def _key(key):
        require(isinstance(key, str) and 0 < len(key) <= 200, "INVALID_ARGUMENT", "Invalid idempotency key")

    def _events(self, revision, event_refs):
        for ref in event_refs:
            require(revision["selection"].get(ref["occurrence_id"]) == ref["event_version_id"],
                    "INVALID_EVIDENCE", "Event is not selected in this planning cut")

    def _refs(self, repo, work_id, refs):
        for ref in refs:
            self.kernel.artifact(repo, ref, work_id)
            self.kernel.objects.verify(ref["sha256"])

    def _save(self, principal, wr, payload, kind, key, validator, *, plane="PLAN", request_context=None, authorize_request=None, selection_name=None, editorial=False):
        self._key(key)
        require(len(canonical_bytes(payload)) <= 2_000_000, "CAPACITY_LIMIT", "Planning artifact is too large")
        request = {"world_ref": wr, "payload": payload, "kind": kind, "request_context": request_context}
        command = "PLANNING_SAVE_" + kind
        with self.kernel.db.uow(write=False) as repo:
            _, revision = self._authorize(repo, principal, wr, plane=plane, editorial=editorial)
            if authorize_request is not None:
                authorize_request(repo)
            old = self.kernel._prior(repo, principal, wr["work_id"], command, key, request)
            if old:
                return old
            validator(repo, revision)
        ref = self.kernel._blob(payload)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            _, revision = self._authorize(repo, principal, wr, plane=plane, editorial=editorial)
            branch = repo.one("branches", {"branch_id": wr["branch_id"]}, lock="update")
            if authorize_request is not None:
                authorize_request(repo)
            old = self.kernel._prior(repo, principal, wr["work_id"], command, key, request)
            if old:
                return old
            require(not editorial or not branch["author_archived"], "BRANCH_ARCHIVED",
                    "Open the archived branch before saving a planning candidate")
            validator(repo, revision)
            self.kernel._register_artifact(repo, ref, wr["work_id"], payload, kind, principal.principal_id)
            if selection_name is not None:
                self._select(repo, wr, selection_name, ref)
            self.kernel._receipt(repo, principal, wr, command, key, request, ref)
            repo.outbox("planning.candidate", "artifact", ref["artifact_revision_id"],
                        {"kind": kind, "artifact_ref": ref, "world_ref": wr},
                        "planning-candidate:" + ref["artifact_revision_id"])
        return ref

    def _validate_dossier(self, repo, revision, dossier):
        wid = revision["work_id"]
        work = repo.one("works", {"work_id": wid})
        require(dossier["ruleset_ref"] == work["rules_ref"], "INVALID_EVIDENCE",
                "Dossier must bind the accepted ruleset")
        self.kernel.artifact(repo, dossier["ruleset_ref"], wid, kind="RULESET")
        setup = self.kernel.artifact(repo, dossier["initial_setup_ref"], wid, kind="INITIAL_SETUP")
        self._refs(repo, wid, [dossier["ruleset_ref"], dossier["initial_setup_ref"]])
        entities = revision["snapshot"]["entities"]
        require(set(dossier["background_entity_ids"]) <= entities.keys(), "INVALID_EVIDENCE",
                "Background settings must refer to accepted entities")
        require(set(dossier["background_entity_ids"]) <= setup["payload"]["entities"].keys(),
                "INVALID_EVIDENCE", "Background settings lack initial acceptance provenance")
        require(len(set(dossier["background_entity_ids"])) == len(dossier["background_entity_ids"]),
                "INVALID_ARGUMENT", "Background identities repeat")
        faction_ids = [f["entity_id"] for f in dossier["factions"]]
        require(len(faction_ids) == len(set(faction_ids)), "INVALID_ARGUMENT", "Faction identities repeat")
        for faction in dossier["factions"]:
            require(faction["entity_id"] in entities and faction["decision_maker_id"] in entities,
                    "INVALID_EVIDENCE", "Faction and its decision maker must have accepted identities")
            require(entities[faction["entity_id"]]["entity_kind"] == "ORGANIZATION", "INVALID_ARGUMENT",
                    "Faction must identify an accepted organization")
            require(entities[faction["decision_maker_id"]]["entity_kind"] == "CHARACTER", "INVALID_ARGUMENT",
                    "Faction must name an accepted character as its decision maker")
        self._events(revision, dossier["source_event_refs"])

    def save_world_dossier(self, principal, payload, idempotency_key):
        """Save explanatory planning material grounded in accepted world setup.

        Motive/section prose remains a reviewed interpretation. New entities,
        resources or rules listed in proposed_world_changes are never accepted
        by this operation and must be resolved before dossier approval.
        """
        dossier = validate_contract("WorldDossier", payload, "planning")
        return self._save(principal, dossier["input_world_ref"], dossier, "WORLD_DOSSIER", idempotency_key,
                          lambda r, rev: self._validate_dossier(r, rev, dossier), plane="WORLD")

    def review_world_dossier(self, principal, world_ref, dossier_ref, decision, issues, idempotency_key):
        self._key(idempotency_key)
        request = {"world_ref": world_ref, "dossier_ref": dossier_ref, "decision": decision, "issues": issues}

        def check(repo):
            _, revision = self._authorize(repo, principal, world_ref, capability="APPROVE", plane="WORLD")
            dossier = self.kernel.artifact(repo, dossier_ref, world_ref["work_id"], kind="WORLD_DOSSIER")
            require(dossier["created_by"] != principal.principal_id, "SELF_APPROVAL_DENIED",
                    "World preparation requires a distinct reviewer")
            require(dossier["payload"]["input_world_ref"] == world_ref, "HEAD_CONFLICT", "Dossier review cut differs")
            self._validate_dossier(repo, revision, dossier["payload"])
            if decision == "APPROVED":
                require(not dossier["payload"]["proposed_world_changes"]
                        and not any(q["blocking"] for q in dossier["payload"]["open_questions"]),
                        "WORLD_SETUP_INCOMPLETE", "Unaccepted changes or blocking world questions remain")
                require(not issues, "REVIEW_UNRESOLVED", "An approved dossier cannot retain unresolved issues")
            return revision

        with self.kernel.db.uow(write=False) as repo:
            check(repo)
            old = self.kernel._prior(repo, principal, world_ref["work_id"], "DOSSIER_REVIEW", idempotency_key, request)
            if old:
                return old
        report = {"schema_version": "2.1", "review_id": _id(), "input_world_ref": world_ref,
                  "dossier_ref": dossier_ref, "decision": decision, "issues": issues,
                  "reviewer_id": principal.principal_id, "review_basis": "EVIDENCE_BOUND_REVIEWER_ATTESTATION",
                  "world_effects_applied": 0}
        validate_contract("DossierReview", report, "planning")
        ref = self.kernel._blob(report)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            check(repo)
            repo.one("branches", {"branch_id": world_ref["branch_id"]}, lock="update")
            old = self.kernel._prior(repo, principal, world_ref["work_id"], "DOSSIER_REVIEW", idempotency_key, request)
            if old:
                return old
            require(self.kernel.head(repo, world_ref["work_id"], world_ref["branch_id"]) == world_ref,
                    "HEAD_CONFLICT", "Reassess the dossier against the current world")
            self.kernel._register_artifact(repo, ref, world_ref["work_id"], report, "DOSSIER_REVIEW", principal.principal_id)
            self.kernel._receipt(repo, principal, world_ref, "DOSSIER_REVIEW", idempotency_key, request, ref)
            repo.outbox("planning.world_reviewed", "artifact", ref["artifact_revision_id"],
                        {"review_ref": ref, "decision": decision, "world_ref": world_ref},
                        "dossier-review:" + ref["artifact_revision_id"])
        return ref

    def _validate_volume(self, repo, revision, contract):
        wid = revision["work_id"]
        require(set(contract["focus_subject_ids"]) <= revision["snapshot"]["entities"].keys(),
                "INVALID_EVIDENCE", "Volume focus must reference accepted identities")
        self._refs(repo, wid, contract["upstream_literary_refs"])
        work = repo.one("works", {"work_id": wid})
        for promise in contract["protected_commitments"]:
            require(promise["policy_ref"] in {work["policy_version"], work["policy_ref"]["sha256"]},
                    "VIEW_DENIED", "Protected commitments require an existing accepted policy")
            for evidence in promise["evidence_refs"]:
                if evidence["kind"] == "EVENT":
                    require(evidence["world_ref"]["work_id"] == wid, "INVALID_EVIDENCE", "Evidence belongs to another work")
                    self._events(revision, [evidence["event_ref"]])
                else:
                    self._refs(repo, wid, [evidence["artifact_ref"]])

    def save_volume_contract(self, principal, payload, idempotency_key):
        contract = validate_contract("VolumeContract", payload, "literary")
        return self._save(principal, contract["input_world_ref"], contract, "VOLUME_CONTRACT", idempotency_key,
                          lambda r, rev: self._validate_volume(r, rev, contract))

    def _validate_window(self, repo, revision, window, volume_contract_ref):
        contract = self.kernel.artifact(repo, volume_contract_ref, revision["work_id"], kind="VOLUME_CONTRACT")["payload"]
        require(window["volume_contract_revision_id"] == contract["contract_revision_id"],
                "INVALID_ARGUMENT", "Window names a different volume contract")
        require(window["status"] == "DRAFT", "INVALID_ARGUMENT", "External windows are candidates, not selected outcomes")
        require(point_key(window["story_interval"]["start"]) < point_key(window["story_interval"]["end"]),
                "INVALID_ARGUMENT", "Planning interval must be nonempty")
        require(set(window["scope_ids"] + window["focus_actor_ids"]) <= revision["snapshot"]["entities"].keys(),
                "INVALID_EVIDENCE", "Window scope references unknown identities")
        from novel_factory.domain.scheduling import state_from_revision
        require(set(window["process_ids"]) <= state_from_revision(revision)["processes"].keys(),
                "INVALID_EVIDENCE", "Window process has not been formally registered")
        self._events(revision, window["adopted_event_refs"])

    def save_window_plan(self, principal, payload, volume_contract_ref, idempotency_key):
        window = validate_contract("WindowPlan", payload, "literary")

        def check(repo, revision):
            self._validate_window(repo, revision, window, volume_contract_ref)

        # The explicit reference belongs in the immutable request, so changing
        # it under the same key cannot accidentally return a prior receipt.
        return self._save(principal, window["input_world_ref"], window, "WINDOW_PLAN", idempotency_key, check,
                          request_context={"volume_contract_ref": volume_contract_ref})

    def _validate_plan(self, repo, revision, plan, *, check_viability=True):
        validate_graph(plan)
        contract = self.kernel.artifact(repo, plan["volume_contract_ref"], revision["work_id"], kind="VOLUME_CONTRACT")["payload"]
        self._refs(repo, revision["work_id"], [plan["volume_contract_ref"]])
        require(contract["volume_id"] == plan["volume_id"], "INVALID_ARGUMENT", "Plan volume and contract differ")
        require(repo.ancestor(contract["input_world_ref"], plan["input_world_ref"]), "BRANCH_CHANGED",
                "Plan must derive from the volume contract's accepted branch")
        if plan["prior_plan_ref"]:
            prior = self.kernel.artifact(repo, plan["prior_plan_ref"], revision["work_id"], kind="PLAN_REVISION")["payload"]
            require(prior["plan_id"] == plan["plan_id"] and prior["volume_id"] == plan["volume_id"],
                    "INVALID_ARGUMENT", "Plan lineage changed identity")
            require(prior["volume_contract_ref"] == plan["volume_contract_ref"], "PROTECTED_COMMITMENT_CHANGED",
                    "A rolling plan cannot silently replace its volume contract")
            require(repo.ancestor(prior["input_world_ref"], plan["input_world_ref"]), "BRANCH_CHANGED",
                    "Plan revisions cannot silently cross world branches")
            previous = {n["node_id"]: n for n in prior["nodes"]}
            current = {n["node_id"]: n for n in plan["nodes"]}
            protected = set(prior["published_prefix_node_ids"]) | {n["node_id"] for n in prior["nodes"] if n["status"] == "REALIZED"}
            require(set(previous) <= current.keys(), "PLAN_HISTORY_LOSS", "Keep abandoned/failed nodes in later plan revisions")
            require(prior["published_prefix_node_ids"] == plan["published_prefix_node_ids"]
                    and all(current.get(key) == previous[key] for key in protected),
                    "PUBLISHED_PREFIX_CONFLICT", "Accepted outcomes and published prefix cannot be changed by planning")
        entities = revision["snapshot"]["entities"]
        for node in plan["nodes"]:
            require(set(node["subject_ids"]) <= entities.keys(), "INVALID_EVIDENCE", "Plan node uses unknown subjects")
            self._events(revision, node["fulfillment_event_refs"])
            for condition in node["hard_preconditions"]:
                require(all(condition[field] in entities for field in
                            ("subject_id", "account_id", "resource_id", "actor_id", "rule_id") if field in condition),
                        "INVALID_EVIDENCE", "Planning precondition references unknown identities")
        if check_viability:
            impact = plan_impacts(repo, revision, plan, include_declared_blocks=True)
            unavailable = set(impact["blocked"]) | set(impact["required_review"])
            require(not any(node["status"] == "VIABLE" and node["node_id"] in unavailable for node in plan["nodes"]),
                    "PLAN_PRECONDITION_FAILED", "A viable plan node has a broken or unresolved hard prerequisite")

    def save_plan(self, principal, payload, idempotency_key, *, editorial=False):
        plan = validate_contract("PlanRevision", payload, "planning")

        def authorize(repo):
            wr = plan["input_world_ref"]
            grant = self.kernel.authorize(repo, principal, wr["work_id"], "ARTIFACT_WRITE", wr["branch_id"])
            require_plan_evidence_planes(grant, plan)

        return self._save(principal, plan["input_world_ref"], plan, "PLAN_REVISION", idempotency_key,
                          lambda r, rev: self._validate_plan(r, rev, plan), authorize_request=authorize, editorial=editorial)

    def preview_plan(self, principal, payload, *, editorial=False):
        """Check a candidate against its declared world cut before any adoption."""
        plan = validate_contract("PlanRevision", payload, "planning")
        world = plan["input_world_ref"]
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            grant, revision = self._authorize(repo, principal, world, capability="PLAN_READ", editorial=editorial)
            require("WORLD" in grant["planes"] and grant["actor_id"] is None,
                    "VIEW_DENIED", "World facts must be authorized for plan consistency checks")
            require_plan_evidence_planes(grant, plan)
            self._validate_plan(repo, revision, plan, check_viability=False)
            snapshot, selection = revision["snapshot"], revision["selection"]
            active_ref = self.selected_plan(repo, world, plan["volume_id"])
            conditions = [(node, condition) for node in plan["nodes"] if node["status"] not in {"REALIZED", "ABANDONED"}
                          for condition in node["hard_preconditions"]]
            evaluate = planning_condition_check(repo, revision, (condition for _, condition in conditions))
            statuses = {id(condition): evaluate(condition) for _, condition in conditions}
            impact = affected_nodes(plan, snapshot, selection, include_declared_blocks=True,
                                    evaluate=lambda condition: statuses[id(condition)])
            checks = []
            findings = []
            for node, condition in conditions:
                status = statuses[id(condition)]
                result = {"node_id": node["node_id"], "condition": condition, "status": status}
                if status != "SATISFIED":
                    findings.append(result)
                outcome = {"BROKEN": "CONFLICT", "UNRESOLVED": "EVIDENCE_GAP", "SATISFIED": "SUPPORTED"}[status]
                if status == "SATISFIED" and condition.get("intent") == "INTENTIONAL_MISBELIEF":
                    outcome = "INTENTIONAL_MISBELIEF"
                checks.append({**result, "outcome": outcome})
            viable = {node["node_id"] for node in plan["nodes"] if node["status"] == "VIABLE"}
            unsupported = set(impact["blocked"]) | set(impact["required_review"])
            subject_ids = {condition[name] for _, condition in conditions
                           for name in ("subject_id", "actor_id", "rule_id", "account_id", "resource_id") if name in condition}
            subject_ids.update(value["entity_id"] for _, condition in conditions
                               if (value := condition.get("expected_value", {})).get("kind") == "ENTITY")
            return {
                "world_ref": world, "candidate_sha256": fingerprint(plan), "selected_plan_ref": active_ref,
                "head_moved": self.kernel.head(repo, world["work_id"], world["branch_id"]) != world,
                "selection_moved": active_ref != plan["prior_plan_ref"],
                "impact": impact, "findings": findings, "checks": checks,
                "node_titles": {node["node_id"]: node["goal"] for node in plan["nodes"]},
                "subject_names": {identifier: snapshot["entities"][identifier]["name"] for identifier in sorted(subject_ids)
                                  if identifier in snapshot["entities"]},
                "invalid_viability_claims": sorted(unsupported & viable),
                "world_effects_applied": 0,
            }

    def get_plan(self, principal, work_id, plan_ref):
        """Privileged PLAN read. Character actors cannot use this evidence path."""
        with self.kernel.db.uow(write=False) as repo:
            self.kernel.authorize(repo, principal, work_id, "PLAN_READ")
            row = self.kernel.artifact(repo, plan_ref, work_id, kind="PLAN_REVISION")
            grant, _ = self._authorize(repo, principal, row["payload"]["input_world_ref"], capability="PLAN_READ")
            require_plan_evidence_planes(grant, row["payload"])
            return deepcopy(row["payload"])

    @staticmethod
    def selection_key(volume_id):
        return "PLAN:" + volume_id

    @staticmethod
    def branch_selection_key(world_ref, volume_id, kind="PLAN"):
        return f"{kind}:{world_ref['branch_id']}:{volume_id}"

    def _planning_selection(self, repo, wr, volume_id, kind):
        work = wr["work_id"]
        current = repo.one("selections", {"work_id": work,
                                          "selection_kind": self.branch_selection_key(wr, volume_id, kind)})
        if current:
            return current["artifact_ref"]
        legacy = repo.one("selections", {"work_id": work, "selection_kind": self.selection_key(volume_id)})
        if not legacy:
            return None
        plan_ref = legacy["artifact_ref"]
        plan = self.kernel.artifact(repo, plan_ref, work, kind="PLAN_REVISION")["payload"]
        if plan["input_world_ref"]["branch_id"] != wr["branch_id"] or plan["volume_id"] != volume_id:
            return None
        if kind == "PLAN":
            return plan_ref
        if repo.one("selections", {"work_id": work,
                                   "selection_kind": self.branch_selection_key(wr, volume_id)}):
            return None
        old_manifest = repo.one("selections", {"work_id": work, "selection_kind": f"PLAN_MANIFEST:{volume_id}"})
        if old_manifest and old_manifest["artifact_ref"]["sha256"] == fingerprint(future_manifest(plan, plan_ref)):
            return old_manifest["artifact_ref"]
        return None

    def selected_plan(self, repo, world_ref, volume_id):
        return self._planning_selection(repo, world_ref, volume_id, "PLAN")

    def selected_manifest(self, repo, world_ref, volume_id):
        return self._planning_selection(repo, world_ref, volume_id, "PLAN_MANIFEST")

    def _select(self, repo, wr, name, ref):
        old = repo.one("selections", {"work_id": wr["work_id"], "selection_kind": name})
        if old:
            repo.change("selections", {"work_id": wr["work_id"], "selection_kind": name},
                        {"artifact_ref": ref, "epoch": old["epoch"] + 1})
        else:
            repo.add("selections", {"work_id": wr["work_id"], "selection_kind": name, "artifact_ref": ref, "epoch": 1})

    def review_independent_windows(self, reviewer, world_ref, candidate_ref, selected_ref, reason, idempotency_key):
        """An independent PLAN reviewer attests the literary relation of two exact patches."""
        from novel_factory.application.plan_independence import compose_independent
        require(isinstance(reason, str) and 0 < len(reason.strip()) <= 10000,
                "INVALID_ARGUMENT", "Record why the literary meanings can coexist")
        with self.kernel.db.uow(write=False) as repo:
            grant, _ = self._authorize(repo, reviewer, world_ref, capability="APPROVE")
            epoch = grant["epoch"]
        payload = {"reviewer_grant_id": reviewer.grant_id, "grant_epoch": epoch, "world_ref": world_ref,
                   "candidate_ref": candidate_ref, "selected_ref": selected_ref, "reason": reason}

        def validate(repo, revision):
            work = world_ref["work_id"]
            a, b = [self.kernel.artifact(repo, ref, work, kind="PLAN_REVISION")
                    for ref in (candidate_ref, selected_ref)]
            require(reviewer.principal_id not in {a["created_by"], b["created_by"]}, "VIEW_DENIED",
                    "The two candidate authors cannot certify their own literary independence")
            original = a["payload"]["prior_plan_ref"]
            selected = self.selected_plan(repo, world_ref, a["payload"]["volume_id"])
            require(original and selected == selected_ref and
                    a["payload"]["input_world_ref"] == world_ref and self.kernel.head(repo, work, world_ref["branch_id"]) == world_ref,
                    "PLAN_SELECTION_CONFLICT", "Review the two current selections on their frozen world")
            compose_independent(self.kernel, repo, world_ref, original, a["payload"], selected_ref)

        def authorize(repo):
            current, _ = self._authorize(repo, reviewer, world_ref, capability="APPROVE")
            require(current["epoch"] == epoch, "VIEW_DENIED", "Review grant changed")

        return self._save(reviewer, world_ref, payload, "PLAN_INDEPENDENCE_REVIEW", idempotency_key, validate,
                          authorize_request=authorize)

    def adopt_plan(self, principal, world_ref, plan_ref, expected_plan_ref, idempotency_key, *, rolling_review_ref=None, preserve_independent=False, independence_review_ref=None):
        """Select an exact candidate with CAS; return a UnifiedQuery PLAN cut."""
        self._key(idempotency_key)
        request = {"world_ref": world_ref, "plan_ref": plan_ref, "expected_plan_ref": expected_plan_ref}
        require(type(preserve_independent) is bool, "INVALID_ARGUMENT", "Invalid plan composition policy")
        if preserve_independent:
            request["preserve_independent"] = True
        if independence_review_ref is not None:
            validate_contract("ArtifactRef", independence_review_ref)
            request["independence_review_ref"] = independence_review_ref
        if rolling_review_ref is not None:
            request["rolling_review_ref"] = rolling_review_ref
        with self.kernel.db.uow(write=False) as repo:
            adopter_grant, revision = self._authorize(repo, principal, world_ref, capability="APPROVE")
            old = self.kernel._prior(repo, principal, world_ref["work_id"], "PLAN_ADOPT", idempotency_key, request)
            if old:
                return old
            plan = self.kernel.artifact(repo, plan_ref, world_ref["work_id"], kind="PLAN_REVISION")["payload"]
            require(plan["input_world_ref"] == world_ref, "HEAD_CONFLICT", "Adoption requires the exact candidate's world cut")
            require_plan_evidence_planes(adopter_grant, plan)
            self._validate_plan(repo, revision, plan)
        manifest = future_manifest(plan, plan_ref)
        validate_contract("PlanManifest", manifest, "kernel")
        manifest_ref = self.kernel._blob(manifest)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            # Work -> branch is the kernel's common lock order. The work lock
            # covers the first-selection absence race as well as later CAS.
            repo.one("works", {"work_id": world_ref["work_id"]}, lock="update")
            adopter_grant, revision = self._authorize(repo, principal, world_ref, capability="APPROVE")
            branch = repo.one("branches", {"branch_id": world_ref["branch_id"]}, lock="update")
            old = self.kernel._prior(repo, principal, world_ref["work_id"], "PLAN_ADOPT", idempotency_key, request)
            if old:
                return old
            require(not branch["author_archived"], "BRANCH_ARCHIVED", "Open the archived branch before adopting a plan")
            require(self.kernel.head(repo, world_ref["work_id"], world_ref["branch_id"]) == world_ref,
                    "HEAD_CONFLICT", "World changed before plan adoption")
            require_plan_evidence_planes(adopter_grant, plan)
            self._validate_plan(repo, revision, plan)
            key = self.selection_key(plan["volume_id"])
            selected_ref = self.selected_plan(repo, world_ref, plan["volume_id"])
            require(plan["prior_plan_ref"] == expected_plan_ref, "PLAN_SELECTION_CONFLICT",
                    "Candidate does not descend from the expected active plan")
            compose = selected_ref != expected_plan_ref
            require(not compose or (preserve_independent and selected_ref and expected_plan_ref),
                    "PLAN_SELECTION_CONFLICT", "Selected plan changed; review the new selection")
            from novel_factory.application.rolling_plans import RollingPlanning
            rolling = RollingPlanning(self.kernel).finalize_adoption(
                repo, world_ref, plan, plan_ref, rolling_review_ref, composing=compose)
            composed_from = None
            if compose:
                from novel_factory.application.plan_independence import compose_independent
                window_ids = ()
                if rolling:
                    cp = self.kernel.artifact(repo, rolling["change_point_ref"], world_ref["work_id"],
                                              kind="CHANGE_POINT")["payload"]
                    window_ids = cp["node_ids"]
                # Structural checks cannot certify the meaning of a prose goal.
                # Preserve the candidate unless a separate reviewer saw this exact pair.
                if independence_review_ref is None:
                    # Run the deterministic overlap proof even without a literary decision.
                    compose_independent(self.kernel, repo, world_ref, expected_plan_ref, plan,
                                        selected_ref, window_ids=window_ids)
                    require(False, "REVIEW_REQUIRED", "Independent literary review of both patches is required")
                opinion = self.kernel.artifact(repo, independence_review_ref, world_ref["work_id"],
                                               kind="PLAN_INDEPENDENCE_REVIEW")
                from novel_factory.application.authorization import Principal
                signed = opinion["payload"]
                reviewer = Principal(signed["reviewer_grant_id"], opinion["created_by"])
                grant, _ = self._authorize(repo, reviewer, world_ref, capability="APPROVE")
                require(grant["epoch"] == signed["grant_epoch"] and signed["world_ref"] == world_ref
                        and signed["candidate_ref"] == plan_ref and signed["selected_ref"] == selected_ref,
                        "REVIEW_REQUIRED", "Independent review is stale or references different selections")
                composed_from = {"candidate_ref": plan_ref, "base_plan_ref": expected_plan_ref,
                                 "selected_parent_ref": selected_ref}
                plan = compose_independent(self.kernel, repo, world_ref, expected_plan_ref,
                                           plan, selected_ref, window_ids=window_ids)
                require_plan_evidence_planes(adopter_grant, plan)
                self._validate_plan(repo, revision, plan)
                plan_ref = self.kernel._blob(plan)
                self.kernel._register_artifact(repo, plan_ref, world_ref["work_id"], plan,
                                               "PLAN_REVISION", principal.principal_id)
                manifest = future_manifest(plan, plan_ref)
                validate_contract("PlanManifest", manifest, "kernel")
                manifest_ref = self.kernel._blob(manifest)
                expected_plan_ref = selected_ref
            previous = self.kernel.artifact(repo, expected_plan_ref, world_ref["work_id"], kind="PLAN_REVISION")["payload"] if expected_plan_ref else None
            previous_nodes = {n["node_id"]: n for n in previous["nodes"]} if previous else {}
            changed = [n["node_id"] for n in plan["nodes"] if previous_nodes.get(n["node_id"]) != n]
            if previous:
                current_ids = {n["node_id"] for n in plan["nodes"]}
                changed.extend(sorted(previous_nodes.keys() - current_ids))
                def incoming(edges):
                    return {(e["source_node_id"], e["target_node_id"], e["kind"]) for e in edges}
                changed_edges = incoming(previous["dependencies"]) ^ incoming(plan["dependencies"])
                changed_policy = {target for _, target, _ in changed_edges}
                changed_policy.update(set(plan["published_prefix_node_ids"]) ^ set(previous["published_prefix_node_ids"]))
                changed.extend(sorted(changed_policy - set(changed)))
            self.kernel._register_artifact(repo, manifest_ref, world_ref["work_id"], manifest, "PLAN_MANIFEST", principal.principal_id)
            self._select(repo, world_ref, self.branch_selection_key(world_ref, plan["volume_id"]), plan_ref)
            self._select(repo, world_ref, self.branch_selection_key(world_ref, plan["volume_id"], "PLAN_MANIFEST"), manifest_ref)
            keys = {"ARTIFACT_SELECTION:" + key, "ARTIFACT_SELECTION:PLAN_MANIFEST:" + plan["volume_id"]}
            keys.update("ARTIFACT_SELECTION:PLAN_NODE:" + plan["volume_id"] + ":" + node for node in changed)
            scopes = repo.scope_map(world_ref["work_id"], world_ref["branch_id"])
            if keys - scopes.keys():
                keys.add("SCOPE_REGISTRY:world")
            updated = repo.bump(world_ref["work_id"], world_ref["branch_id"], keys)
            for scope in sorted(keys):
                repo.add("invalidations", {"invalidation_id": _id(), **world_ref, "scope_key": scope, "version": updated[scope]})
            fenced = []
            for dependency in repo.many("dependencies", {"work_id": world_ref["work_id"], "branch_id": world_ref["branch_id"], "scope_key": list(keys), "owner_type": "planning_task"}):
                task_id, generation = dependency["owner_id"].rsplit(":", 1)
                task = repo.one("tasks", {"task_id": task_id}, lock="update")
                if task and task["generation"] == int(generation) and task["state"] in {"READY", "RUNNING", "RESULT_STORED", "VALIDATING", "WAITING_REVIEW"}:
                    repo.change("tasks", {"task_id": task_id}, {"state": "STALE", "lease_expiry": None, "updated_at": repo.now()})
                    self.kernel.tasks._emit(repo.conn, task_id, task["generation"], "STALE")
                    fenced.append(task_id)
            for entry in repo.many("dependencies", {"work_id": world_ref["work_id"], "branch_id": world_ref["branch_id"],
                                                     "owner_type": "scene_task", "scope_key": list(keys)}):
                task = repo.one("tasks", {"task_id": entry["owner_id"]}, lock="update")
                if task and task["state"] in {"BLOCKED", "READY", "RUNNING", "RESULT_STORED", "VALIDATING", "WAITING_REVIEW"}:
                    repo.change("tasks", {"task_id": task["task_id"]}, {"state": "STALE", "lease_owner": None,
                                "lease_expiry": None, "updated_at": repo.now()})
                    self.kernel.tasks._emit(repo.conn, task["task_id"], task["generation"], "STALE")
                    fenced.append(task["task_id"])
            result = {"plan_ref": plan_ref, "plan_manifest_ref": manifest_ref, "world_ref": world_ref,
                      "knowledge_cut": {"plane": "PLAN", "plan_manifest_ref": manifest_ref},
                      "changed_node_ids": changed, "fenced_task_ids": sorted(set(fenced)), "world_effects_applied": 0,
                      "selection_scope": "ARTIFACT_SELECTION:" + key, "selection_epoch": updated["ARTIFACT_SELECTION:" + key]}
            if composed_from:
                result["composed_from"] = composed_from
                result["independence_review_ref"] = independence_review_ref
            if rolling:
                result.update(rolling)
                self._select(repo, world_ref, self.branch_selection_key(world_ref, plan["volume_id"], "WINDOW_PLAN"), rolling["window_ref"])
            self.kernel._receipt(repo, principal, world_ref, "PLAN_ADOPT", idempotency_key, request, result)
            if expected_plan_ref:
                from novel_factory.application.conflict_resolution import record_adopted_window
                record_adopted_window(repo, world_ref, request["plan_ref"], plan_ref)
            repo.outbox("planning.selected", "volume", plan["volume_id"], result,
                        "plan-selection:" + plan_ref["artifact_revision_id"])
        return result

    def replan(self, principal, payload, idempotency_key):
        """Create a candidate local revision; an authorized editor adopts it separately."""
        request = validate_contract("ReplanRequest", payload, "planning")
        wr = request["input_world_ref"]
        self._key(idempotency_key)
        with self.kernel.db.uow(write=False) as repo:
            grant, revision = self._authorize(repo, principal, wr)
            old = self.kernel._prior(repo, principal, wr["work_id"], "PLAN_REPLAN", idempotency_key, request)
            if old:
                return old
            prior = self.kernel.artifact(repo, request["prior_plan_ref"], wr["work_id"], kind="PLAN_REVISION")["payload"]
            require(repo.ancestor(prior["input_world_ref"], wr), "BRANCH_CHANGED", "Replan requires a successor on the same accepted branch")
            require_plan_evidence_planes(grant, prior)
            for node in prior["nodes"]:
                self._events(revision, node["fulfillment_event_refs"])
            impact = plan_impacts(repo, revision, prior)
            require(impact["affected"], "NO_REPLAN_IMPACT", "No affected prerequisites justify this local replan")
            plan = replan_nodes(prior, impact, request["replacements"], request["additional_nodes"], request["additional_dependencies"])
            plan.update(plan_revision_id=_id(), input_world_ref=wr, prior_plan_ref=request["prior_plan_ref"], decision=request["decision"])
            validate_contract("PlanRevision", plan, "planning")
            require_plan_evidence_planes(grant, plan)
            self._validate_plan(repo, revision, plan)
        plan_ref = self.kernel._blob(plan)
        report = {"schema_version": "2.1", "prior_plan_ref": request["prior_plan_ref"], "new_plan_ref": plan_ref,
                  "input_world_ref": wr, "directly_broken_node_ids": impact["direct"], "affected_node_ids": impact["affected"],
                  "preserved_node_ids": [n["node_id"] for n in prior["nodes"] if n["node_id"] not in impact["affected"]],
                  "review_node_ids": impact["review"], "replaced_node_ids": [n["node_id"] for n in request["replacements"]],
                  "world_effects_applied": 0}
        validate_contract("ReplanReport", report, "planning")
        report_ref = self.kernel._blob(report)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            grant, revision = self._authorize(repo, principal, wr)
            repo.one("branches", {"branch_id": wr["branch_id"]}, lock="update")
            old = self.kernel._prior(repo, principal, wr["work_id"], "PLAN_REPLAN", idempotency_key, request)
            if old:
                return old
            require_plan_evidence_planes(grant, plan)
            self._validate_plan(repo, revision, plan)
            self.kernel._register_artifact(repo, plan_ref, wr["work_id"], plan, "PLAN_REVISION", principal.principal_id)
            self.kernel._register_artifact(repo, report_ref, wr["work_id"], report, "REPLAN_REPORT", principal.principal_id)
            result = {"plan_ref": plan_ref, "report_ref": report_ref, "report": report}
            self.kernel._receipt(repo, principal, wr, "PLAN_REPLAN", idempotency_key, request, result)
            repo.outbox("planning.replanned", "volume", plan["volume_id"], {**result, "world_ref": wr},
                        "replan:" + plan_ref["artifact_revision_id"])
        return result

    def bind_task(self, principal, task_id, generation, plan_ref, node_ids, idempotency_key):
        """Bind node selection guards before a task runs semantic production.

        Unchanged nodes keep valid qualifications across unrelated replans.
        Any changed selected node synchronously fences its dependent tasks in
        the same selection transaction; late outputs remain auditable via P1.
        """
        self._key(idempotency_key)
        validate_contract("UUID", task_id)
        validate_contract("ArtifactRef", plan_ref)
        require(type(generation) is int and generation > 0, "INVALID_ARGUMENT", "Invalid task generation")
        require(isinstance(node_ids, list) and 0 < len(node_ids) <= 200, "INVALID_ARGUMENT", "Invalid plan node binding")
        for node_id in node_ids:
            validate_contract("UUID", node_id)
        request = {"task_id": task_id, "generation": generation, "plan_ref": plan_ref, "node_ids": sorted(set(node_ids))}
        with self.kernel.db.uow(write=False) as repo:
            task, grant = self.kernel._task_owner(repo, principal, task_id, "READ")
            check_profile(grant, "PLAN")
            task_input = repo.one("task_inputs", {"task_id": task_id, "generation": generation})
            require(task_input is not None and task["generation"] == generation,
                    "STALE_GENERATION", "Task generation is not current")
            wr = task_input["spec"]["world_ref"]
            plan = self.kernel.artifact(repo, plan_ref, wr["work_id"], kind="PLAN_REVISION")["payload"]
            keys = ["ARTIFACT_SELECTION:PLAN_NODE:" + plan["volume_id"] + ":" + node for node in request["node_ids"]]
            scopes = repo.scope_map(wr["work_id"], wr["branch_id"])
            payload = {"schema_version": "2.1", "task_id": task_id, "generation": generation, "plan_ref": plan_ref,
                       "node_ids": request["node_ids"], "scope_versions": [{"scope_key": key, "version": scopes.get(key, 0)} for key in keys]}
        validate_contract("PlanTaskBinding", payload, "planning")
        ref = self.kernel._blob(payload)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            repo.one("works", {"work_id": wr["work_id"]}, lock="update")
            self._authorize(repo, principal, wr, capability="READ")
            old = self.kernel._prior(repo, principal, wr["work_id"], "PLAN_BIND_TASK", idempotency_key, request)
            if old:
                return old
            task = self.kernel.tasks.guard_task(repo.conn, task_id, generation)
            spec = repo.one("task_inputs", {"task_id": task_id, "generation": generation})["spec"]
            require(plan_ref in spec["input_artifacts"], "VIEW_DENIED", "Plan is not an immutable task input")
            require(plan["input_world_ref"] == wr, "TASK_REBIND_REQUIRED", "Plan and task must pin the same world")
            current = self.selected_plan(repo, wr, plan["volume_id"])
            require(current == plan_ref, "PLAN_SELECTION_CONFLICT", "Plan is not selected")
            known = {n["node_id"] for n in plan["nodes"]}
            require(request["node_ids"] and set(request["node_ids"]) <= known, "INVALID_ARGUMENT", "Task binding uses unknown plan nodes")
            owner_id = task_id + ":" + str(generation)
            existing = repo.many("dependencies", {"owner_type": "planning_task", "owner_id": owner_id, "work_id": wr["work_id"]})
            require(not existing, "TASK_REBIND_REQUIRED", "Task generation already has immutable plan guards")
            scopes = repo.scope_map(wr["work_id"], wr["branch_id"])
            require(all(scopes.get(s["scope_key"], 0) == s["version"] for s in payload["scope_versions"]),
                    "PLAN_SELECTION_CONFLICT", "Plan node selection changed during binding")
            self.kernel._register_artifact(repo, ref, wr["work_id"], payload, "PLAN_TASK_BINDING", principal.principal_id)
            selection_kind = "PLAN_TASK:" + task_id + ":" + str(generation)
            require(repo.one("selections", {"work_id": wr["work_id"], "selection_kind": selection_kind}) is None,
                    "TASK_REBIND_REQUIRED", "Task generation already selected a plan binding")
            repo.add("selections", {"work_id": wr["work_id"], "selection_kind": selection_kind, "artifact_ref": ref, "epoch": 1})
            for scope in payload["scope_versions"]:
                repo.add("dependencies", {"dependency_id": _id(), "work_id": wr["work_id"], "branch_id": wr["branch_id"],
                    "owner_type": "planning_task", "owner_id": owner_id, "scope_key": scope["scope_key"],
                    "observed_version": scope["version"], "dependency_kind": "ARTIFACT_SELECTION"})
            from .semantic_dependencies import record_plan
            record_plan(repo, self.kernel.revision(repo, wr), task, payload, plan,
                        self.kernel.head(repo, wr["work_id"], wr["branch_id"])["world_revision_id"])
            self.kernel._receipt(repo, principal, wr, "PLAN_BIND_TASK", idempotency_key, request, ref)
        return ref

    def bind_task_for_controller(self, principal, task_id, generation, plan_ref, node_ids, idempotency_key):
        """Freeze a writer's plan guards without granting it PLAN visibility.

        Only an ADMIN may authorize another principal's immutable execution.
        The target keeps its own live grant, input cut and task provenance.
        """
        from novel_factory.application.authorization import Principal
        self._key(idempotency_key)
        request = {"task_id": task_id, "generation": generation, "plan_ref": plan_ref, "node_ids": sorted(set(node_ids))}

        def check(repo):
            task = repo.one("tasks", {"task_id": task_id})
            require(task is not None, "VIEW_DENIED", "Task unavailable")
            self.kernel.authorize(repo, principal, task["work_id"], "ADMIN", task["branch_id"])
            target = Principal(task["grant_id"], task["principal_id"])
            grant = self.kernel.authorize(repo, target, task["work_id"], "ARTIFACT_WRITE", task["branch_id"])
            require(grant["role_id"] in {"writer", "volume_director", "control_operator"}, "VIEW_DENIED", "Role is outside controlled writing")
            task = self.kernel.tasks.guard_task(repo.conn, task_id, generation)
            spec = repo.one("task_inputs", {"task_id": task_id, "generation": generation})["spec"]
            context = repo.one("contexts", {"context_bundle_id": task["context_bundle_id"]})
            require(context["read_cut"]["permission_epoch"] == grant["epoch"], "VIEW_DENIED", "Target task authorization changed")
            wr = spec["world_ref"]
            self._authorize(repo, principal, wr, capability="ADMIN")
            require(plan_ref in spec["input_artifacts"], "VIEW_DENIED", "Plan is absent from fixed target input")
            plan = self.kernel.artifact(repo, plan_ref, wr["work_id"], kind="PLAN_REVISION")["payload"]
            require(plan["input_world_ref"] == wr, "TASK_REBIND_REQUIRED", "Target plan and task world cuts differ")
            current = self.selected_plan(repo, wr, plan["volume_id"])
            require(current == plan_ref, "PLAN_SELECTION_CONFLICT", "Target plan is no longer selected")
            require(request["node_ids"] and set(request["node_ids"]) <= {n["node_id"] for n in plan["nodes"]},
                    "INVALID_ARGUMENT", "Target plan nodes are unavailable")
            return task, wr, plan

        with self.kernel.db.uow(write=False) as repo:
            task, wr, plan = check(repo)
            old = self.kernel._prior(repo, principal, wr["work_id"], "PLAN_BIND_CONTROLLED_TASK", idempotency_key, request)
            if old:
                return old
            scopes = repo.scope_map(wr["work_id"], wr["branch_id"])
            keys = ["ARTIFACT_SELECTION:PLAN_NODE:" + plan["volume_id"] + ":" + n for n in request["node_ids"]]
        payload = validate_contract("PlanTaskBinding", {"schema_version": "2.1", "task_id": task_id, "generation": generation,
            "plan_ref": plan_ref, "node_ids": request["node_ids"],
            "scope_versions": [{"scope_key": key, "version": scopes.get(key, 0)} for key in keys]}, "planning")
        ref = self.kernel._blob(payload)
        with self.kernel.objects.lock(), self.kernel.db.uow() as repo:
            repo.one("works", {"work_id": wr["work_id"]}, lock="update")
            task, wr, plan = check(repo)
            old = self.kernel._prior(repo, principal, wr["work_id"], "PLAN_BIND_CONTROLLED_TASK", idempotency_key, request)
            if old:
                return old
            key = "PLAN_TASK:" + task_id + ":" + str(generation)
            require(repo.one("selections", {"work_id": wr["work_id"], "selection_kind": key}) is None,
                    "TASK_REBIND_REQUIRED", "Target generation already has immutable plan guards")
            current = repo.scope_map(wr["work_id"], wr["branch_id"])
            require(all(current.get(s["scope_key"], 0) == s["version"] for s in payload["scope_versions"]),
                    "PLAN_SELECTION_CONFLICT", "Plan guard changed during binding")
            self.kernel._register_artifact(repo, ref, wr["work_id"], payload, "PLAN_TASK_BINDING", principal.principal_id)
            repo.add("selections", {"work_id": wr["work_id"], "selection_kind": key, "artifact_ref": ref, "epoch": 1})
            for scope in payload["scope_versions"]:
                repo.add("dependencies", {"dependency_id": _id(), "work_id": wr["work_id"], "branch_id": wr["branch_id"],
                    "owner_type": "planning_task", "owner_id": task_id + ":" + str(generation), "scope_key": scope["scope_key"],
                    "observed_version": scope["version"], "dependency_kind": "ARTIFACT_SELECTION"})
            validate_task_plan_binding(repo, self.kernel, task)
            from .semantic_dependencies import record_plan
            record_plan(repo, self.kernel.revision(repo, wr), task, payload, plan,
                        self.kernel.head(repo, wr["work_id"], wr["branch_id"])["world_revision_id"])
            self.kernel._receipt(repo, principal, wr, "PLAN_BIND_CONTROLLED_TASK", idempotency_key, request, ref)
        return ref
