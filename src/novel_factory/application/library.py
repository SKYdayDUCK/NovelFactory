"""Cross-work library metadata with exact, branch-scoped world references."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from uuid import UUID

from novel_factory.domain.canonical import canonical_bytes, fingerprint, strict_json_loads
from novel_factory.domain.errors import DomainError

from .authorization import Principal
from .author_branch_scenes import AuthorBranchScenes
from .author_branch_settings import AuthorBranchSettings
from .author_search import search_drafts
from .kernel import require, world_ref
from .library_settings import (
    allows_dossier,
    pin_setting,
    publish_setting,
    setting_scope,
    setting_version,
    source_material,
    visible_pins,
)
from .setting_impacts import SettingImpactDesk
from .world_drafts import WorldDraftService, allows_editorial_branch


@dataclass(frozen=True)
class LibraryWork:
    work_id: str
    branch_id: str
    principal: Principal


@dataclass(frozen=True)
class LibraryBinding:
    anchor_work_id: str
    anchor_branch_id: str
    works: tuple[LibraryWork, ...]
    readable_universes: tuple[str, ...] = ()
    writable: bool = False
    agent_label: str | None = None


def _unavailable(value):
    require(value, "VIEW_DENIED", "Library resource unavailable")


def _cursor_after(cursor, cut, epoch):
    if cursor is None:
        return None
    try:
        value = strict_json_loads(urlsafe_b64decode(cursor.encode("ascii")))
        rank, record_id = value["after"]
        if rank is not None and (type(rank) is not int or not 0 <= rank <= 2147483647):
            raise ValueError
        record_id = str(UUID(record_id))
        signature, expected_epoch = value["cut"], value["epoch"]
    except (KeyError, TypeError, ValueError, AttributeError):
        raise DomainError("INVALID_ARGUMENT", "Invalid library cursor") from None
    require(
        signature == cut and expected_epoch == epoch,
        "LIBRARY_VERSION_CONFLICT",
        "The library view changed; open its first page",
    )
    return rank, record_id


class LibraryService:
    def __init__(self, kernel, principal, binding):
        self.kernel, self.principal, self.binding = kernel, principal, binding
        self.scopes = {(item.work_id, item.branch_id): item.principal for item in binding.works}

    def authorize(self, repo):
        return WorldDraftService(
            self.kernel, self.principal, self.binding.anchor_work_id, self.binding.anchor_branch_id
        ).authorize(repo)

    def search(self, universe_id, keyword, after=None, limit=20, series_id=None):
        universe_id = str(UUID(universe_id))
        series_id = str(UUID(series_id)) if series_id is not None else None
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            self._universe(repo, universe_id)
            valid_scopes = [(row["work_id"], row["branch_id"]) for row in repo.library_grants(self.scopes)
                            if allows_editorial_branch(row, row["branch_id"])]
            members = repo.library_memberships(universe_id, valid_scopes, series_id=series_id, order="reading_order")
            scopes = list({(row["work_id"], row["branch_id"]) for row in members})
            return search_drafts(repo, scopes, keyword, limit, after)

    def search_read(self, universe_id, world_ref, revision_ref, scene_id=None):
        universe_id = str(UUID(universe_id))
        scope = (world_ref["work_id"], world_ref["branch_id"])
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            self._universe(repo, universe_id)
            desk, _, _ = self._desk(repo, *scope)
            _unavailable(repo.library_memberships(universe_id, [scope], order="reading_order", limit=1))
            reply = desk.read(revision_ref=revision_ref, scene_id=scene_id)
            _unavailable(reply["draft"] and reply["draft"]["world_ref"] == world_ref)
            return {"world_ref": world_ref, "revision_ref": revision_ref, "scene_id": scene_id,
                    "fields": reply["draft"]["fields"], "annotations": reply.get("annotations", [])}

    def branch_scene_compare(self, **selection):
        return AuthorBranchScenes(self).compare(**selection)

    def branch_scene_scopes(self, **selection):
        return AuthorBranchScenes(self).branches(**selection)

    def branch_scene_apply(self, **selection):
        return AuthorBranchScenes(self).apply(**selection)

    def branch_setting_preview(self, **selection):
        return AuthorBranchSettings(self).preview(**selection)

    def branch_setting_apply(self, **selection):
        return AuthorBranchSettings(self).apply(**selection)

    def _desk(self, repo, work_id, branch_id):
        principal = self.scopes.get((work_id, branch_id))
        _unavailable(principal is not None)
        desk = WorldDraftService(self.kernel.in_transaction(repo), principal, work_id, branch_id)
        try:
            grant = desk.authorize(repo)
        except DomainError as exc:
            if exc.code != "VIEW_DENIED":
                raise
            raise DomainError("VIEW_DENIED", "Library resource unavailable") from None
        branch = repo.one("branches", {"work_id": work_id, "branch_id": branch_id})
        _unavailable(branch and branch["kind"] != "SIMULATION")
        return desk, branch, grant

    def _universe(self, repo, universe_id, *, editing=False):
        row = repo.one(
            "library_universes", {"universe_id": universe_id}, lock="update" if editing else None
        )
        _unavailable(
            row
            and (
                row["owner_principal_id"] == self.principal.principal_id
                or (not editing and universe_id in self.binding.readable_universes)
            )
        )
        return row

    def list(
        self,
        *,
        universe_id=None,
        series_id=None,
        order_mode="story",
        category=None,
        cursor=None,
        page_size=50,
    ):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            universes = repo.many(
                "library_universes", {"owner_principal_id": self.principal.principal_id}
            )
            if self.binding.readable_universes:
                universes.extend(
                    repo.many("library_universes", {"universe_id": self.binding.readable_universes})
                )
            visible = {
                item["universe_id"]: {"universe_id": item["universe_id"], "title": item["title"]}
                for item in universes
            }
            result = {
                "universes": sorted(
                    visible.values(), key=lambda item: (item["title"], item["universe_id"])
                ),
                "can_create": self.binding.writable,
                "universe": None,
                "series": [],
                "eligible_works": [],
                "categories": [],
                "memberships": [],
                "next_cursor": None,
            }
            if universe_id is None:
                require(
                    series_id is None and cursor is None,
                    "INVALID_ARGUMENT",
                    "Select a universe first",
                )
                return result
            universe_id = str(UUID(universe_id))
            universe = self._universe(repo, universe_id)
            can_edit = (
                self.binding.writable
                and universe["owner_principal_id"] == self.principal.principal_id
            )
            result["universe"] = {
                **visible[universe_id],
                "epoch": universe["epoch"],
                "can_edit": can_edit,
            }
            series = repo.many(
                "library_series", {"universe_id": universe_id}, order=["title", "series_id"]
            )
            result["series"] = [
                {key: item[key] for key in ("series_id", "parent_series_id", "title")}
                for item in series
            ]
            if series_id is not None:
                series_id = str(UUID(series_id))
                _unavailable(any(item["series_id"] == series_id for item in series))
            active = {}
            for row in repo.library_grants(self.scopes):
                work_id, branch_id = row["work_id"], row["branch_id"]
                if not allows_editorial_branch(row, branch_id):
                    continue
                active[work_id, branch_id] = row["epoch"]
                if can_edit:
                    ref = {
                        "work_id": work_id,
                        "branch_id": branch_id,
                        "world_revision_id": row["head_revision_id"],
                    }
                    result["eligible_works"].append({"title": row["name"], "world_ref": ref})
            category = category.strip() if category else None
            order = order_mode + "_order"
            cut = fingerprint(
                [
                    self.principal.grant_id,
                    universe_id,
                    series_id,
                    order,
                    category,
                    [
                        [*scope, self.scopes[scope].grant_id, epoch]
                        for scope, epoch in active.items()
                    ],
                ]
            )
            after = _cursor_after(cursor, cut, universe["epoch"])
            limit = int(page_size)
            rows = repo.library_memberships(
                universe_id,
                active,
                series_id=series_id,
                category=category,
                order=order,
                after=after,
                limit=limit + 1,
            )
            result["categories"] = repo.library_memberships(universe_id, active)
            for row in rows[:limit]:
                ref = world_ref(row)
                result["memberships"].append(
                    {
                        **{key: value for key, value in row.items() if key not in ref},
                        "world_ref": ref,
                    }
                )
            if len(rows) > limit:
                last = rows[limit - 1]
                state = {
                    "epoch": universe["epoch"],
                    "cut": cut,
                    "after": [last[order], last["membership_id"]],
                }
                result["next_cursor"] = urlsafe_b64encode(canonical_bytes(state)).decode("ascii")
            return result

    def _put_series(self, repo, universe_id, change):
        series_id = str(UUID(change["series_id"]))
        parent_id = str(UUID(change["parent_series_id"])) if change["parent_series_id"] else None
        existing = repo.one("library_series", {"series_id": series_id})
        _unavailable(existing is None or existing["universe_id"] == universe_id)
        parent = parent_id
        while parent:
            require(parent != series_id, "LIBRARY_SERIES_CYCLE", "A series cannot contain itself")
            row = repo.one("library_series", {"universe_id": universe_id, "series_id": parent})
            _unavailable(row)
            parent = row["parent_series_id"]
        values = {"title": change["title"].strip(), "parent_series_id": parent_id}
        if existing:
            repo.change("library_series", {"series_id": series_id}, values)
        else:
            _unavailable(
                repo.insert_library_record(
                    "library_series",
                    {
                        **values,
                        "series_id": series_id,
                        "universe_id": universe_id,
                    },
                )
            )

    def _membership(self, repo, membership_id, *, universe_id=None, editing=False):
        row = repo.one("library_memberships", {"membership_id": membership_id})
        if row is None and editing:
            return None
        _unavailable(row)
        series = repo.one("library_series", {"series_id": row["series_id"]})
        _unavailable(universe_id is None or series["universe_id"] == universe_id)
        if not editing:
            self._universe(repo, series["universe_id"])
        desk, _, _ = self._desk(repo, row["work_id"], row["branch_id"])
        return row, desk

    def _update_membership(self, repo, universe_id, change):
        member_id = str(UUID(change["membership_id"]))
        existing = self._membership(repo, member_id, universe_id=universe_id, editing=True)
        if change["kind"] == "remove_membership":
            _unavailable(existing)
            repo.remove_library_membership(member_id)
            return world_ref(existing[0])
        values = {
            key: value
            for key, value in change.items()
            if key not in {"kind", "membership_id", "world_ref"}
        }
        values["series_id"] = str(UUID(values["series_id"]))
        values["categories"] = list(dict.fromkeys(tag.strip() for tag in values["categories"]))
        _unavailable(
            repo.one(
                "library_series", {"universe_id": universe_id, "series_id": values["series_id"]}
            )
        )
        ref = {key: str(UUID(value)) for key, value in change["world_ref"].items()}
        self._desk(repo, ref["work_id"], ref["branch_id"])
        _unavailable(repo.library_world_exists(ref))
        if existing:
            repo.change("library_memberships", {"membership_id": member_id}, {**values, **ref})
        else:
            _unavailable(
                repo.insert_library_record(
                    "library_memberships", {"membership_id": member_id, **values, **ref}
                )
            )
        return ref

    def update(self, *, universe_id, expected_epoch, idempotency_key, change):
        universe_id = str(UUID(universe_id))
        expected_epoch = int(expected_epoch)
        kind = change["kind"]
        receipt_id = "library:" + fingerprint(
            [self.principal.principal_id, universe_id, idempotency_key]
        )
        request_hash = fingerprint({"expected_epoch": expected_epoch, "change": change})
        with self.kernel.db.uow() as repo:
            self.authorize(repo)
            _unavailable(self.binding.writable)
            if kind == "create_universe" and expected_epoch == 0:
                created = repo.insert_library_record(
                    "library_universes",
                    {
                        "universe_id": universe_id,
                        "owner_principal_id": self.principal.principal_id,
                        "title": change["title"].strip(),
                        "epoch": 0,
                    },
                )
            else:
                created = False
            universe = self._universe(repo, universe_id, editing=True)
            previous = repo.one("outbox", {"dedupe_key": receipt_id})
            if previous:
                stored = previous["payload"]
                require(
                    stored["request_hash"] == request_hash,
                    "IDEMPOTENCY_CONFLICT",
                    "Library command key was already used for another edit",
                )
                refs = stored.get("scope_refs", [])
                if refs:
                    source = refs[0]
                    _, _, grant = self._desk(repo, source["work_id"], source["branch_id"])
                    _unavailable(allows_dossier(grant))
                if stored["kind"] == "pin_setting":
                    target = refs[1]
                    desk, _, _ = self._desk(repo, target["work_id"], target["branch_id"])
                    desk.authorize(repo, "ARTIFACT_WRITE")
                if ref := stored.get("member_world_ref"):
                    self._desk(repo, ref["work_id"], ref["branch_id"])
                return stored["receipt"]
            require(
                universe["epoch"] == expected_epoch and (created or kind != "create_universe"),
                "LIBRARY_VERSION_CONFLICT",
                "Another edit changed this universe",
            )
            receipt = {"universe_id": universe_id, "epoch": expected_epoch + 1}
            values = {"epoch": receipt["epoch"]}
            event = {
                "receipt": receipt,
                "request_hash": request_hash,
                "kind": kind,
                "principal_id": self.principal.principal_id,
                "change": change,
            }
            if kind == "rename_universe":
                values["title"] = change["title"].strip()
            elif kind == "put_series":
                self._put_series(repo, universe_id, change)
                event["series_id"] = str(UUID(change["series_id"]))
            elif kind in {"put_membership", "remove_membership"}:
                event["member_world_ref"] = self._update_membership(repo, universe_id, change)
                event["membership_id"] = str(UUID(change["membership_id"]))
            elif kind in {"publish_setting", "pin_setting"}:
                operation = publish_setting if kind == "publish_setting" else pin_setting
                details, event["scope_refs"] = operation(self, repo, universe_id, change)
                receipt.update(details)
            repo.change("library_universes", {"universe_id": universe_id}, values)
            repo.outbox("library.changed", "universe", universe_id, event, receipt_id)
            return receipt

    def subjects(self, membership_id, search=""):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            row, desk = self._membership(repo, str(UUID(membership_id)))
            return desk.world_subjects(search=search, world_ref=world_ref(row))

    def query(self, membership_id, **request):
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            row, desk = self._membership(repo, str(UUID(membership_id)))
            return desk.world_query(world_ref=world_ref(row), **request)

    def settings(
        self, *, universe_id, setting_id=None, target_membership_id=None, page_size=50, cursor=None
    ):
        universe_id = str(UUID(universe_id))
        setting_id = str(UUID(setting_id)) if setting_id else None
        target_membership_id = str(UUID(target_membership_id)) if target_membership_id else None
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            universe = self._universe(repo, universe_id)
            scope = setting_scope(repo, self)
            target = (
                self._membership(repo, target_membership_id, universe_id=universe_id)[0]
                if target_membership_id
                else None
            )
            cut = fingerprint(
                [
                    self.principal.grant_id,
                    universe_id,
                    setting_id,
                    target_membership_id,
                    [[*item, self.scopes[item].grant_id, epoch] for item, epoch in scope.items()],
                ]
            )
            after = _cursor_after(cursor, cut, universe["epoch"])
            limit = int(page_size)
            require(
                after is None or after[0] is not None, "INVALID_ARGUMENT", "Invalid setting cursor"
            )
            rows = repo.library_setting_page(
                universe_id, scope, setting_id=setting_id, after=after, limit=limit + 1
            )
            page = rows[:limit]
            pins = (
                visible_pins(repo, {row["setting_id"] for row in page}, scope, target)
                if target
                else {}
            )
            output = []
            for row in page:
                ref = world_ref(row)
                entry = {
                    **{key: value for key, value in row.items() if key not in ref},
                    "source_world_ref": ref,
                    "pin": pins.get(row["setting_id"]),
                }
                output.append(entry)
            next_cursor = None
            if len(rows) > limit:
                last = page[-1]
                state = {
                    "epoch": universe["epoch"],
                    "cut": cut,
                    "after": [last["version_number"], last["setting_id"]],
                }
                next_cursor = urlsafe_b64encode(canonical_bytes(state)).decode("ascii")
            return {
                "universe_id": universe_id,
                "epoch": universe["epoch"],
                "settings": output,
                "next_cursor": next_cursor,
            }

    def setting_read(self, *, universe_id, setting_id, setting_version_id):
        universe_id, setting_id, setting_version_id = (
            str(UUID(value)) for value in (universe_id, setting_id, setting_version_id)
        )
        with self.kernel.db.uow(write=False, repeatable_read=True) as repo:
            self.authorize(repo)
            self._universe(repo, universe_id)
            entry, version = setting_version(repo, universe_id, setting_id, setting_version_id)
            ref = world_ref(version)
            _, _, grant = self._desk(repo, ref["work_id"], ref["branch_id"])
            content = source_material(self, repo, version, grant)
            return {
                **entry,
                **{key: value for key, value in version.items() if key not in ref},
                "source_world_ref": ref,
                "content": content,
            }

    def setting_impacts(self, **request):
        return SettingImpactDesk(self).read(**request)

    def setting_publications(self, **request):
        return SettingImpactDesk(self).publications(**request)

    def setting_usage_record(self, **request):
        return SettingImpactDesk(self).record(**request)

    def setting_impact_review(self, **request):
        return SettingImpactDesk(self).review(**request)
