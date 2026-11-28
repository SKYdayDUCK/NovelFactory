"""Plan a work or series recovery against an immutable, verified backup."""

from uuid import UUID

from sqlalchemy import inspect, literal, text

from novel_factory.application.kernel import require
from novel_factory.domain.canonical import fingerprint

_INDIRECT_OWNERS = {
    "nf_call_attempts": ("nf_tasks", "task_id", "task_id"),
    "nf_conflict_resolutions": ("nf_conflict_cases", "case_id", "case_id"),
    "nf_delegation_receipts": ("nf_delegation_installations", "installation_id", "installation_id"),
    "nf_delegation_slots": ("nf_delegation_installations", "installation_id", "installation_id"),
    "nf_dispatch_slots": ("nf_tasks", "task_id", "task_id"),
    "nf_quota_retry_deadlines": ("nf_tasks", "task_id", "task_id"),
    "nf_resume_grants": ("nf_grants", "grant_id", "grant_id"),
    "nf_runtime_permits": ("nf_tasks", "task_id", "task_id"),
    "nf_runtime_unsent": ("nf_call_attempts", "attempt_id", "attempt_id"),
    "nf_semantic_read_supplements": ("nf_semantic_reads", "observation_id", "observation_id"),
    "nf_simulation_intents": ("nf_simulation_interactions", "interaction_id", "interaction_id"),
    "nf_task_executions": ("nf_tasks", "task_id", "task_id"),
    "nf_task_inputs": ("nf_tasks", "task_id", "task_id"),
    "nf_trace_tasks": ("nf_tasks", "task_id", "task_id"),
    "nf_workflow_edges": ("nf_tasks", "task_id", "task_id"),
    "nf_workflow_waits": ("nf_tasks", "task_id", "task_id"),
}


def _rows(connection, statement, **params):
    return [dict(row) for row in connection.execute(text(statement), params).mappings()]


def _identifiers(values):
    return {str(UUID(str(value))) for value in values}


def selection_catalog(connection):
    works = _rows(connection, """
            SELECT work_id::text AS work_id, name, canon_branch_id::text AS canon_branch_id
            FROM nf_works ORDER BY name, work_id
        """)
    series = _rows(connection, """
            SELECT s.series_id::text AS series_id, s.parent_series_id::text AS parent_series_id,
                   s.title, u.universe_id::text AS universe_id, u.title AS universe_title
            FROM nf_library_series AS s
            JOIN nf_library_universes AS u USING (universe_id)
            ORDER BY u.title, s.title, s.series_id
        """) if inspect(connection).has_table("nf_library_series", schema="public") else []
    return {"works": works, "series": series}


def _foreign_dependencies(connection):
    schema = inspect(connection)
    scoped = {table for (_, table), columns in schema.get_multi_columns(schema="public").items()
              if any(column["name"] == "work_id" for column in columns)}
    quote = connection.dialect.identifier_preparer.quote

    def owner(table, alias):
        if table in scoped:
            return "", f"{alias}.work_id"
        link = _INDIRECT_OWNERS.get(table)
        if link is None:
            return "", None
        parent, column, remote = link
        related = alias + "_owner"
        joins, work = owner(parent, related)
        return (f" JOIN public.{quote(parent)} {related} ON {alias}.{quote(column)} = {related}.{quote(remote)}" + joins,
                work)

    queries = []
    for (_, child), keys in schema.get_multi_foreign_keys(schema="public").items():
        owned_child, child_work = owner(child, "child")
        if child_work is None:
            continue
        for key in keys:
            parent = key["referred_table"]
            pairs = tuple(zip(key["constrained_columns"], key["referred_columns"]))
            if ("work_id", "work_id") in pairs:
                continue
            if (child, parent) in {("nf_workflow_edges", "nf_tasks"),
                                   ("nf_library_setting_pins", "nf_library_setting_versions")}:
                continue
            owned_parent, parent_work = owner(parent, "parent")
            if parent_work is None:
                continue
            match = " AND ".join(f"child.{quote(a)} = parent.{quote(b)}" for a, b in pairs)
            title = literal(parent.removeprefix("nf_")).compile(
                dialect=connection.dialect, compile_kwargs={"literal_binds": True},
            )
            queries.append(f"""
                SELECT DISTINCT 'LINKED_RECORD' AS kind, {child_work}::text AS work_id,
                       {parent_work}::text AS required_work_id, parent.{quote(pairs[0][1])}::text AS reference_id,
                       {title} AS title
                FROM public.{quote(child)} child
                {owned_child}
                JOIN public.{quote(parent)} parent ON {match}
                {owned_parent}
                WHERE {child_work} = ANY(CAST(:work_ids AS uuid[])) AND {parent_work} <> {child_work}
            """)
    return queries


def plan_restore_selection(connection, backup_id, work_ids=(), series_ids=()):
    catalog = selection_catalog(connection)
    works = {row["work_id"]: row for row in catalog["works"]}
    series = {row["series_id"]: row for row in catalog["series"]}
    direct, selected_series = _identifiers(work_ids), _identifiers(series_ids)
    require(direct <= works.keys() and selected_series <= series.keys(), "RESTORE_SCOPE_NOT_FOUND",
            "A selected work or series is absent from this backup")

    descendants = set(selected_series)
    frontier = descendants.copy()
    while frontier:
        frontier = {key for key, row in series.items()
                    if row["parent_series_id"] in frontier and key not in descendants}
        descendants.update(frontier)

    memberships = _rows(connection, """
        SELECT DISTINCT work_id::text AS work_id FROM nf_library_memberships
        WHERE series_id = ANY(CAST(:series_ids AS uuid[]))
    """, series_ids=sorted(descendants)) if descendants else []
    requested = direct | {row["work_id"] for row in memberships}
    require(requested, "RESTORE_SCOPE_EMPTY", "The selection contains no works")

    included = set(requested)
    frontier = set(requested)
    dependencies = []
    foreign = _foreign_dependencies(connection)
    while frontier:
        rows = _rows(connection, " UNION ".join(["""
            SELECT DISTINCT 'PINNED_SETTING' AS kind, p.work_id::text AS work_id,
                   v.work_id::text AS required_work_id, v.setting_version_id::text AS reference_id,
                   s.title AS title
            FROM nf_library_setting_pins AS p
            JOIN nf_library_setting_versions AS v USING (setting_version_id)
            JOIN nf_library_settings AS s ON s.setting_id = v.setting_id
            WHERE p.work_id = ANY(CAST(:work_ids AS uuid[])) AND v.work_id <> p.work_id
            UNION
            SELECT DISTINCT 'TASK_PREREQUISITE', task.work_id::text, predecessor.work_id::text,
                   predecessor.task_id::text, predecessor.task_kind
            FROM nf_workflow_edges AS e
            JOIN nf_tasks AS task ON task.task_id = e.task_id
            JOIN nf_tasks AS predecessor ON predecessor.task_id = e.predecessor_id
            WHERE task.work_id = ANY(CAST(:work_ids AS uuid[])) AND predecessor.work_id <> task.work_id
            UNION
            SELECT DISTINCT 'LINKED_ARTIFACT', a.work_id::text, ref.work_id::text,
                   ref.artifact_revision_id::text, ref.kind
            FROM nf_artifacts AS a
            CROSS JOIN LATERAL jsonb_path_query(a.payload, '$.** ? (exists(@.artifact_revision_id) && exists(@.sha256))') AS link(value)
            JOIN nf_artifacts AS ref ON ref.artifact_revision_id::text = link.value ->> 'artifact_revision_id'
                                     AND ref.sha256 = link.value ->> 'sha256'
            WHERE a.work_id = ANY(CAST(:work_ids AS uuid[])) AND ref.work_id <> a.work_id
            UNION
            SELECT DISTINCT 'LIBRARY_HISTORY', target.work_id::text, source.work_id::text,
                   o.outbox_id::text, '设定采纳回执'
            FROM nf_outbox AS o
            JOIN nf_works AS source ON source.work_id::text = o.payload #>> '{scope_refs,0,work_id}'
            JOIN nf_works AS target ON target.work_id::text = o.payload #>> '{scope_refs,1,work_id}'
            WHERE o.topic = 'library.changed' AND o.payload ->> 'kind' = 'pin_setting'
              AND target.work_id = ANY(CAST(:work_ids AS uuid[])) AND source.work_id <> target.work_id
        """, *foreign]) + " ORDER BY kind, work_id, required_work_id, reference_id, title", work_ids=sorted(frontier))
        dependencies.extend(rows)
        frontier = {row["required_work_id"] for row in rows} - included
        included.update(frontier)

    included_series = _rows(connection, """
        WITH RECURSIVE retained(series_id) AS (
            SELECT series_id FROM nf_library_memberships WHERE work_id = ANY(CAST(:work_ids AS uuid[]))
            UNION
            SELECT s.parent_series_id FROM nf_library_series AS s JOIN retained AS r USING (series_id)
            WHERE s.parent_series_id IS NOT NULL
        )
        SELECT series_id::text AS series_id FROM retained ORDER BY series_id
    """, work_ids=sorted(included))
    plan = {
        "backup_id": backup_id,
        "selection": {"work_ids": sorted(direct), "series_ids": sorted(selected_series)},
        "requested_work_ids": sorted(requested),
        "works": [works[key] for key in sorted(included)],
        "series": [series[row["series_id"]] for row in included_series],
        "dependencies": dependencies,
    }
    return {**plan, "preview_hash": fingerprint(plan)}
