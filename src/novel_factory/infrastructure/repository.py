"""Internal PostgreSQL repository. Never exposed through a transport adapter."""
from __future__ import annotations

from functools import lru_cache

from sqlalchemy import (
    Text, and_, bindparam, case, delete, func, literal_column, or_, select, text, tuple_, union_all, update,
)
from sqlalchemy.dialects.postgresql import UUID, insert

from novel_factory.infrastructure.reliability_tables import outbox_world_scope

@lru_cache(maxsize=4)
def _revision_text_query(revision):
    # A live PostgreSQL serialization is an exact content witness. A stored
    # digest or a revision identifier on its own cannot show storage damage.
    columns = [
        col.cast(Text).label("snapshot") if col.key == "snapshot" else col
        for col in revision.c
    ]
    return select(*columns).where(
        revision.c.work_id == bindparam("work_id"),
        revision.c.branch_id == bindparam("branch_id"),
        revision.c.world_revision_id == bindparam("world_revision_id"),
    )


class KernelRepository:
    def __init__(self, conn, tables):
        self.conn, self.tables = conn, tables

    def one(self, name, where, *, lock=None):
        rows = self.many(name, where, lock=lock, limit=1)
        return rows[0] if rows else None

    def revision_with_snapshot_text(self, world_ref):
        query = _revision_text_query(self.tables["revisions"])
        row = self.conn.execute(query, world_ref).mappings().one_or_none()
        return dict(row) if row is not None else None

    def author_projection_witness(self, world_ref):
        # Hash the live stored serialization in PostgreSQL before reusing a
        # validated author projection. Send only the digest and small headers.
        row = self.conn.execute(text("""
            SELECT state_hash, sha256(convert_to(snapshot::text, 'UTF8')) AS snapshot_sha,
                   frontiers, provenance, manifest_hash
            FROM nf_revisions
            WHERE work_id = :work_id AND branch_id = :branch_id AND world_revision_id = :world_revision_id
        """), world_ref).mappings().one_or_none()
        return dict(row) if row is not None else None

    def many(self, name, where=None, *, lock=None, order=None, limit=None):
        t = self.tables[name]
        q = select(t)
        for key, value in (where or {}).items():
            q = q.where(t.c[key].in_(value) if isinstance(value, (list, set, tuple)) else t.c[key] == value)
        if order:
            q = q.order_by(*(t.c[k] for k in order))
        if lock:
            q = q.with_for_update(read=lock == "share")
        if limit is not None:
            q = q.limit(limit)
        return [dict(r) for r in self.conn.execute(q).mappings()]

    def occupied_author_scene_slots(self, work_id, branch_id, slots):
        columns = self.tables["author_scene_drafts"].c
        position = (columns.volume, columns.chapter, columns.position)
        query = select(*position).distinct().where(
            columns.work_id == work_id, columns.branch_id == branch_id, tuple_(*position).in_(slots),
        )
        return set(self.conn.execute(query).tuples())

    def capture_author_branch_base(self, work_id, parent_id, branch_id, title):
        self.conn.execute(text("""
            INSERT INTO nf_author_branch_bases (branch_id, scene_refs, title, setting_versions)
            SELECT :branch, coalesce(jsonb_object_agg(scene_id::text, artifact_ref), '{}'::jsonb), :title,
                (SELECT coalesce(jsonb_object_agg(setting_id::text, setting_version_id::text), '{}'::jsonb)
                 FROM nf_library_setting_pins WHERE work_id=:work AND branch_id=:parent)
            FROM nf_author_scene_drafts WHERE work_id=:work AND branch_id=:parent
        """), {"work": work_id, "parent": parent_id, "branch": branch_id, "title": title})

    def author_branch_titles(self, branch_ids):
        c = self.tables["author_branch_bases"].c
        return dict(self.conn.execute(select(c.branch_id, c.title).where(c.branch_id.in_(branch_ids))).tuples().all())

    def author_branch_last_transfer(self, work_id, source, target, scene_id):
        return self.conn.scalar(text("""
            SELECT payload FROM nf_outbox
            WHERE topic='author.branch_scene_adopted' AND payload ? 'world_ref'
                AND payload #>> '{world_ref,work_id}'=:work AND payload->>'scene_id'=:scene
                AND (
                    (payload #>> '{world_ref,branch_id}'=:target AND payload #>> '{source_world_ref,branch_id}'=:source)
                    OR
                    (payload #>> '{world_ref,branch_id}'=:source AND payload #>> '{source_world_ref,branch_id}'=:target)
                )
            ORDER BY created_at DESC, outbox_id DESC LIMIT 1
        """), {"work": work_id, "source": source, "target": target, "scene": scene_id})

    def author_scene_has_history(self, work_id, branch_id, scene_id):
        return self.conn.scalar(text("""
            SELECT EXISTS (SELECT FROM nf_outbox
                WHERE topic='author.draft_submitted' AND payload ? 'world_ref'
                    AND payload #>> '{world_ref,work_id}'=:work AND payload #>> '{world_ref,branch_id}'=:branch
                    AND payload->>'scene_id'=:scene)
        """), {"work": work_id, "branch": branch_id, "scene": scene_id})

    def author_branch_base(self, branch_id, scene_id):
        return self.conn.execute(text("""
            SELECT scene_refs -> cast(:scene AS text) AS revision_ref
            FROM nf_author_branch_bases WHERE branch_id=:branch
        """), {"branch": branch_id, "scene": scene_id}).mappings().one_or_none()

    def author_branch_setting_base(self, branch_id, setting_id):
        row = self.conn.execute(text("""
            SELECT setting_versions IS NOT NULL AS recorded, setting_versions->>cast(:setting AS text) AS version_id
            FROM nf_author_branch_bases WHERE branch_id=:branch
        """), {"branch": branch_id, "setting": setting_id}).mappings().one_or_none()
        return dict(row) if row is not None else None

    def author_world_state_hash(self, world_ref):
        t = self.tables["revisions"]
        return self.conn.scalar(select(t.c.state_hash).where(
            t.c.work_id == world_ref["work_id"], t.c.branch_id == world_ref["branch_id"],
            t.c.world_revision_id == world_ref["world_revision_id"],
        ))

    def author_draft_dependencies(self, work_id, revision_ids):
        if not revision_ids:
            return {}
        query = text("""
            WITH candidates(kind, content) AS (
                SELECT 'WORLD_EVENT', payload FROM nf_events WHERE work_id = :work
                UNION ALL
                SELECT 'WORLD_PROPOSAL', jsonb_build_array(payload, template_args)
                FROM nf_proposals WHERE work_id = :work
                UNION ALL
                SELECT 'TASK_INPUT', spec->'input_artifacts'
                FROM nf_task_inputs i JOIN nf_tasks t ON t.task_id = i.task_id WHERE t.work_id = :work
                UNION ALL
                SELECT kind, payload FROM nf_artifacts WHERE work_id = :work
                AND kind NOT IN ('AUTHOR_IMPORT_CHECKPOINT', 'AUTHOR_IMPORT_MANIFEST', 'AUTHOR_SCENE_STRUCTURE')
                AND payload IS NOT NULL
            )
            SELECT DISTINCT kind, witness.revision_id
            FROM candidates, LATERAL jsonb_array_elements_text(
                jsonb_path_query_array(content, '$.**.artifact_revision_id')
            ) AS witness(revision_id)
            WHERE witness.revision_id = ANY(:revision_ids)
            ORDER BY kind
        """)
        referenced = {}
        for kind, revision_id in self.conn.execute(query, {"work": work_id, "revision_ids": revision_ids}):
            referenced.setdefault(revision_id, []).append(kind)
        return referenced

    def author_setting_usage_scenes(self, work_id, branch_id, scene_ids):
        columns = self.tables["library_setting_usages"].c
        return set(self.conn.scalars(select(columns.scene_id).distinct().where(
            columns.work_id == work_id, columns.branch_id == branch_id, columns.scene_id.in_(scene_ids),
        )))

    def remove_current_author_scene(self, work_id, branch_id, scene_id, reference):
        table = self.tables["author_scene_drafts"]
        return self.conn.execute(delete(table).where(
            table.c.work_id == work_id, table.c.branch_id == branch_id, table.c.scene_id == scene_id,
            table.c.artifact_ref == reference,
        )).rowcount

    def author_checkpoints(self, work_id, prefix, limit):
        slots = self.tables["selections"].c
        artifacts = self.tables["artifacts"].c
        query = select(artifacts.payload["checkpoint_id"].as_string().label("checkpoint_id"),
                       artifacts.payload["base_ref"].label("base_ref"), artifacts.created_at).where(
            slots.work_id == work_id, slots.selection_kind.startswith(prefix),
            artifacts.work_id == slots.work_id,
            artifacts.artifact_revision_id == slots.artifact_ref["artifact_revision_id"].as_string().cast(UUID(as_uuid=False)),
        ).order_by(artifacts.created_at.desc(), artifacts.artifact_revision_id).limit(limit)
        return [dict(row) for row in self.conn.execute(query).mappings()]

    def author_publications(self, work_id, prefix, limit):
        slots = self.tables["selections"].c
        artifacts = self.tables["artifacts"].c
        query = select(artifacts.payload, slots.artifact_ref).where(
            slots.work_id == work_id, slots.selection_kind.startswith(prefix),
            artifacts.work_id == slots.work_id,
            artifacts.artifact_revision_id == slots.artifact_ref["artifact_revision_id"].as_string().cast(UUID(as_uuid=False)),
        ).order_by(artifacts.created_at.desc(), artifacts.artifact_revision_id).limit(limit)
        return [{**row.payload, "revision_ref": row.artifact_ref} for row in self.conn.execute(query)]

    def _author_selected_page(self, work_id, prefix, after, limit):
        slots = self.tables["selections"].c
        artifacts = self.tables["artifacts"].c
        query = select(artifacts.payload, slots.artifact_ref).where(
            slots.work_id == work_id, slots.selection_kind.startswith(prefix),
            artifacts.work_id == slots.work_id,
            artifacts.artifact_revision_id == slots.artifact_ref["artifact_revision_id"].as_string().cast(UUID(as_uuid=False)),
        )
        if after:
            query = query.where(slots.selection_kind > after)
        query = query.order_by(slots.selection_kind).limit(limit)
        return list(self.conn.execute(query))

    def author_import_extractions(self, work_id, prefix, after, limit):
        return [{**row.payload, "revision_ref": row.artifact_ref}
                for row in self._author_selected_page(work_id, prefix, after, limit)]

    def author_private_bookmarks(self, work_id, prefix, after, limit):
        return [row.payload for row in self._author_selected_page(work_id, prefix, after, limit)]

    def remove_bookmark(self, work_id, selection_kind):
        slots = self.tables["selections"]
        self.conn.execute(delete(slots).where(slots.c.work_id == work_id, slots.c.selection_kind == selection_kind))

    def search_author_drafts(self, scopes, keyword, limit, after):
        artifacts, scenes, selections, works = (self.tables[name] for name in
                                                ("artifacts", "author_scene_drafts", "selections", "works"))
        a, s, p, w = artifacts.c, scenes.c, selections.c, works.c
        ids = select(s.artifact_ref["artifact_revision_id"].as_string().cast(UUID(as_uuid=False))).where(
            tuple_(s.work_id, s.branch_id).in_(scopes)
        ).union_all(
            select(p.artifact_ref["artifact_revision_id"].as_string().cast(UUID(as_uuid=False))).where(
                tuple_(p.work_id, p.selection_kind).in_([(work, f"AUTHOR_WORLD_DRAFT:{branch}") for work, branch in scopes])
            )
        )
        escaped = keyword.replace("/", "//").replace("%", "/%").replace("_", "/_")
        body = func.lower(func.nf_author_search_text(a.payload))
        query = select(a.artifact_revision_id, a.artifact_id, a.sha256, a.payload, w.name.label("work_title")).join(
            works, w.work_id == a.work_id,
        ).where(
            a.kind.in_(("AUTHOR_SCENE_DRAFT", "AUTHOR_WORLD_DRAFT")), a.artifact_revision_id.in_(ids),
            tuple_(a.work_id, a.payload["world_ref"]["branch_id"].as_string().cast(UUID(as_uuid=False))).in_(scopes),
            body.like(func.lower(f"%{escaped}%"), escape="/"),
        )
        if len(keyword) >= 3:
            query = query.where(func.nf_author_search_grams(body).bool_op("@>")(
                func.nf_author_search_grams(func.lower(keyword))))
        if after:
            query = query.where(a.artifact_revision_id > after)
        return [dict(row) for row in self.conn.execute(query.order_by(a.artifact_revision_id).limit(limit)).mappings()]

    def author_replacement_targets(self, work_id, branch_id, needle, volume, chapter, scene_ids, limit):
        drafts, artifacts = (self.tables[name] for name in ("author_scene_drafts", "artifacts"))
        d, a = drafts.c, artifacts.c
        fields = a.payload["fields"]
        query = select(d.scene_id, d.title, d.artifact_ref, fields.label("fields"),
                       a.payload["world_ref"].label("world_ref")).join(
            artifacts, and_(a.work_id == d.work_id,
                            a.artifact_revision_id == d.artifact_ref["artifact_revision_id"].as_string().cast(UUID(as_uuid=False))),
        ).where(d.work_id == work_id, d.branch_id == branch_id, func.strpos(fields["scene_text"].as_string(), needle) > 0)
        for column, value in ((d.volume, volume), (d.chapter, chapter)):
            if value is not None:
                query = query.where(column == int(value))
        if scene_ids is not None:
            query = query.where(d.scene_id.in_(scene_ids))
        query = query.order_by(d.volume, d.chapter, d.position, d.scene_id).limit(limit)
        return [dict(row) for row in self.conn.execute(query).mappings()]

    def author_scene_page(self, work_id, branch_id, cursor, limit):
        columns = self.tables["author_scene_drafts"].c
        artifact = self.tables["artifacts"].c
        order = (columns.volume, columns.chapter, columns.position, columns.scene_id)
        revision_id = columns.artifact_ref["artifact_revision_id"].as_string().cast(UUID(as_uuid=False))
        body = artifact.payload["fields"]["scene_text"].as_string()
        has_prose = func.coalesce(func.length(func.btrim(body)) > 0, False).label("has_prose")
        query = select(*order, columns.title, columns.epoch.label("revision_number"), has_prose).join(
            self.tables["artifacts"],
            and_(artifact.artifact_revision_id == revision_id, artifact.work_id == columns.work_id),
        ).where(
            columns.work_id == work_id,
            columns.branch_id == branch_id,
        )
        if cursor is not None:
            query = query.where(tuple_(*order) > tuple(cursor[column.key] for column in order))
        return [dict(row) for row in self.conn.execute(query.order_by(*order).limit(limit)).mappings()]

    def library_memberships(self, universe_id, scopes, *, series_id=None, category=None, order=None, after=None, limit=None):
        members = self.tables["library_memberships"]
        series = self.tables["library_series"]
        works = self.tables["works"]
        m, s, w = members.c, series.c, works.c
        query = (
            select(members, w.name.label("title"))
            .join(series, m.series_id == s.series_id)
            .join(works, m.work_id == w.work_id)
            .where(s.universe_id == universe_id, tuple_(m.work_id, m.branch_id).in_(list(scopes)))
        )
        if series_id is not None:
            query = query.where(m.series_id == series_id)
        if category is not None:
            query = query.where(m.categories.contains([category]))
        if order is None:
            tags = query.with_only_columns(m.categories, maintain_column_froms=True).subquery()
            tag = func.jsonb_array_elements_text(tags.c.categories).label("category")
            return list(self.conn.scalars(select(tag).distinct().order_by(tag)))
        rank = m[order]
        if after is not None:
            value, record_id = after
            if value is None:
                query = query.where(rank.is_(None), m.membership_id > record_id)
            else:
                query = query.where(or_(tuple_(rank, m.membership_id) > (value, record_id), rank.is_(None)))
        return [dict(row) for row in self.conn.execute(query.order_by(rank.nulls_last(), m.membership_id).limit(limit)).mappings()]

    def insert_library_record(self, name, values):
        table = self.tables[name]
        return bool(self.conn.execute(insert(table).values(**values).on_conflict_do_nothing()).rowcount)

    def remove_library_membership(self, membership_id):
        table = self.tables["library_memberships"]
        self.conn.execute(table.delete().where(table.c.membership_id == membership_id))

    def library_world_exists(self, world_ref):
        c = self.tables["revisions"].c
        return self.conn.scalar(select(c.world_revision_id).where(
            *(c[key] == value for key, value in world_ref.items())
        )) is not None

    def library_grants(self, scopes):
        grants, branches, works = (self.tables[name] for name in ("grants", "branches", "works"))
        g, b, w = grants.c, branches.c, works.c
        declared = [(work, branch, principal.grant_id, principal.principal_id)
                    for (work, branch), principal in scopes.items()]
        query = (
            select(w.work_id, b.branch_id, b.head_revision_id, w.name, g.grant_id, g.epoch, g.role_id,
                   g.branch_ids, g.planes, g.capabilities, g.max_story_time, g.actor_id)
            .join(grants, g.work_id == w.work_id)
            .join(branches, b.work_id == w.work_id)
            .where(g.active, b.kind != "SIMULATION", tuple_(w.work_id, b.branch_id, g.grant_id, g.principal_id).in_(declared))
            .order_by(w.work_id, b.branch_id)
            .with_for_update(read=True, of=(grants, works))
        )
        return [dict(row) for row in self.conn.execute(query).mappings()]

    def library_setting_page(self, universe_id, scopes, *, setting_id, after, limit):
        entries, versions = (self.tables[name] for name in ("library_settings", "library_setting_versions"))
        e, v = entries.c, versions.c
        query = select(
            e.setting_id, e.title, e.category, v.setting_version_id, v.version_number,
            v.work_id, v.branch_id, v.world_revision_id, v.section,
        ).join(versions, v.setting_id == e.setting_id).where(
            e.universe_id == universe_id,
            tuple_(v.work_id, v.branch_id).in_(list(scopes)),
        )
        if setting_id is None:
            query = query.distinct(e.setting_id).order_by(e.setting_id, v.version_number.desc())
            if after is not None:
                query = query.where(e.setting_id > after[1])
        else:
            query = query.where(e.setting_id == setting_id).order_by(v.version_number.desc())
            if after is not None:
                query = query.where(v.version_number < after[0])
        return [dict(row) for row in self.conn.execute(query.limit(limit)).mappings()]

    def library_setting_next_version(self, setting_id):
        c = self.tables["library_setting_versions"].c
        return self.conn.scalar(select(func.coalesce(func.max(c.version_number), 0) + 1).where(
            c.setting_id == setting_id
        ))

    def author_world_versions(self, current, before, limit):
        revisions = self.tables["revisions"]
        c = revisions.c
        head = revisions.alias("head")
        head_sequence = select(head.c.branch_seq).where(
            head.c.work_id == current["work_id"], head.c.branch_id == current["branch_id"],
            head.c.world_revision_id == current["world_revision_id"],
        ).scalar_subquery()
        query = select(c.world_revision_id, c.parent_revision_id, c.created_at, c.branch_seq).where(
            c.work_id == current["work_id"], c.branch_id == current["branch_id"],
            c.branch_seq <= head_sequence,
        )
        if before is not None:
            query = query.where(c.branch_seq < before)
        return [dict(row) for row in self.conn.execute(query.order_by(c.branch_seq.desc()).limit(limit)).mappings()]

    def author_atlas_story_range(self, world_ref):
        return self.conn.execute(text("""
            WITH revision AS (
                SELECT snapshot FROM nf_revisions
                WHERE work_id = :work_id AND branch_id = :branch_id
                  AND world_revision_id = :world_revision_id
            ), times AS (
                SELECT entity.value->'created_at' AS point
                FROM revision, jsonb_each(snapshot->'entities') AS entity
                UNION ALL
                SELECT boundary.point
                FROM revision, jsonb_array_elements(snapshot->'events') AS event,
                LATERAL (VALUES (event->'occurrence_time'->'at'),
                                (event->'occurrence_time'->'earliest'),
                                (event->'occurrence_time'->'latest')) AS boundary(point)
                UNION ALL
                SELECT boundary.point
                FROM revision, jsonb_array_elements(snapshot->'relations') AS relation,
                LATERAL (VALUES (relation->'valid_time'->'start'),
                                (relation->'valid_time'->'end')) AS boundary(point)
                WHERE relation->>'plane' = 'WORLD'
            ), located AS (
                SELECT point, (point->>'tick')::bigint AS tick, (point->>'phase')::integer AS phase
                FROM times WHERE jsonb_typeof(point) = 'object'
            )
            SELECT
                (SELECT point FROM located ORDER BY tick, phase LIMIT 1) AS start,
                (SELECT point FROM located ORDER BY tick DESC, phase DESC LIMIT 1) AS end
            FROM revision
        """), world_ref).mappings().one_or_none()

    def author_world_revision_exists(self, world_ref):
        c = self.tables["revisions"].c
        return self.conn.scalar(select(c.world_revision_id).where(
            c.work_id == world_ref["work_id"], c.branch_id == world_ref["branch_id"],
            c.world_revision_id == world_ref["world_revision_id"],
        )) is not None

    def author_atlas_artifact_kind(self, work_id, ref):
        c = self.tables["artifacts"].c
        return self.conn.scalar(select(c.kind).where(
            c.work_id == work_id, c.artifact_revision_id == ref["artifact_revision_id"],
            c.artifact_id == ref["artifact_id"], c.sha256 == ref["sha256"],
        ))

    def author_atlas_initial_setup(self, work_id):
        c = self.tables["revisions"].c
        return self.conn.scalar(select(c.provenance["setup_ref"]).where(
            c.work_id == work_id, c.branch_seq == 0,
            c.provenance["kind"].as_string() == "INITIALIZATION",
        ))

    def author_timeline_events(self, world_ref, subjects, subject_time, limit):
        # Match the authoritative point/half-open time semantics before reading event bodies.
        at_point = subject_time["kind"] == "POINT"
        start = subject_time["at"] if at_point else subject_time["interval"]["start"]
        end = start if at_point else subject_time["interval"]["end"]
        upper = "<=" if at_point else "<"
        return list(self.conn.scalars(text(f"""
            WITH candidates AS (
                SELECT event_version_id, occurrence_id, payload
                FROM nf_events
                WHERE work_id = :work_id AND payload #>> '{{occurrence_time,kind}}' = 'EXACT'
                  AND ((payload #>> '{{occurrence_time,at,tick}}')::bigint,
                       (payload #>> '{{occurrence_time,at,phase}}')::integer) >= (:start_tick, :start_phase)
                  AND ((payload #>> '{{occurrence_time,at,tick}}')::bigint,
                       (payload #>> '{{occurrence_time,at,phase}}')::integer) {upper} (:end_tick, :end_phase)
                UNION ALL
                SELECT event_version_id, occurrence_id, payload
                FROM nf_events
                WHERE work_id = :work_id AND coalesce(payload #>> '{{occurrence_time,kind}}', 'UNSPECIFIED') <> 'EXACT'
                  AND (coalesce(payload #>> '{{occurrence_time,kind}}', 'UNSPECIFIED') = 'UNSPECIFIED'
                       OR (((payload #>> '{{occurrence_time,latest,tick}}')::bigint,
                            (payload #>> '{{occurrence_time,latest,phase}}')::integer) >= (:start_tick, :start_phase)
                           AND ((payload #>> '{{occurrence_time,earliest,tick}}')::bigint,
                                (payload #>> '{{occurrence_time,earliest,phase}}')::integer) {upper} (:end_tick, :end_phase)))
            )
            SELECT event.payload
            FROM candidates AS event
            JOIN nf_revision_events AS selected
              ON selected.world_revision_id = :world_revision_id AND selected.occurrence_id = event.occurrence_id
              AND selected.event_version_id = event.event_version_id
            WHERE selected.work_id = :work_id AND selected.branch_id = :branch_id
              AND event.payload->'participants' ?| CAST(:subjects AS text[])
            LIMIT :limit
        """), {**world_ref, "subjects": subjects, "limit": limit,
                "start_tick": start["tick"], "start_phase": start["phase"],
                "end_tick": end["tick"], "end_phase": end["phase"]}))

    def prior_canon_history_cuts(self, work_id, branch_id):
        work = self.one("works", {"work_id": work_id})
        if work["canon_branch_id"] != branch_id:
            return {}
        promotion_table = self.tables["promotions"]
        outbox_table = self.tables["outbox"]
        promotions, outbox = promotion_table.c, outbox_table.c
        rows = self.conn.execute(select(
            promotions.old_world_ref["branch_id"].astext,
            promotions.new_world_ref["branch_id"].astext,
            func.coalesce(outbox.created_at, promotions.created_at),
        ).select_from(promotion_table.outerjoin(
            outbox_table, outbox.dedupe_key == literal_column("'promote:'") + promotions.promotion_id.cast(Text)
        )).where(promotions.work_id == work_id))
        by_successor = {new: (old, promoted_at) for old, new, promoted_at in rows}
        cuts = {}
        while branch_id in by_successor:
            branch_id, promoted_at = by_successor[branch_id]
            cuts[branch_id] = promoted_at
        return cuts

    @staticmethod
    def _author_history_branches(scope_branch, created_at, branch_id, prior_cuts):
        return or_(scope_branch == branch_id, *(
            and_(scope_branch == prior, created_at <= cut) for prior, cut in (prior_cuts or {}).items()
        ))

    def author_history_event(self, work_id, branch_id, event_id, *, prior_cuts=None):
        outbox = self.tables["outbox"].c
        scope_work, scope_branch, has_world_ref = outbox_world_scope(outbox.payload)
        row = self.conn.execute(select(outbox.topic, outbox.payload).where(
            outbox.outbox_id == event_id,
            has_world_ref,
            scope_work == work_id,
            self._author_history_branches(scope_branch, outbox.created_at, branch_id, prior_cuts),
        )).mappings().one_or_none()
        return dict(row) if row is not None else None

    def continuity_original_is_linked(self, work_id, creator, ref, legacy_prefix):
        artifacts = self.tables["artifacts"].c
        request = artifacts.payload["request"]
        review = select(artifacts.artifact_revision_id).where(
            artifacts.work_id == work_id,
            artifacts.kind == "CONTINUITY_REVIEW",
            artifacts.created_by == creator,
            or_(request["original_review_ref"] == ref,
                request["reason"].astext.endswith(legacy_prefix + ref["artifact_revision_id"])),
        )
        return self.conn.scalar(select(review.exists()))

    def author_history_page(self, work_id, branch_id, topics, cursor, limit, *,
                            scene_drafts_only=False, prior_cuts=None):
        outbox = self.tables["outbox"].c
        scope_work, scope_branch, has_world_ref = outbox_world_scope(outbox.payload)
        order = (outbox.created_at, outbox.outbox_id)
        events = select(outbox.outbox_id, outbox.topic, outbox.created_at, outbox.payload).where(
            has_world_ref,
            scope_work == work_id,
            outbox.topic.in_(topics),
        )
        if scene_drafts_only:
            events = events.where((outbox.topic != "author.draft_submitted") | outbox.payload["scene_id"].astext.is_not(None))
        if cursor is not None:
            events = events.where(tuple_(*order) < tuple(cursor[column.key] for column in order))
        ordered = events.order_by(*(column.desc() for column in order)).limit(limit)
        current = ordered.where(scope_branch == branch_id)
        if prior_cuts:
            # Page each indexed branch first. No branch can contribute more
            # than the requested number of rows to the merged result.
            slices = [current, *(ordered.where(scope_branch == prior, outbox.created_at <= cut)
                                 for prior, cut in prior_cuts.items())]
            merged = union_all(*(select(item.subquery()) for item in slices)).subquery()
            page = select(merged).order_by(merged.c.created_at.desc(), merged.c.outbox_id.desc()).limit(limit).subquery()
        else:
            page = current.subquery()

        artifacts = self.tables["artifacts"]
        raw_revision_id = page.c.payload[("revision_ref", "artifact_revision_id")].astext
        # Invalid persisted references leave this event without draft fields.
        valid_draft_ref = and_(
            page.c.topic == "author.draft_submitted", func.pg_input_is_valid(raw_revision_id, "uuid")
        )
        revision_id = case((valid_draft_ref, raw_revision_id.cast(artifacts.c.artifact_revision_id.type)))
        draft_fields = case((
            artifacts.c.artifact_revision_id.is_not(None),
            func.jsonb_build_object(
                "reason", artifacts.c.payload["reason"],
                "changed_fields", artifacts.c.payload["changed_fields"],
                "annotation_change", artifacts.c.payload["annotation_change"],
                type_=artifacts.c.payload.type,
            ),
        )).label("draft_fields")
        detail = page.c.payload.op("-", return_type=page.c.payload.type)(
            literal_column("ARRAY['manifest', 'report', 'changed_node_ids', 'fenced_task_ids']")
        ).label("payload")
        query = select(
            page.c.outbox_id, page.c.topic, page.c.created_at, detail, draft_fields,
        ).select_from(
            page.outerjoin(artifacts, and_(
                artifacts.c.artifact_revision_id == revision_id,
                artifacts.c.work_id == work_id,
            ))
        ).order_by(page.c.created_at.desc(), page.c.outbox_id.desc())
        return [dict(row) for row in self.conn.execute(query).mappings()]

    def add(self, name, values, *, ignore_conflict=False):
        q = insert(self.tables[name]).values(**values)
        if ignore_conflict:
            q = q.on_conflict_do_nothing()
        self.conn.execute(q)

    def add_many(self, name, values):
        """Insert bounded batches inside the caller's existing transaction.

        No conflict is ignored and no commit is introduced. A later failure
        rolls every batch back with the surrounding context/receipt changes.
        """
        values = list(values)
        for offset in range(0, len(values), 256):
            self.conn.execute(insert(self.tables[name]).values(values[offset:offset + 256]))

    def change(self, name, where, values):
        t = self.tables[name]
        q = update(t).where(*(t.c[k] == v for k, v in where.items())).values(**values)
        return self.conn.execute(q).rowcount

    def bump(self, work_id, branch_id, keys):
        unique_keys = list(set(keys))
        if unique_keys:
            # Order conflicting rows as the former sorted loop did. COLLATE "C"
            # compares UTF-8 bytes, which preserves Unicode code point order.
            self.conn.execute(text("""
                INSERT INTO nf_scopes (work_id, branch_id, scope_key, version)
                SELECT :work_id, :branch_id, key, 1
                FROM unnest(CAST(:keys AS text[])) AS requested(key)
                ORDER BY key COLLATE "C"
                ON CONFLICT (work_id, branch_id, scope_key)
                DO UPDATE SET version = nf_scopes.version + 1
            """), {"work_id": work_id, "branch_id": branch_id, "keys": unique_keys})
        return self.scope_map(work_id, branch_id)

    def scope_map(self, work_id, branch_id):
        return {r["scope_key"]:r["version"] for r in self.many("scopes", {"work_id":work_id,"branch_id":branch_id}, order=["scope_key"])}

    def ancestor(self, older, newer):
        if any(older[k] != newer[k] for k in ("work_id", "branch_id")):
            return False
        # Immutable single-parent chain plus composite FKs; verify reachability,
        # never infer cross-branch ancestry from integer sequence alone. Only
        # identity/parent metadata is needed: loading two full JSONB world
        # projections here adds decoding and allocation to every guarded write.
        # Scope BOTH the starting row and every recursive edge, so a forged
        # work/branch around a real revision cannot prove ancestry.
        return bool(self.conn.execute(text("""
          WITH RECURSIVE chain AS (
            SELECT world_revision_id,parent_revision_id FROM nf_revisions
            WHERE world_revision_id=:new AND work_id=:work AND branch_id=:branch
            UNION ALL
            SELECT r.world_revision_id,r.parent_revision_id FROM nf_revisions r
            JOIN chain c ON r.world_revision_id=c.parent_revision_id
            WHERE r.work_id=:work AND r.branch_id=:branch
          ) SELECT EXISTS(SELECT 1 FROM chain WHERE world_revision_id=:old)
        """), {"new":newer["world_revision_id"],"old":older["world_revision_id"],
                 "work": newer["work_id"], "branch": newer["branch_id"]}).scalar_one())

    def now(self):
        return self.conn.execute(select(func.clock_timestamp())).scalar_one()

    def outbox(self, topic, aggregate_type, aggregate_id, payload, dedupe_key):
        from novel_factory.orchestration.tasks import enqueue_outbox
        return enqueue_outbox(self.conn, self.tables, topic, aggregate_type, aggregate_id, payload, dedupe_key)
