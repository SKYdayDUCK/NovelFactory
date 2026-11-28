"""Versioned editorial setting selections backed by approved world dossiers."""

from uuid import UUID, uuid4

from sqlalchemy import text

from novel_factory.domain.canonical import fingerprint

from .kernel import require, world_ref
from .world_drafts import allows_editorial_branch


def allows_dossier(grant):
    return (
        "WORLD" in grant["planes"]
        and "PLAN_READ" in grant["capabilities"]
        and grant.get("actor_id") is None
    )


def source_material(service, repo, source, grant):
    require(allows_dossier(grant), "VIEW_DENIED", "Library resource unavailable")
    wr = world_ref(source)
    dossier_ref, review_ref = source["dossier_ref"], source["review_ref"]
    dossier = service.kernel.artifact(repo, dossier_ref, wr["work_id"], kind="WORLD_DOSSIER")
    review = service.kernel.artifact(repo, review_ref, wr["work_id"], kind="DOSSIER_REVIEW")
    report = review["payload"]
    require(
        dossier["payload"]["input_world_ref"] == report["input_world_ref"] == wr
        and fingerprint(dossier["payload"]) == dossier_ref["sha256"]
        and fingerprint(report) == review_ref["sha256"]
        and report["dossier_ref"] == dossier_ref
        and report["decision"] == "APPROVED"
        and report["reviewer_id"] == review["created_by"] != dossier["created_by"],
        "LIBRARY_SETTING_REVIEW_REQUIRED",
        "Setting source requires an independent approval of the exact dossier",
    )
    return dossier["payload"]["sections"][source["section"]]


def setting_version(repo, universe_id, setting_id, version_id):
    entry = repo.one("library_settings", {"universe_id": universe_id, "setting_id": setting_id})
    version = repo.one(
        "library_setting_versions", {"setting_id": setting_id, "setting_version_id": version_id}
    )
    require(entry and version, "VIEW_DENIED", "Library resource unavailable")
    return entry, version


def setting_scope(repo, service):
    return {
        (row["work_id"], row["branch_id"]): row["epoch"]
        for row in repo.library_grants(service.scopes)
        if allows_editorial_branch(row, row["branch_id"]) and allows_dossier(row)
    }


def publish_setting(service, repo, universe_id, change):
    setting_id = str(UUID(change["setting_id"]))
    setting_version_id = str(UUID(change["setting_version_id"]))
    origin, desk = service._membership(
        repo, str(UUID(change["source_membership_id"])), universe_id=universe_id
    )
    source = {
        **world_ref(origin),
        **{key: change[key] for key in ("dossier_ref", "review_ref", "section")},
    }
    source_material(service, repo, source, desk.authorize(repo))
    identity = {"setting_id": setting_id, "universe_id": universe_id}
    title, category = change["title"].strip(), change["category"].strip()
    current = repo.one("library_settings", {"setting_id": setting_id})
    if current:
        require(
            current["universe_id"] == universe_id, "VIEW_DENIED", "Library resource unavailable"
        )
        require(
            current["title"] == title and current["category"] == category,
            "LIBRARY_SETTING_IDENTITY_CONFLICT",
            "A new version keeps the setting title and category",
        )
    else:
        require(
            repo.insert_library_record(
                "library_settings", {**identity, "title": title, "category": category}
            ),
            "VIEW_DENIED",
            "Library resource unavailable",
        )
    number = repo.library_setting_next_version(setting_id)
    require(
        repo.insert_library_record(
            "library_setting_versions",
            {
                **source,
                "setting_id": setting_id,
                "setting_version_id": setting_version_id,
                "version_number": number,
            },
        ),
        "VIEW_DENIED",
        "Library resource unavailable",
    )
    return {"setting_version_id": setting_version_id, "version_number": number}, [world_ref(source)]


def pin_setting(service, repo, universe_id, change):
    setting_id = str(UUID(change["setting_id"]))
    version_id = str(UUID(change["setting_version_id"]))
    _, version = setting_version(repo, universe_id, setting_id, version_id)
    ref = world_ref(version)
    _, _, source_grant = service._desk(repo, ref["work_id"], ref["branch_id"])
    source_material(service, repo, version, source_grant)
    target, desk = service._membership(
        repo, str(UUID(change["target_membership_id"])), universe_id=universe_id
    )
    scope = {"work_id": target["work_id"], "branch_id": target["branch_id"]}
    branch = repo.one("branches", scope, lock="update")
    desk.authorize(repo, "ARTIFACT_WRITE")
    target_ref = {**scope, "world_revision_id": branch["head_revision_id"]}
    require(
        {key: str(UUID(value)) for key, value in change["target_world_ref"].items()} == target_ref,
        "HEAD_CONFLICT",
        "Review this setting against the new target world before adopting it",
    )
    selector = {**scope, "setting_id": setting_id}
    previous = repo.one("library_setting_pins", selector)
    pin = {
        "setting_version_id": version_id,
        "target_world_revision_id": target_ref["world_revision_id"],
    }
    if previous:
        repo.change("library_setting_pins", selector, pin)
    else:
        repo.add("library_setting_pins", {**selector, **pin})
    impact_count = 0
    if previous and previous["setting_version_id"] != version_id:
        impact_count = _open_setting_impacts(repo, selector, version_id, target_ref)
    return {
        "setting_version_id": version_id,
        "target_world_ref": target_ref,
        "impact_count": impact_count,
    }, [ref, target_ref]


def _open_setting_impacts(repo, scope, version_id, target_ref):
    params = {**scope, "next_version": version_id}
    repo.conn.execute(text("""
        UPDATE nf_library_setting_impacts SET status = 'SUPERSEDED', epoch = epoch + 1
        WHERE work_id = :work_id AND branch_id = :branch_id AND setting_id = :setting_id
          AND status IN ('PENDING', 'ASSIGNED', 'RECHECKED')
    """), params)
    count = repo.conn.execute(text("""
        INSERT INTO nf_library_setting_impacts
            (impact_id, work_id, branch_id, usage_id, setting_id, from_version_id, to_version_id, status, epoch, original)
        SELECT gen_random_uuid(), work_id, branch_id, usage_id, setting_id, setting_version_id, :next_version,
               'PENDING', 1, evidence
        FROM nf_library_setting_usages
        WHERE work_id = :work_id AND branch_id = :branch_id AND setting_id = :setting_id
          AND setting_version_id <> :next_version
    """), params).rowcount
    if count:
        repo.outbox("author.setting_impacts_opened", "branch", scope["branch_id"],
                    {"world_ref": target_ref, "setting_id": scope["setting_id"], "impact_count": count},
                    "setting-impacts:" + str(uuid4()))
    return count


def visible_pins(repo, setting_ids, scope, target):
    pins = repo.many(
        "library_setting_pins",
        {
            "setting_id": list(setting_ids),
            "work_id": target["work_id"],
            "branch_id": target["branch_id"],
        },
    )
    versions = repo.many(
        "library_setting_versions",
        {
            "setting_version_id": [pin["setting_version_id"] for pin in pins],
        },
    )
    visible = {
        row["setting_version_id"] for row in versions if (row["work_id"], row["branch_id"]) in scope
    }
    return {
        pin["setting_id"]: {
            "setting_version_id": pin["setting_version_id"],
            "target_world_ref": world_ref(
                {**target, "world_revision_id": pin["target_world_revision_id"]}
            ),
        }
        for pin in pins
        if pin["setting_version_id"] in visible
    }
