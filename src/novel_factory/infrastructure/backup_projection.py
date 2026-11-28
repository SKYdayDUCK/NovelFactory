"""Project a private staging database onto complete, selected work histories."""

from uuid import UUID

from sqlalchemy import MetaData, and_, cast, delete, false, func, or_, select, text, true
from sqlalchemy.dialects.postgresql import TEXT
from sqlalchemy.schema import AddConstraint, DropConstraint

from novel_factory.domain.errors import DomainError

_HISTORY_OWNERS = {
    "approval": ("nf_approvals", "approval_id"),
    "artifact": ("nf_artifacts", "artifact_revision_id"),
    "audit": ("nf_audit_events", "event_id"),
    "branch": ("nf_branches", "branch_id"),
    "budget": ("nf_budgets", "budget_id"),
    "conflict": ("nf_conflict_cases", "case_id"),
    "grant": ("nf_grants", "grant_id"),
    "installation": ("nf_delegation_installations", "installation_id"),
    "revision": ("nf_revisions", "world_revision_id"),
    "task": ("nf_tasks", "task_id"),
    "work": ("nf_works", "work_id"),
}
_OBJECT_OWNERS = {
    "artifact": ("nf_artifacts", "artifact_revision_id"),
    "context": ("nf_contexts", "context_bundle_id"),
    "event": ("nf_events", "event_version_id"),
    "task_result": ("nf_task_results", "result_id"),
}
_INSTALLATION_TABLES = {"alembic_version", "nf_contract_baseline"}
_RESET_TABLES = {"nf_bus_quarantine", "nf_service_diagnostics", "nf_runtime_org_share"}


class _Projection:
    def __init__(self, connection, work_ids):
        metadata = MetaData(schema="public")
        metadata.reflect(bind=connection)
        self.tables = {table.name: table for table in metadata.tables.values()}
        self.work_ids = [UUID(value) for value in work_ids]
        params = {"works": self.work_ids}
        self.series_ids = list(connection.scalars(text("""
            WITH RECURSIVE inherited(series_id) AS (
                SELECT series_id FROM nf_library_memberships WHERE work_id = ANY(CAST(:works AS uuid[]))
                UNION
                SELECT s.parent_series_id FROM nf_library_series AS s JOIN inherited AS i USING (series_id)
                WHERE s.parent_series_id IS NOT NULL
            )
            SELECT series_id FROM inherited
        """), params))
        self.setting_ids = list(connection.scalars(text("""
            SELECT DISTINCT setting_id FROM nf_library_setting_versions WHERE work_id = ANY(CAST(:works AS uuid[]))
        """), params))

    def _owned(self, value, name, identifier):
        parent = self.tables[name].alias()
        return select(1).select_from(parent).where(
            cast(parent.c[identifier], TEXT) == cast(value, TEXT), self.where(name, parent),
        ).exists()

    def where(self, name, row):
        cols = row.c
        if "work_id" in cols:
            return cols.work_id.in_(self.work_ids)
        if name in _INSTALLATION_TABLES:
            return true()
        if name in _RESET_TABLES:
            return false()
        if name == "nf_library_series":
            return cols.series_id.in_(self.series_ids)
        if name == "nf_library_settings":
            return cols.setting_id.in_(self.setting_ids)
        if name == "nf_library_universes":
            series, settings = (self.tables[key].alias() for key in ("nf_library_series", "nf_library_settings"))
            history = self.tables["nf_outbox"].alias()
            return or_(cols.universe_id.in_(select(series.c.universe_id).where(self.where(series.original.name, series))),
                       cols.universe_id.in_(select(settings.c.universe_id).where(self.where(settings.original.name, settings))),
                       select(1).select_from(history).where(
                           history.c.aggregate_type == "universe", history.c.aggregate_id == cast(cols.universe_id, TEXT),
                           self._library_work_receipt(history.c.payload)).exists())
        if name in {"nf_dispatch_limits", "nf_runtime_limits"}:
            return or_(func.lower(cols.scope) != "work", cols.subject.in_(["*", *map(str, self.work_ids)]))
        if name == "nf_task_commands":
            return or_(self._owned(cols.receipt["task_id"].as_string(), "nf_tasks", "task_id"),
                       self._owned(cols.receipt["branch_id"].as_string(), "nf_branches", "branch_id"),
                       self._owned(cols.receipt["work_id"].as_string(), "nf_works", "work_id"))
        if name == "nf_outbox":
            return or_(*[
                and_(cols.aggregate_type == kind, self._owned(cols.aggregate_id, target, identifier))
                for kind, (target, identifier) in _HISTORY_OWNERS.items()
            ], self._history_payload(cols.payload),
                       and_(cols.topic == "library.changed", self._library_receipt(cols)))
        if name == "nf_inbox":
            return self._owned(cols.message_id, "nf_outbox", "outbox_id")
        if name == "nf_object_refs":
            return or_(*[
                and_(cols.owner_type == kind, self._owned(cols.owner_id, target, identifier))
                for kind, (target, identifier) in _OBJECT_OWNERS.items()
            ])
        if name == "nf_objects":
            references = self.tables["nf_object_refs"].alias()
            return or_(cols.hash.in_(select(references.c.object_hash).where(self.where("nf_object_refs", references))),
                       *[self._owned(cols.hash, target, field) for target, field in (
                           ("nf_artifacts", "sha256"), ("nf_events", "object_hash"), ("nf_task_results", "payload_hash"))])
        constraints = self.tables[name].foreign_key_constraints
        if not constraints:
            raise DomainError("RESTORE_PROJECTION_UNSUPPORTED", "Snapshot contains an unclassified table")
        parents, matches = [], []
        for key in sorted(constraints, key=lambda item: item.name or ""):
            target = key.referred_table
            if target.name == "nf_objects":
                continue
            parent = target.alias()
            match = select(1).select_from(parent).where(
                self.where(target.name, parent),
                *[cols[element.parent.name] == parent.c[element.column.name] for element in key.elements],
            ).exists()
            matches.append(match)
            parents.append(or_(match, or_(*[cols[element.parent.name].is_(None) for element in key.elements])))
        if not parents:
            raise DomainError("RESTORE_PROJECTION_UNSUPPORTED", "Snapshot table has no scoped parent")
        return and_(or_(*matches), *parents)

    def _history_payload(self, payload):
        return or_(
            self._owned(payload["world_ref"]["work_id"].as_string(), "nf_works", "work_id"),
            self._owned(payload["input_world_ref"]["work_id"].as_string(), "nf_works", "work_id"),
            *[self._owned(payload[field]["artifact_revision_id"].as_string(), "nf_artifacts", "artifact_revision_id")
              for field in ("board_ref", "plan_ref", "release_ref", "settlement_ref")],
        )

    def _library_work_receipt(self, payload):
        kind = payload["kind"].as_string()
        source = payload["scope_refs"][0]["work_id"].as_string()
        target = payload["scope_refs"][1]["work_id"].as_string()
        return or_(
            and_(kind.in_(["put_membership", "remove_membership"]),
                 self._owned(payload["member_world_ref"]["work_id"].as_string(), "nf_works", "work_id")),
            and_(kind == "publish_setting", self._owned(source, "nf_works", "work_id")),
            and_(kind == "pin_setting", self._owned(target, "nf_works", "work_id"),
                 self._owned(source, "nf_works", "work_id")),
        )

    def _library_receipt(self, cols):
        kind = cols.payload["kind"].as_string()
        return or_(
            self._library_work_receipt(cols.payload),
            and_(kind.in_(["create_universe", "rename_universe"]),
                 self._owned(cols.aggregate_id, "nf_library_universes", "universe_id")),
            and_(kind == "put_series",
                 self._owned(cols.payload["series_id"].as_string(), "nf_library_series", "series_id")),
        )


def _retained_keys(connection, work_ids):
    projection = _Projection(connection, work_ids)
    kept = {}
    constraints = []
    for index, (name, table) in enumerate(sorted(projection.tables.items())):
        constraints.extend(table.foreign_key_constraints)
        if name in _INSTALLATION_TABLES:
            continue
        columns = tuple(table.primary_key.columns)
        if not columns:
            raise DomainError("RESTORE_PROJECTION_UNSUPPORTED", "Snapshot contains a table without a stable key")
        temporary = f"keep_scope_{index}"
        query = select(*columns).where(projection.where(name, table))
        sql = query.compile(dialect=connection.dialect, compile_kwargs={"literal_binds": True})
        connection.exec_driver_sql(f"CREATE TEMP TABLE {temporary} ON COMMIT DROP AS {sql}")
        kept[name] = (temporary, columns)
    return projection, kept, constraints


def _key_join(quote, columns, row, kept):
    return " AND ".join(f"{row}.{quote(column.name)} = {kept}.{quote(column.name)}" for column in columns)


def staged_scope_conflicts(connection, work_ids):
    _, kept, constraints = _retained_keys(connection, work_ids)
    quote = connection.dialect.identifier_preparer.quote
    conflicts = []
    for constraint in constraints:
        child, parent = constraint.table.name, constraint.referred_table.name
        if parent not in kept:
            continue
        linked = " AND ".join(
            f"child.{quote(element.parent.name)} = parent.{quote(element.column.name)}" for element in constraint.elements
        )
        required = " AND ".join(f"child.{quote(element.parent.name)} IS NOT NULL" for element in constraint.elements)
        parent_keep, parent_columns = kept[parent]
        parent_join = _key_join(quote, parent_columns, "parent", "retained_parent")
        child_join = ""
        if child in kept:
            child_keep, child_columns = kept[child]
            child_join = f"JOIN {child_keep} retained_child ON " + _key_join(quote, child_columns, "child", "retained_child")
        missing = connection.exec_driver_sql(f"""
            SELECT EXISTS (
                SELECT 1 FROM public.{quote(child)} child {child_join}
                WHERE {required} AND NOT EXISTS (
                    SELECT 1 FROM public.{quote(parent)} parent
                    JOIN {parent_keep} retained_parent ON {parent_join}
                    WHERE {linked}
                )
            )
        """).scalar_one()
        if missing:
            conflicts.append({"constraint": constraint.name, "record_table": child, "required_table": parent})
    return sorted(conflicts, key=lambda row: (row["record_table"], row["constraint"]))


def project_staging_database(connection, work_ids):
    """Prune only the private staging database, then validate every original foreign key."""
    if not connection.engine.url.database.startswith("nf_restore_stage_"):
        raise ValueError("Projection requires a private restore staging database")
    projection, kept, constraints = _retained_keys(connection, work_ids)
    quote = connection.dialect.identifier_preparer.quote
    for constraint in constraints:
        connection.execute(DropConstraint(constraint))
    triggers = list(connection.execute(text("""
        SELECT rel.relname, trigger.tgname, trigger.tgenabled
        FROM pg_trigger AS trigger
        JOIN pg_class AS rel ON rel.oid = trigger.tgrelid
        JOIN pg_namespace AS ns ON ns.oid = rel.relnamespace
        WHERE ns.nspname = 'public' AND NOT trigger.tgisinternal AND trigger.tgenabled <> 'D'
    """)))
    for table, trigger, _ in triggers:
        connection.exec_driver_sql(f"ALTER TABLE public.{quote(table)} DISABLE TRIGGER {quote(trigger)}")
    for name, (temporary, columns) in kept.items():
        match = _key_join(quote, columns, "victim", "kept")
        connection.exec_driver_sql(
            f"DELETE FROM public.{quote(name)} AS victim "
            f"WHERE NOT EXISTS (SELECT 1 FROM {temporary} AS kept WHERE {match})"
        )
    for constraint in constraints:
        connection.execute(AddConstraint(constraint))
    trigger_modes = {"O": "", "A": " ALWAYS", "R": " REPLICA"}
    for table, trigger, mode in triggers:
        connection.exec_driver_sql(f"ALTER TABLE public.{quote(table)} ENABLE{trigger_modes[mode]} TRIGGER {quote(trigger)}")
    return {
        "object_hashes": list(connection.scalars(select(projection.tables["nf_objects"].c.hash))),
        "work_ids": [str(value) for value in connection.scalars(select(projection.tables["nf_works"].c.work_id))],
    }
