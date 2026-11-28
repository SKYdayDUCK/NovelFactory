"""Exact manuscript evidence and review decisions for adopted settings."""

from uuid import UUID, uuid4

from sqlalchemy import func, select, tuple_

from novel_factory.application.authorization import Principal
from novel_factory.application.kernel import require, world_ref
from novel_factory.application.library_settings import allows_dossier, setting_scope, setting_version, source_material
from novel_factory.application.publication_impacts import published_passages
from novel_factory.application.world_drafts import allows_editorial_branch
from novel_factory.domain.canonical import fingerprint
from novel_factory.domain.reconciliation import span_for


def _id(value):
    return str(UUID(value))


def _licensed_assignee(grant, branch_id):
    return grant["active"] and allows_editorial_branch(grant, branch_id) and "ARTIFACT_WRITE" in grant["capabilities"]


def _entries(repo, table, scope, sort_key, after, visible_versions):
    table = repo.tables[table]
    key = table.c[sort_key]
    query = select(table).filter_by(**scope).order_by(key).limit(51)
    version_columns = ("setting_version_id",) if sort_key == "usage_id" else ("from_version_id", "to_version_id")
    for column in version_columns:
        query = query.where(table.c[column].in_(visible_versions))
    if after:
        query = query.where(key > _id(after))
    rows = [dict(row) for row in repo.conn.execute(query).mappings()]
    return rows[:50], rows[49][sort_key] if len(rows) > 50 else None


class SettingImpactDesk:
    def __init__(self, library):
        self.library = library
        self.kernel = library.kernel

    def _scope(self, repo, universe_id, setting_id, membership_id):
        self.library.authorize(repo)
        universe = self.library._universe(repo, _id(universe_id))
        entry = repo.one("library_settings", {"universe_id": universe["universe_id"], "setting_id": _id(setting_id)})
        require(entry, "VIEW_DENIED", "Library resource unavailable")
        target, desk = self.library._membership(repo, _id(membership_id), universe_id=universe["universe_id"])
        scope = {key: target[key] for key in ("work_id", "branch_id")}
        return universe, entry, desk, scope

    def _version(self, repo, universe, entry, version_id):
        _, version = setting_version(repo, universe["universe_id"], entry["setting_id"], _id(version_id))
        source = world_ref(version)
        _, _, grant = self.library._desk(repo, source["work_id"], source["branch_id"])
        return version, source_material(self.library, repo, version, grant)

    @staticmethod
    def _evidence(desk, scene_id, revision_ref, start, end, excerpt):
        draft = desk.read(scene_id=scene_id)
        require(draft["current_ref"] == revision_ref and draft["draft"], "DRAFT_VERSION_CONFLICT",
                "The scene draft changed before the passage was selected")
        fields = draft["draft"]["fields"]
        body = fields.get("scene_text", "")
        span = span_for(body, start, end)
        require(body[start:end] == excerpt, "INVALID_EVIDENCE", "Passage differs from the exact draft")
        return {"scene_id": scene_id, "draft_ref": revision_ref, "span": span, "excerpt": excerpt,
                "placement": fields.get("placement", {}), "review_world_ref": draft["world_ref"]}

    def _write_scope(self, repo, desk, scope, topic, request):
        require(self.library.binding.writable, "VIEW_DENIED", "Library resource unavailable")
        desk.authorize(repo, "ARTIFACT_WRITE", allow_replay=True)
        branch = repo.one("branches", scope, lock="update")
        key = topic + ":" + fingerprint([self.library.principal.principal_id, scope, request["idempotency_key"]])
        return branch, key, fingerprint(request)

    @staticmethod
    def _replay(repo, key, request_hash):
        saved = repo.one("outbox", {"dedupe_key": key})
        if saved:
            require(saved["payload"]["request_hash"] == request_hash, "IDEMPOTENCY_CONFLICT",
                    "This command key already belongs to another setting edit")
            return saved["payload"]["receipt"]
        return None

    @staticmethod
    def _log(repo, scope, topic, key, request_hash, world, receipt):
        repo.outbox(topic, "branch", scope["branch_id"],
                    {"world_ref": world, "request_hash": request_hash, "receipt": receipt}, key)

    def read(self, universe_id, setting_id, target_membership_id, setting_version_id=None, scene_id=None,
             scene_cursor=None, usage_after=None, impact_after=None):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            universe, entry, desk, scope = self._scope(repo, universe_id, setting_id, target_membership_id)
            filter_ = {**scope, "setting_id": entry["setting_id"]}
            pin = repo.one("library_setting_pins", filter_)
            versions = repo.tables["library_setting_versions"].c
            readable = setting_scope(repo, self.library)
            visible_versions = select(versions.setting_version_id).where(
                versions.setting_id == entry["setting_id"],
                tuple_(versions.work_id, versions.branch_id).in_(list(readable)),
            )
            require(repo.conn.scalar(visible_versions.limit(1)), "VIEW_DENIED", "Library resource unavailable")
            adopted = None
            if pin:
                version, content = self._version(repo, universe, entry, pin["setting_version_id"])
                adopted = {**version, "content": content}
            comparison = None
            if setting_version_id is not None:
                if adopted and adopted["setting_version_id"] == _id(setting_version_id):
                    candidate, content = adopted, adopted["content"]
                else:
                    candidate, content = self._version(repo, universe, entry, setting_version_id)
                usage = repo.tables["library_setting_usages"]
                affected = repo.conn.scalar(select(func.count()).select_from(usage).filter_by(**filter_).where(
                    usage.c.setting_version_id != candidate["setting_version_id"],
                    usage.c.setting_version_id.in_(visible_versions)))
                comparison = {"setting_version_id": candidate["setting_version_id"], "version_number": candidate["version_number"],
                              "source_changed": not adopted or adopted["content"] != content,
                              "content": content, "affected_usage_count": affected}
            usages, next_usage = _entries(repo, "library_setting_usages", filter_, "usage_id", usage_after, visible_versions)
            impacts, next_impact = _entries(repo, "library_setting_impacts", filter_, "impact_id", impact_after, visible_versions)
            scenes = desk.list_scenes(cursor=scene_cursor)
            can_edit = self.library.binding.writable and scenes["can_submit"]
            candidates = repo.many("grants", {"work_id": scope["work_id"], "active": True},
                                   order=("role_id", "grant_id")) if can_edit else ()
            return {
                "setting": entry,
                "pin": pin,
                "adopted": adopted,
                "comparison": comparison,
                "usages": usages,
                "next_usage": next_usage,
                "impacts": impacts,
                "next_impact": next_impact,
                "scenes": scenes,
                "can_edit": can_edit,
                "can_read_publications": allows_dossier(desk.authorize(repo)),
                "scene": desk.read(scene_id=_id(scene_id)) if scene_id else None,
                "assignees": [
                    {key: row[key] for key in ("grant_id", "principal_id", "role_id")}
                    for row in candidates if _licensed_assignee(row, scope["branch_id"])
                ],
            }

    def publications(self, universe_id, setting_id, target_membership_id, impact_id, cursor=None, limit=10):
        with self.kernel.objects.lock(), self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            universe, entry, desk, scope = self._scope(repo, universe_id, setting_id, target_membership_id)
            impact = repo.one("library_setting_impacts", {**scope, "setting_id": entry["setting_id"],
                                                           "impact_id": _id(impact_id)})
            require(impact, "VIEW_DENIED", "Setting impact unavailable")
            for name in ("from_version_id", "to_version_id"):
                self._version(repo, universe, entry, impact[name])
            return published_passages(repo, desk, impact["original"], cursor, int(limit))

    def record(self, universe_id, setting_id, target_membership_id, **request):
        with self.kernel.db.uow() as repo:
            universe, entry, desk, scope = self._scope(repo, universe_id, setting_id, target_membership_id)
            branch, key, request_hash = self._write_scope(repo, desk, scope, "setting-usage",
                                                           {"setting_id": entry["setting_id"], **request})
            if saved := self._replay(repo, key, request_hash):
                self._version(repo, universe, entry, saved["setting_version_id"])
                return saved
            desk.require_editable(branch)
            fields = {**scope, "setting_id": entry["setting_id"]}
            pin = repo.one("library_setting_pins", fields)
            require(pin and pin["setting_version_id"] == _id(request["setting_version_id"]),
                    "SETTING_PIN_CONFLICT", "This setting selection is no longer adopted")
            self._version(repo, universe, entry, pin["setting_version_id"])
            scene = _id(request["scene_id"])
            evidence = self._evidence(desk, scene, request["revision_ref"], **request["passage"])
            row = {**fields, "usage_id": str(uuid4()), "setting_version_id": pin["setting_version_id"],
                   "scene_id": scene, "evidence": evidence}
            repo.add("library_setting_usages", row)
            self._log(repo, scope, "author.setting_usage_recorded", key, request_hash, evidence["review_world_ref"], row)
            return row

    def review(self, universe_id, setting_id, target_membership_id, impact_id, **request):
        with self.kernel.db.uow() as repo:
            universe, entry, desk, scope = self._scope(repo, universe_id, setting_id, target_membership_id)
            selector = {**scope, "setting_id": entry["setting_id"], "impact_id": _id(impact_id)}
            branch, key, request_hash = self._write_scope(repo, desk, scope, "setting-impact",
                                                           {"impact_id": selector["impact_id"], **request})
            if saved := self._replay(repo, key, request_hash):
                self._version(repo, universe, entry, saved["from_version_id"])
                self._version(repo, universe, entry, saved["to_version_id"])
                return saved
            desk.require_editable(branch)
            impact = repo.one("library_setting_impacts", selector, lock="update")
            require(impact, "VIEW_DENIED", "Library resource unavailable")
            require(impact["epoch"] == request["expected_epoch"] and impact["status"] not in {"CLOSED", "SUPERSEDED"},
                    "SETTING_REVIEW_CONFLICT", "The setting review changed")
            self._version(repo, universe, entry, impact["from_version_id"])
            self._version(repo, universe, entry, impact["to_version_id"])
            pin = repo.one("library_setting_pins", {**scope, "setting_id": entry["setting_id"]})
            require(pin and pin["setting_version_id"] == impact["to_version_id"], "SETTING_PIN_CONFLICT",
                    "A different setting version is now adopted")
            scene = impact["original"]["scene_id"]
            world = {**scope, "world_revision_id": branch["head_revision_id"]}
            change = request["change"]
            action = change["kind"]
            if action == "ASSIGN":
                values = self._assign(repo, scope, change)
            elif action == "RECHECK":
                evidence = self._evidence(desk, scene, change["revision_ref"], **change["passage"])
                values = {"status": "RECHECKED", "verification": {"evidence": evidence,
                          "decision": change["decision"], "reason": change["reason"], "reviewer": desk.principal.principal_id}}
            else:
                require(action == "CLOSE" and impact["status"] == "RECHECKED", "SETTING_REVIEW_CONFLICT",
                        "Recheck the exact current passage before closing this review")
                evidence = impact["verification"]["evidence"]
                current = desk.read(scene_id=scene)
                require(current["current_ref"] == evidence["draft_ref"] and world == evidence["review_world_ref"],
                        "SETTING_REVIEW_STALE", "The draft or world changed after rechecking")
                repo.change("library_setting_usages", {**scope, "usage_id": impact["usage_id"]},
                            {"setting_version_id": impact["to_version_id"], "evidence": evidence})
                values = {"status": "CLOSED"}
            values["epoch"] = impact["epoch"] + 1
            repo.change("library_setting_impacts", selector, values)
            receipt = {**impact, **values}
            self._log(repo, scope, "author.setting_impact_" + action.lower(), key, request_hash, world, receipt)
            return receipt

    def _assign(self, repo, scope, change):
        grant = repo.one("grants", {"grant_id": _id(change["grant_id"]), "work_id": scope["work_id"]})
        require(grant and _licensed_assignee(grant, scope["branch_id"]), "VIEW_DENIED",
                "Choose an active editor or author agent for this branch")
        self.kernel.authorize(repo, Principal(grant["grant_id"], grant["principal_id"]),
                              scope["work_id"], "ARTIFACT_WRITE", scope["branch_id"])
        return {"status": "ASSIGNED", "assigned_grant_id": grant["grant_id"], "verification": None}
