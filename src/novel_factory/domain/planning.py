"""Conditional planning over an explicit immutable world projection.

The functions here never apply effects. VIABLE means that the stated
prerequisites hold at the input cut, not that a proposed future has occurred.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from decimal import Decimal

from novel_factory.domain.errors import DomainError
from novel_factory.domain.reducer import lifecycle_at, resource_at, state_at
from novel_factory.domain.temporal import contains, point_key


def _require(condition, code, message):
    if not condition:
        raise DomainError(code, message)


def validate_graph(plan):
    nodes = {node["node_id"]: node for node in plan["nodes"]}
    _require(len(nodes) == len(plan["nodes"]), "INVALID_ARGUMENT", "Plan node identities repeat")
    _require(set(plan["published_prefix_node_ids"]) <= nodes.keys(), "INVALID_ARGUMENT",
             "Published prefix references an unknown plan node")
    successors = {key: [] for key in nodes}
    incoming = dict.fromkeys(nodes, 0)
    seen = set()
    for edge in plan["dependencies"]:
        source, target = edge["source_node_id"], edge["target_node_id"]
        _require(source in nodes and target in nodes and source != target, "INVALID_ARGUMENT",
                 "Plan dependency has an invalid endpoint")
        identity = (source, target, edge["kind"])
        _require(identity not in seen, "INVALID_ARGUMENT", "Plan dependency repeats")
        seen.add(identity)
        if edge["kind"] == "HARD_PREREQUISITE":
            successors[source].append(target)
            incoming[target] += 1
    roots = deque(node for node, count in incoming.items() if count == 0)
    visited = 0
    while roots:
        visited += 1
        for target in successors[roots.popleft()]:
            incoming[target] -= 1
            if incoming[target] == 0:
                roots.append(target)
    _require(visited == len(nodes), "PLAN_CYCLE", "Hard plan prerequisites contain a cycle")
    selected = [o for o in plan["decision"]["considered_options"] if o["disposition"] == "SELECTED"]
    _require(len(selected) == 1, "INVALID_ARGUMENT", "A planning decision selects exactly one option")
    option_ids = [o["option_id"] for o in plan["decision"]["considered_options"]]
    _require(len(option_ids) == len(set(option_ids)), "INVALID_ARGUMENT", "Decision option identities repeat")


def _covered(frontiers, subjects, at):
    return all(subject in frontiers and point_key(at) < point_key(frontiers[subject]) for subject in subjects)


def _event_before(selection, event, order, before):
    selected = selection.get(event["occurrence_id"])
    if selected and selected != event["event_version_id"]:
        return "BROKEN"
    if not selected or not order:
        return "UNRESOLVED"
    if order["kind"] == "EXACT":
        return "SATISFIED" if point_key(order["at"]) < point_key(before) else "BROKEN"
    if order["kind"] == "BOUNDED":
        if point_key(order["latest"]) < point_key(before):
            return "SATISFIED"
        if point_key(order["earliest"]) >= point_key(before):
            return "BROKEN"
    return "UNRESOLVED"


def _state_equals(answer, expected, *, members=False):
    if answer["value_status"] == "UNRESOLVED":
        return "UNRESOLVED"
    value = answer["data"]
    if members and isinstance(value, list):
        return "SATISFIED" if any(row["object_value"] == expected for row in value) else "BROKEN"
    return "SATISFIED" if answer["value_status"] == "VALUE" and value == expected else "BROKEN"


def _belief_result(snapshot, condition, frontiers):
    subject, actor, at = (condition[key] for key in ("subject_id", "actor_id", "at"))
    if not _covered(frontiers, (subject, actor), at):
        return "UNRESOLVED"
    predicate, expected = condition["predicate"], condition["expected_value"]
    attribution = _state_equals(state_at(snapshot, subject, predicate, at, actor_id=actor, known_at=at), expected)
    if attribution != "SATISFIED":
        return attribution
    truth = _state_equals(state_at(snapshot, subject, predicate, at), expected, members=True)
    if truth == "UNRESOLVED":
        return truth
    mistaken = condition["intent"] == "INTENTIONAL_MISBELIEF"
    return "SATISFIED" if mistaken == (truth == "BROKEN") else "BROKEN"


def _rule_result(snapshot, condition, frontiers):
    subject, rule, at = (condition[key] for key in ("subject_id", "rule_id", "at"))
    if not _covered(frontiers, (subject, rule), at):
        return "UNRESOLVED"
    history = [row for row in snapshot["relations"] if row["plane"] == "WORLD"
               and row["subject_id"] == subject and row["predicate"] == "governed_by"
               and row["object_value"] == {"kind": "ENTITY", "entity_id": rule}]
    if not history:
        return "UNRESOLVED"
    return "SATISFIED" if any(contains(row["valid_time"], at) for row in history) else "BROKEN"


def condition_result(condition, snapshot, selection, *, frontiers=None, event_times=None):
    """SATISFIED / BROKEN / UNRESOLVED at the supplied accepted cut.

    No absence of a value is interpreted as false. Resource/relationship
    conditions describe current feasibility, never guaranteed future outcomes.
    """
    kind = condition["kind"]
    at = condition.get("at")
    frontiers = frontiers or {}
    if kind == "ENTITY_ACTIVE":
        state = lifecycle_at(snapshot, condition["subject_id"])
        if state is None:
            return "UNRESOLVED"
        return "SATISFIED" if state == "ACTIVE" else "BROKEN"
    if kind == "STATE_EQUALS":
        subject = condition["subject_id"]
        if at is not None and not _covered(frontiers, (subject,), at):
            return "UNRESOLVED"
        answer = state_at(snapshot, subject, condition["predicate"], at)
        return _state_equals(answer, condition["expected_value"], members=at is not None)
    if kind == "RESOURCE_AT_LEAST":
        account, resource = condition["account_id"], condition["resource_id"]
        if account not in snapshot["entities"] or resource not in snapshot["entities"]:
            return "UNRESOLVED"
        if at is not None:
            if not _covered(frontiers, (account, resource), at):
                return "UNRESOLVED"
            if any(point_key(snapshot["entities"][identifier]["created_at"]) > point_key(at)
                   for identifier in (account, resource)):
                return "BROKEN"
            if not any(row["account_id"] == account and row["resource_id"] == resource
                       and row["unit"] == condition["unit"] and point_key(row["at"]) <= point_key(at)
                       for row in snapshot["resource_history"]):
                return "UNRESOLVED"
        balance = resource_at(snapshot, account, resource, condition["unit"], at)
        return "SATISFIED" if Decimal(balance["quantity"]) >= Decimal(condition["quantity"]) else "BROKEN"
    if kind == "EVENT_SELECTED":
        event = condition["event_ref"]
        return "SATISFIED" if selection.get(event["occurrence_id"]) == event["event_version_id"] else "BROKEN"
    if kind == "EVENT_BEFORE":
        event = condition["event_ref"]
        return _event_before(selection, event, (event_times or {}).get(event["event_version_id"]), condition["before"])
    if kind == "BELIEF_EQUALS":
        return _belief_result(snapshot, condition, frontiers)
    if kind == "RULE_IN_FORCE":
        return _rule_result(snapshot, condition, frontiers)
    raise DomainError("INVALID_ARGUMENT", "Unknown planning precondition")


def affected_nodes(plan, snapshot, selection, *, include_declared_blocks=False, evaluate=None):
    """Propagate hard failures, while soft/alternative edges request review."""
    validate_graph(plan)
    if evaluate is None:
        def evaluate(condition):
            return condition_result(condition, snapshot, selection)
    suggested_review, required_review, conflict = (1, 2, 3)
    scores = {}
    for node in plan["nodes"]:
        if include_declared_blocks and node["status"] in {"BLOCKED", "ABANDONED"}:
            scores[node["node_id"]] = conflict
            continue
        if node["status"] in {"REALIZED", "ABANDONED"}:
            continue
        results = [evaluate(condition) for condition in node["hard_preconditions"]]
        if "BROKEN" in results:
            scores[node["node_id"]] = conflict
        elif "UNRESOLVED" in results or (include_declared_blocks and node["status"] == "REVIEW_REQUIRED"):
            scores[node["node_id"]] = required_review
    direct = sorted(node for node, score in scores.items() if score == conflict)
    followers = {node["node_id"]: [] for node in plan["nodes"]}
    for edge in plan["dependencies"]:
        followers[edge["source_node_id"]].append((edge["target_node_id"], edge["kind"] == "HARD_PREREQUISITE"))
    queue = deque(scores)
    while queue:
        source = queue.popleft()
        for target, hard in followers[source]:
            score = scores[source] if hard else suggested_review
            if score > scores.get(target, 0):
                scores[target] = score
                queue.append(target)
    return {"direct": direct, "blocked": sorted(node for node, score in scores.items() if score == conflict),
            "required_review": sorted(node for node, score in scores.items() if score == required_review),
            "review": sorted(node for node, score in scores.items() if score < conflict), "affected": sorted(scores)}


def replan_nodes(plan, impact, replacements, additional_nodes=(), additional_dependencies=()):
    """Preserve unaffected nodes and all recorded outcomes; only future changes."""
    nodes = {node["node_id"]: deepcopy(node) for node in plan["nodes"]}
    replacements = list(replacements)
    ids = [node["node_id"] for node in replacements]
    _require(len(ids) == len(set(ids)), "INVALID_ARGUMENT", "Replan replacement identities repeat")
    allowed = set(impact["affected"])
    protected = set(plan["published_prefix_node_ids"]) | {
        node["node_id"] for node in plan["nodes"] if node["status"] == "REALIZED"
    }
    _require(not allowed.intersection(protected), "PUBLISHED_PREFIX_CONFLICT",
             "Replanning cannot rewrite accepted outcomes or the published prefix")
    _require(set(ids) <= allowed, "UNRELATED_REPLAN", "Replacement is outside the affected dependency closure")
    for key in impact["blocked"]:
        nodes[key]["status"] = "BLOCKED"
    for key in impact["review"]:
        nodes[key]["status"] = "REVIEW_REQUIRED"
    for node in replacements:
        _require(node["status"] != "REALIZED", "INVALID_ARGUMENT",
                 "Replanning alternatives cannot manufacture realized outcomes")
        nodes[node["node_id"]] = deepcopy(node)
    for node in additional_nodes:
        _require(node["node_id"] not in nodes and node["status"] != "REALIZED", "INVALID_ARGUMENT",
                 "An alternative must have a fresh identity and remain a future plan")
        nodes[node["node_id"]] = deepcopy(node)
    result = deepcopy(plan)
    result["nodes"] = list(nodes.values())
    result["dependencies"] += deepcopy(list(additional_dependencies))
    # Alternatives must connect to this impact, not silently extend the whole book.
    new_ids = {node["node_id"] for node in additional_nodes}
    reachable = set(allowed)
    while True:
        old = len(reachable)
        for edge in additional_dependencies:
            if edge["source_node_id"] in reachable:
                reachable.add(edge["target_node_id"])
        if old == len(reachable):
            break
    _require(new_ids <= reachable, "UNRELATED_REPLAN", "New alternatives must depend on the affected plan region")
    validate_graph(result)
    return result


def future_manifest(plan, plan_ref):
    """Adapt P2 plans to the existing P1 explicit PLAN query cut.

    Realized nodes are stored with accepted EventRefs in PlanRevision; they are
    absent from this *future* manifest, whose old schema intentionally forbids
    certifying fulfillment. This retains the unchanged 2.0/2.1 read contracts.
    """
    statuses = {"PROPOSED": "DRAFT", "VIABLE": "READY", "BLOCKED": "INVALIDATED",
                "REVIEW_REQUIRED": "BLOCKED", "ABANDONED": "CANCELLED"}
    return {"schema_version": "p1", "plans": [
        {"plan_id": node["node_id"], "plan_ref": plan_ref, "status": statuses[node["status"]],
         "target_time": node["target_time"], "subject_ids": node["subject_ids"], "summary": node["goal"],
         "requires_active": [c["subject_id"] for c in node["hard_preconditions"] if c["kind"] == "ENTITY_ACTIVE"],
         "fulfillment_event_refs": []}
        for node in plan["nodes"] if node["status"] != "REALIZED"
    ]}
