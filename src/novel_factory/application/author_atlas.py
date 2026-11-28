"""Read the branch-local Atlas without exposing its underlying projection."""

from heapq import nsmallest
from itertools import chain, islice
from uuid import UUID, uuid5

from novel_factory.application.kernel import require
from novel_factory.application.queries import WorldQueryService
from novel_factory.application.query_policy import check_view_capabilities
from novel_factory.domain.canonical import canonical_bytes, fingerprint
from novel_factory.domain.temporal import contains, point_key, point_ordinal
from novel_factory.domain.world import ALIASES, PREDICATES

_EFFECT_LABELS = {
    "RESOURCE_DELTA": "资源变动",
    "RELATION_SET": "关系变更",
    "RELATION_TRANSITION": "关系变更",
    "LIFECYCLE_SET": "生命周期变化",
    "ENTITY_REGISTER": "实体登记",
}


def _other_time_peers(relations, entity_id, at):
    point = point_ordinal(at)
    current = set()
    closest = {}
    for relation in relations:
        start, end = (relation["valid_time"][key] for key in ("start", "end"))
        peer = relation["object_value"]["entity_id"] if relation["subject_id"] == entity_id else relation["subject_id"]
        if peer == entity_id:
            continue
        if contains(relation["valid_time"], at):
            current.add(peer)
            continue
        boundary = start if point_ordinal(start) > point else end
        distance = (abs(point_ordinal(boundary) - point), relation["relation_id"])
        if peer not in closest or distance < closest[peer][0]:
            closest[peer] = (distance, start)
    return [
        {"entity_id": peer, "at": closest[peer][1]}
        for peer in sorted(closest.keys() - current, key=lambda item: closest[item][0])
    ]


def _ids(ref):
    return {key: str(UUID(value)) for key, value in ref.items()}


def _event_evidence(world_ref, event_ref):
    return {"kind": "EVENT", "world_ref": world_ref, "event_ref": event_ref}


def _subjects(entities, identifiers):
    return [
        {key: entities[identifier][key] for key in ("entity_id", "name", "entity_kind")}
        for identifier in sorted(identifiers)
        if identifier in entities
    ]


def _state_entry(kind, at, world_ref, event_ref=None, evidence_refs=(), **data):
    evidence = list(evidence_refs)
    if event_ref:
        ref = _event_evidence(world_ref, event_ref)
        if ref not in evidence:
            evidence.append(ref)
    return {
        "kind": kind,
        "story_time": at,
        "event_ref": event_ref,
        "evidence_refs": evidence,
        **data,
    }


def _entity_history(revision, world_ref, entity_id, *, include_relations):
    snapshot = revision["snapshot"]
    for row in snapshot.get("lifecycle_history", ()):
        if row["entity_id"] == entity_id:
            yield _state_entry(
                "LIFECYCLE", row["at"], world_ref, row.get("event_ref"), lifecycle=row["lifecycle"]
            )
    for row in snapshot.get("state_overrides", ()):
        if row["subject_id"] == entity_id:
            yield _state_entry(
                "STATE_OVERRIDE",
                row["at"],
                world_ref,
                row.get("event_ref"),
                predicate=row["predicate"],
                value_status=row["value_status"],
            )
    for row in snapshot.get("resource_history", ()):
        if entity_id in (row["account_id"], row["resource_id"]):
            yield _state_entry(
                "RESOURCE",
                row["at"],
                world_ref,
                row.get("event_ref"),
                **{key: row[key] for key in ("account_id", "resource_id", "quantity", "unit")},
            )
    for row in snapshot["relations"] if include_relations else ():
        if row["plane"] != "WORLD":
            continue
        outgoing = row["subject_id"] == entity_id
        incoming = row["object_value"].get("entity_id") == entity_id
        if not (outgoing or incoming):
            continue
        direction = "SELF" if outgoing and incoming else "OUTGOING" if outgoing else "INCOMING"
        relation = {
            key: row[key]
            for key in (
                "relation_id",
                "relation_version_id",
                "subject_id",
                "predicate",
                "object_value",
                "valid_time",
                "origin",
            )
        }
        origin = row["origin"]
        opened = origin.get("event_ref")
        evidence = [
            ref for ref in row.get("evidence_refs", ()) if _visible_evidence(ref, world_ref)
        ]
        if origin["kind"] == "RECORD":
            assertion = {"kind": "ARTIFACT", "artifact_ref": origin["payload_ref"]}
            if assertion not in evidence:
                evidence.append(assertion)
        valid = row["valid_time"]
        yield _state_entry(
            "RELATION_OPEN",
            valid["start"],
            world_ref,
            opened,
            evidence,
            direction=direction,
            relation=relation,
        )
        if valid["end"] is not None:
            events = row.get("source_event_refs", ())
            # The reducer retains both boundaries but deduplicates their event
            # references when one event supplies both effective story points.
            closed = events[-1] if events else None
            yield _state_entry(
                "RELATION_CLOSE",
                valid["end"],
                world_ref,
                closed,
                direction=direction,
                relation=relation,
            )


def _state_order(entry):
    relation = entry.get("relation", {})
    return (
        point_key(entry["story_time"]),
        entry["kind"],
        relation.get("relation_id", ""),
        entry.get("predicate", ""),
        entry.get("account_id", ""),
        entry.get("resource_id", ""),
        entry.get("unit", ""),
    )


def _same_branch(ref, scope):
    return all(ref.get(key) == scope[key] for key in ("work_id", "branch_id"))


def _visible_evidence(evidence, scope):
    return evidence["kind"] != "EVENT" or _same_branch(evidence["world_ref"], scope)


def _event_membership(repo, cut, ref):
    return repo.one("revision_events", {**cut, **ref}) is not None


def _selected_event(repo, cut, ref):
    if not _event_membership(repo, cut, ref):
        return None
    row = repo.one("events", {"work_id": cut["work_id"], **ref})
    require(
        row and fingerprint(row["payload"]) == row["payload_hash"],
        "PROJECTION_CORRUPT",
        "Selected event integrity failed",
    )
    return row["payload"]


def _cognition_view(row, world_ref):
    keys = (
        "actor_id",
        "record_kind",
        "epistemic_mode",
        "statement",
        "acquired_at",
        "subject_id",
        "predicate",
        "object_value",
        "subject_time",
        "event_ref",
    )
    return {
        "entry_id": row["record_id"],
        **{key: row[key] for key in keys if key in row},
        "evidence_refs": [ref for ref in row["evidence_refs"] if _visible_evidence(ref, world_ref)],
    }


def _evidence_event_for(repo, world_ref, cognition):
    for source in cognition["evidence_refs"]:
        if source["kind"] == "EVENT" and _visible_evidence(source, world_ref):
            cut, ref = source["world_ref"], source["event_ref"]
            if _event_membership(repo, cut, ref):
                actual = world_ref if _event_membership(repo, world_ref, ref) else cut
                return actual, ref, "EVIDENCE"
    recorded = cognition.get("event_ref")
    return world_ref, recorded, "RECORDED" if recorded else None


def _recorded_cognitions(event, ref):
    occurrence = UUID(ref["occurrence_id"])
    return {
        (effect["actor_id"], str(uuid5(occurrence, "cognition:" + effect["effect_key"])))
        for effect in event["effects"]
        if effect["kind"] == "COGNITIVE_RECORD_ADD"
    }


def _association_rows(repo, world_ref, cognitions, ref, recorded):
    # An evidence edge pins a source revision. Its mere shape is insufficient
    # for older setup records whose evidence was only structurally validated.
    cut_ids = {
        source["world_ref"]["world_revision_id"]
        for row in cognitions
        for source in row["evidence_refs"]
        if source["kind"] == "EVENT"
        and source["event_ref"] == ref
        and _visible_evidence(source, world_ref)
    }
    scope = {key: world_ref[key] for key in ("work_id", "branch_id")}
    memberships = (
        repo.many("revision_events", {**scope, **ref, "world_revision_id": cut_ids})
        if cut_ids
        else ()
    )
    valid_cuts = {row["world_revision_id"] for row in memberships}
    for row in cognitions:
        if any(
            source["kind"] == "EVENT"
            and source["event_ref"] == ref
            and _visible_evidence(source, world_ref)
            and source["world_ref"]["world_revision_id"] in valid_cuts
            for source in row["evidence_refs"]
        ):
            yield {**_cognition_view(row, world_ref), "association": "EVIDENCE"}
        elif row.get("event_ref") == ref and (row["actor_id"], row["record_id"]) in recorded:
            yield {**_cognition_view(row, world_ref), "association": "RECORDED"}


def _event_view(repo, cut, event):
    event_ref = {key: event[key] for key in ("occurrence_id", "event_version_id")}
    causal = [ref for ref in event["causal_parents"] if _event_membership(repo, cut, ref)]
    effects = [effect for effect in event["effects"] if effect["kind"] != "COGNITIVE_RECORD_ADD"]
    sources = [
        {**_event_evidence(cut, ref), "role": "CAUSAL_PARENT", "label": "因果前序事件"}
        for ref in causal
    ]
    artifacts = [
        ("RULE", "RULESET", "适用世界规则", event["ruleset_ref"]),
        ("ARTIFACT", "ADJUDICATION", "事件裁决记录", event["adjudication_ref"]),
    ]
    artifacts.extend(
        ("ARTIFACT", "REGISTRATION_SOURCE", "实体登记来源", effect["source_ref"])
        for effect in effects
        if effect["kind"] == "ENTITY_REGISTER"
    )
    for kind, role, label, ref in artifacts:
        source = _artifact_source(repo, cut, kind, role, label, ref)
        if source:
            sources.append(source)
    labels = sorted({_EFFECT_LABELS.get(effect["kind"], effect["kind"]) for effect in effects})
    return {
        "world_ref": cut,
        "event_ref": event_ref,
        "occurrence_time": event["occurrence_time"],
        "participants": event["participants"],
        "effects": effects,
        "causal_refs": causal,
        "source_refs": sources,
        "engine_version": event["engine_version"],
        "effect_group_id": event["effect_group_id"],
        "representation_id": event["representation_id"],
        "summary": "、".join(labels) if labels else "已接受事件",
    }


def _artifact_source(repo, cut, kind, role, label, ref):
    artifact_kind = repo.author_atlas_artifact_kind(cut["work_id"], ref)
    if artifact_kind:
        return {
            "kind": kind,
            "role": role,
            "label": label,
            "artifact_kind": artifact_kind,
            "artifact_ref": ref,
        }
    return None


def _entity_sources(repo, cut, snapshot, entity):
    creation = next(
        (
            row
            for row in snapshot.get("lifecycle_history", ())
            if row["entity_id"] == entity["entity_id"] and row["at"] == entity["created_at"]
        ),
        None,
    )
    sources = []
    if creation is None:
        return sources
    recorded = creation.get("event_ref")
    if recorded:
        event = _selected_event(repo, cut, recorded)
        registration = (
            next(
                (
                    effect
                    for effect in event["effects"]
                    if effect["kind"] == "ENTITY_REGISTER"
                    and effect["entity"]["entity_id"] == entity["entity_id"]
                ),
                None,
            )
            if event
            else None
        )
        if registration:
            sources.append(
                {
                    **_event_evidence(cut, recorded),
                    "role": "REGISTRATION_EVENT",
                    "label": "实体登记事件",
                }
            )
            source = _artifact_source(
                repo,
                cut,
                "ARTIFACT",
                "REGISTRATION_SOURCE",
                "实体登记来源",
                registration["source_ref"],
            )
            if source:
                sources.append(source)
    else:
        initial = repo.author_atlas_initial_setup(cut["work_id"])
        if initial:
            source = _artifact_source(
                repo, cut, "ARTIFACT", "INITIAL_SETUP", "世界初始登记", initial
            )
            if source and source["artifact_kind"] == "INITIAL_SETUP":
                sources.append(source)
    return sources


class AuthorAtlas:
    def __init__(self, desk):
        self.desk = desk
        self.kernel = desk.kernel
        self.queries = WorldQueryService(self.kernel)

    def _snapshot(self, world_ref, authorize, *, event_detail=False):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            grant = self.desk.authorize(repo)
            authorize(grant)
            _, _, sampled = self.queries._author_revision(
                repo, self.desk, world_ref, timeline_subjects=() if event_detail else None,
                include_cognitions=event_detail and "BELIEF" in grant["planes"],
            )
        return grant, self.kernel.author_projections.finish(self.kernel, sampled)

    def _page(self, rows, cursor, limit, *, key, bound_scan=True):
        if bound_scan:
            # Event associations have their own matching-row budget.
            rows = list(islice(rows, self.queries.max_scan + 1))
            require(
                len(rows) <= self.queries.max_scan,
                "CAPACITY_LIMIT",
                "Atlas history exceeds its scan budget",
            )
        offset, size = int(cursor), int(limit)
        window = nsmallest(offset + size + 1, rows, key=key)[offset:]
        return window[:size], offset + size if len(window) > size else None

    def _response(self, result):
        require(
            len(canonical_bytes(result)) <= self.queries.max_response_bytes,
            "CAPACITY_LIMIT",
            "Atlas response budget exceeded",
        )
        return result

    def atlas_versions(self, world_ref=None, cursor=None, limit=50):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            grant = self.desk.authorize(repo)
            require(
                {"WORLD", "BELIEF"}.intersection(grant["planes"]),
                "VIEW_DENIED",
                "World history unavailable",
            )
            branch = self.queries.author_branch(repo, self.desk)
            current = {
                "work_id": self.desk.work_id,
                "branch_id": self.desk.branch_id,
                "world_revision_id": branch["head_revision_id"],
            }
            focus = _ids(world_ref) if world_ref else current
            require(_same_branch(focus, current), "VIEW_DENIED", "World revision unavailable")
            bounds = None
            if "WORLD" in grant["planes"] and (world_ref is not None or cursor is None):
                bounds = repo.author_atlas_story_range(focus)
                require(bounds is not None, "VIEW_DENIED", "World revision unavailable")
            elif world_ref is not None:
                require(
                    repo.author_world_revision_exists(focus),
                    "VIEW_DENIED",
                    "World revision unavailable",
                )
            size = int(limit)
            rows = repo.author_world_versions(
                current, int(cursor) if cursor is not None else None, size + 1
            )
            items = [
                {
                    "world_ref": {**current, "world_revision_id": row["world_revision_id"]},
                    "parent_world_ref": {**current, "world_revision_id": row["parent_revision_id"]}
                    if row["parent_revision_id"]
                    else None,
                    "created_at": row["created_at"].isoformat(),
                    "branch_seq": row["branch_seq"],
                }
                for row in rows[:size]
            ]
            return {
                "current_world_ref": current,
                "versions": items,
                "story_range": dict(bounds) if bounds and bounds["start"] is not None else None,
                "next_cursor": rows[size - 1]["branch_seq"] if len(rows) > size else None,
            }

    def atlas_entity(self, world_ref, entity_id, cursor=0, limit=50):
        def authorize(grant):
            require("WORLD" in grant["planes"], "VIEW_DENIED", "World entity unavailable")

        world_ref, entity_id = _ids(world_ref), str(UUID(entity_id))
        grant, revision = self._snapshot(world_ref, authorize)
        entities = revision["snapshot"]["entities"]
        entity = entities.get(entity_id)
        require(entity, "VIEW_DENIED", "World entity unavailable")
        public = {key: entity[key] for key in ("entity_id", "name", "entity_kind", "created_at")}
        description = entity.get("description") or entity.get("introduction")
        if isinstance(description, str):
            public["description"] = description
        entries, next_cursor = self._page(
            _entity_history(
                revision,
                world_ref,
                entity_id,
                include_relations="GRAPH_READ" in grant["capabilities"],
            ),
            cursor,
            limit,
            key=_state_order,
            bound_scan=False,
        )
        subjects = {entity_id}
        for entry in entries:
            if "relation" in entry:
                relation = entry["relation"]
                subjects.update((relation["subject_id"], relation["object_value"].get("entity_id")))
            if entry["kind"] == "RESOURCE":
                subjects.update((entry["account_id"], entry["resource_id"]))
        subjects.discard(None)
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            current = self.desk.authorize(repo)
            require(
                current["epoch"] == grant["epoch"],
                "VIEW_DENIED",
                "Author grant changed during reading",
            )
            public["source_refs"] = _entity_sources(repo, world_ref, revision["snapshot"], entity)
        return self._response(
            {
                "world_ref": world_ref,
                "entity": public,
                "entries": entries,
                "subjects": _subjects(entities, subjects),
                "next_cursor": next_cursor,
            }
        )

    def atlas_neighbors(self, world_ref, entity_id, at=None, predicates=None, cursor=0, limit=50, temporal=False):
        def authorize(grant):
            require("WORLD" in grant["planes"], "VIEW_DENIED", "World relationships unavailable")
            check_view_capabilities(grant, "WORLD", "NEIGHBORHOOD")
            if at is not None:
                self.queries._time_check({"grant": grant}, {"kind": "POINT", "at": at})

        world_ref, entity_id = _ids(world_ref), str(UUID(entity_id))
        require(not temporal or at is not None, "INVALID_ARGUMENT", "Cross-time relations require a story point")
        grant, revision = self._snapshot(world_ref, authorize)
        snapshot = revision["snapshot"]
        require(entity_id in snapshot["entities"], "VIEW_DENIED", "World entity unavailable")
        wanted = (
            {ALIASES.get(predicate, predicate) for predicate in predicates}
            if predicates
            else PREDICATES.keys()
        )
        require(wanted <= PREDICATES.keys(), "INVALID_ARGUMENT", "Unknown graph predicate")

        outgoing = revision.get("relations_by_subject")
        incoming = revision.get("relations_by_target")
        candidates = (
            chain(outgoing.get(entity_id, ()), incoming.get(entity_id, ()))
            if outgoing is not None and incoming is not None
            else snapshot["relations"]
        )
        matches = {}
        for relation in candidates:
            value = relation["object_value"]
            if (
                relation["plane"] == "WORLD"
                and value["kind"] == "ENTITY"
                and relation["predicate"] in wanted
                and (temporal or at is None or contains(relation["valid_time"], at))
                and entity_id in (relation["subject_id"], value["entity_id"])
            ):
                matches[relation["relation_id"]] = relation
        offset, size = int(cursor), int(limit)
        if temporal:
            all_peers = _other_time_peers(matches.values(), entity_id, at)
            require(offset <= len(all_peers), "INVALID_ARGUMENT", "Atlas relationship cursor is outside the result")
            peers = all_peers[offset : offset + size]
            self.queries._recheck_author_grant(self.desk, grant)
            return self._response({
                "world_ref": world_ref, "peers": peers, "total": len(all_peers),
                "subjects": _subjects(snapshot["entities"], {entity_id, *(peer["entity_id"] for peer in peers)}),
                "next_cursor": offset + len(peers) if offset + len(peers) < len(all_peers) else None,
            })
        require(
            offset <= len(matches),
            "INVALID_ARGUMENT",
            "Atlas relationship cursor is outside the result",
        )
        identifiers = sorted(matches)[offset : offset + size]
        label_ids = {entity_id}
        relations = []
        for identifier in identifiers:
            relation = matches[identifier]
            label_ids.update((relation["subject_id"], relation["object_value"]["entity_id"]))
            relations.append(
                self.queries._public_relation(relation, {"read_cut": {"world_ref": world_ref}})
            )
        self.queries._recheck_author_grant(self.desk, grant)
        end = offset + len(identifiers)
        return self._response(
            {
                "world_ref": world_ref,
                "relations": relations,
                "subjects": _subjects(snapshot["entities"], label_ids),
                "next_cursor": end if end < len(matches) else None,
            }
        )

    def atlas_event(
        self, world_ref, event_ref=None, entry_id=None, actor_id=None, cursor=0, limit=50
    ):
        def authorize(grant):
            require(
                (
                    "WORLD" in grant["planes"]
                    if event_ref
                    else "BELIEF" in grant["planes"]
                    and (not actor_id or grant["actor_id"] in (None, actor_id))
                ),
                "VIEW_DENIED",
                "Atlas entry unavailable",
            )

        world_ref = _ids(world_ref)
        event_ref = _ids(event_ref) if event_ref else None
        actor_id = str(UUID(actor_id)) if actor_id else None
        entry_id = str(UUID(entry_id)) if entry_id else None
        grant, revision = self._snapshot(world_ref, authorize, event_detail=True)
        snapshot = revision["snapshot"]
        entities = snapshot["entities"]
        cognitions = (
            tuple(
                row
                for row in snapshot.get("cognitions", ())
                if grant["actor_id"] in (None, row["actor_id"])
                and entities.get(row["actor_id"], {}).get("entity_kind") == "CHARACTER"
            )
            if "BELIEF" in grant["planes"]
            else ()
        )
        selected = None
        if entry_id:
            matches = [
                row
                for row in cognitions
                if row["record_id"] == entry_id and actor_id in (None, row["actor_id"])
            ]
            require(len(matches) == 1, "VIEW_DENIED", "Atlas entry unavailable")
            selected = matches[0]

        event, event_association, groups, next_cursor = None, None, {}, None
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            current = self.desk.authorize(repo)
            require(
                current["epoch"] == grant["epoch"],
                "VIEW_DENIED",
                "Author grant changed during reading",
            )
            if "WORLD" in grant["planes"]:
                cut, target = world_ref, event_ref
                if selected:
                    cut, target, event_association = _evidence_event_for(repo, world_ref, selected)
                loaded = _selected_event(repo, cut, target) if target else None
                require(loaded or selected, "VIEW_DENIED", "Atlas entry unavailable")
                recorded = _recorded_cognitions(loaded, target) if loaded else set()
                if (
                    event_association == "RECORDED"
                    and (selected["actor_id"], selected["record_id"]) not in recorded
                ):
                    loaded = None
                if loaded:
                    event = _event_view(repo, cut, loaded)
                    entries, next_cursor = self._page(
                        _association_rows(repo, world_ref, cognitions, target, recorded),
                        cursor,
                        limit,
                        key=lambda row: (
                            row["actor_id"],
                            point_key(row["acquired_at"]),
                            row["entry_id"],
                        ),
                    )
                    for row in entries:
                        groups.setdefault(row["actor_id"], []).append(row)
                else:
                    event_association = None

        grouped = [
            {
                "actor_id": actor,
                "entries": rows,
                **({"actor_name": entities[actor]["name"]} if actor in entities else {}),
            }
            for actor, rows in groups.items()
        ]
        return self._response(
            {
                "world_ref": world_ref,
                "event": event,
                "event_association": event_association,
                "cognition": _cognition_view(selected, world_ref) if selected else None,
                "cognitions_by_actor": grouped,
                "next_cursor": next_cursor,
                "subjects": _subjects(entities, set(event["participants"])) if event else [],
            }
        )
