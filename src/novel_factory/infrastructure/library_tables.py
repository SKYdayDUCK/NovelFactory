"""Catalog metadata and immutable world references in the primary database."""
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID


def define_library_tables(metadata: MetaData) -> dict[str, Table]:
    uid = UUID(as_uuid=False)
    universes = Table(
        "nf_library_universes",
        metadata,
        Column("universe_id", uid, primary_key=True),
        Column("owner_principal_id", uid, nullable=False),
        Column("title", String(200), nullable=False),
        Column("epoch", BigInteger, nullable=False, server_default="0"),
        CheckConstraint("length(btrim(title)) > 0", name="ck_lib_universe_title"),
        CheckConstraint("epoch >= 0", name="ck_lib_universe_epoch"),
    )
    Index("ix_library_universes_owner", universes.c.owner_principal_id, universes.c.universe_id)

    series = Table(
        "nf_library_series",
        metadata,
        Column("series_id", uid, primary_key=True),
        Column("universe_id", uid, nullable=False),
        Column("parent_series_id", uid),
        Column("title", String(200), nullable=False),
        ForeignKeyConstraint(
            ["universe_id"], ["nf_library_universes.universe_id"], name="fk_lib_series_universe"
        ),
        UniqueConstraint("universe_id", "series_id", name="uq_lib_series_universe_id"),
        ForeignKeyConstraint(
            ["universe_id", "parent_series_id"],
            ["nf_library_series.universe_id", "nf_library_series.series_id"],
            name="fk_lib_series_parent",
        ),
        CheckConstraint("series_id <> parent_series_id", name="ck_lib_series_parent_distinct"),
        CheckConstraint("length(btrim(title)) > 0", name="ck_lib_series_title"),
    )
    Index("ix_library_series_parent", series.c.universe_id, series.c.parent_series_id, series.c.series_id)

    memberships = Table(
        "nf_library_memberships",
        metadata,
        Column("membership_id", uid, primary_key=True),
        Column("series_id", uid, nullable=False),
        Column("work_id", uid, nullable=False),
        Column("branch_id", uid, nullable=False),
        Column("world_revision_id", uid, nullable=False),
        Column("canon_role", String(32), nullable=False),
        Column("story_order", Integer),
        Column("publication_order", Integer),
        Column("reading_order", Integer),
        Column("categories", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
        ForeignKeyConstraint(
            ["series_id"], ["nf_library_series.series_id"], name="fk_lib_membership_series"
        ),
        ForeignKeyConstraint(
            ["work_id", "branch_id"],
            ["nf_branches.work_id", "nf_branches.branch_id"],
            name="fk_lib_membership_branch",
        ),
        ForeignKeyConstraint(
            ["work_id", "branch_id", "world_revision_id"],
            ["nf_revisions.work_id", "nf_revisions.branch_id", "nf_revisions.world_revision_id"],
            name="fk_lib_membership_revision",
        ),
        CheckConstraint("length(btrim(canon_role)) > 0", name="ck_lib_membership_role"),
        CheckConstraint("jsonb_typeof(categories) = 'array'", name="ck_lib_membership_categories"),
    )
    Index("ix_library_memberships_scope", memberships.c.work_id, memberships.c.branch_id)
    for order in ("story_order", "publication_order", "reading_order"):
        Index(
            f"ix_library_memberships_{order}",
            memberships.c.series_id,
            memberships.c[order],
            memberships.c.membership_id,
        )

    settings = Table(
        "nf_library_settings",
        metadata,
        Column("setting_id", uid, primary_key=True),
        Column("universe_id", uid, nullable=False),
        Column("title", Text, nullable=False),
        Column("category", Text, nullable=False),
        ForeignKeyConstraint(
            ["universe_id"], ["nf_library_universes.universe_id"], name="fk_lib_setting_universe"
        ),
        CheckConstraint("length(btrim(title)) > 0", name="ck_lib_setting_title"),
        CheckConstraint("length(btrim(category)) > 0", name="ck_lib_setting_category"),
    )
    Index("ix_library_settings_universe", settings.c.universe_id, settings.c.setting_id)

    setting_versions = Table(
        "nf_library_setting_versions",
        metadata,
        Column("setting_version_id", uid, primary_key=True),
        Column("setting_id", uid, nullable=False),
        Column("version_number", Integer, nullable=False),
        Column("work_id", uid, nullable=False),
        Column("branch_id", uid, nullable=False),
        Column("world_revision_id", uid, nullable=False),
        Column("dossier_ref", JSONB, nullable=False),
        Column("review_ref", JSONB, nullable=False),
        Column("section", Text, nullable=False),
        ForeignKeyConstraint(
            ["setting_id"], ["nf_library_settings.setting_id"], name="fk_lib_setting_version_entry"
        ),
        ForeignKeyConstraint(
            ["work_id", "branch_id", "world_revision_id"],
            ["nf_revisions.work_id", "nf_revisions.branch_id", "nf_revisions.world_revision_id"],
            name="fk_lib_setting_version_revision",
        ),
        UniqueConstraint("setting_id", "setting_version_id", name="uq_lib_setting_version_id"),
        UniqueConstraint("setting_id", "version_number", name="uq_lib_setting_version_number"),
        CheckConstraint("version_number > 0", name="ck_lib_setting_version_number"),
        CheckConstraint("length(btrim(section)) > 0", name="ck_lib_setting_version_section"),
        CheckConstraint("jsonb_typeof(dossier_ref) = 'object'", name="ck_lib_setting_dossier_ref"),
        CheckConstraint("jsonb_typeof(review_ref) = 'object'", name="ck_lib_setting_review_ref"),
    )
    Index(
        "ix_library_setting_versions_source",
        setting_versions.c.work_id,
        setting_versions.c.branch_id,
        setting_versions.c.world_revision_id,
    )

    setting_pins = Table(
        "nf_library_setting_pins",
        metadata,
        Column("setting_id", uid, primary_key=True),
        Column("work_id", uid, primary_key=True),
        Column("branch_id", uid, primary_key=True),
        Column("setting_version_id", uid, nullable=False),
        Column("target_world_revision_id", uid, nullable=False),
        ForeignKeyConstraint(
            ["setting_id", "setting_version_id"],
            ["nf_library_setting_versions.setting_id", "nf_library_setting_versions.setting_version_id"],
            name="fk_lib_setting_pin_version",
        ),
        ForeignKeyConstraint(
            ["work_id", "branch_id"],
            ["nf_branches.work_id", "nf_branches.branch_id"],
            name="fk_lib_setting_pin_branch",
        ),
        ForeignKeyConstraint(
            ["work_id", "branch_id", "target_world_revision_id"],
            ["nf_revisions.work_id", "nf_revisions.branch_id", "nf_revisions.world_revision_id"],
            name="fk_lib_setting_pin_revision",
        ),
    )
    Index(
        "ix_library_setting_pins_target",
        setting_pins.c.work_id,
        setting_pins.c.branch_id,
        setting_pins.c.target_world_revision_id,
    )

    usages = Table(
        "nf_library_setting_usages", metadata,
        Column("usage_id", uid, primary_key=True),
        Column("work_id", uid, nullable=False),
        Column("branch_id", uid, nullable=False),
        Column("setting_id", uid, nullable=False),
        Column("setting_version_id", uid, nullable=False),
        Column("scene_id", uid, nullable=False),
        Column("evidence", JSONB, nullable=False),
        ForeignKeyConstraint(["work_id", "branch_id"], ["nf_branches.work_id", "nf_branches.branch_id"],
                             name="fk_lib_setting_usage_branch"),
        ForeignKeyConstraint(["setting_id", "setting_version_id"],
                             ["nf_library_setting_versions.setting_id", "nf_library_setting_versions.setting_version_id"],
                             name="fk_lib_setting_usage_version"),
        UniqueConstraint("work_id", "branch_id", "usage_id", name="uq_lib_setting_usage_scope"),
    )
    Index("ix_lib_setting_usages_lookup", usages.c.setting_id, usages.c.work_id, usages.c.branch_id, usages.c.usage_id)
    Index("ix_lib_setting_usages_scene", usages.c.work_id, usages.c.branch_id, usages.c.scene_id)
    impacts = Table(
        "nf_library_setting_impacts", metadata,
        Column("impact_id", uid, primary_key=True),
        Column("work_id", uid, nullable=False),
        Column("branch_id", uid, nullable=False),
        Column("usage_id", uid, nullable=False),
        Column("setting_id", uid, nullable=False),
        Column("from_version_id", uid, nullable=False),
        Column("to_version_id", uid, nullable=False),
        Column("status", Text, nullable=False),
        Column("epoch", Integer, nullable=False),
        Column("assigned_grant_id", uid),
        Column("original", JSONB, nullable=False),
        Column("verification", JSONB),
        ForeignKeyConstraint(["work_id", "branch_id", "usage_id"],
                             ["nf_library_setting_usages.work_id", "nf_library_setting_usages.branch_id",
                              "nf_library_setting_usages.usage_id"], name="fk_lib_setting_impact_usage"),
        ForeignKeyConstraint(["setting_id", "from_version_id"],
                             ["nf_library_setting_versions.setting_id", "nf_library_setting_versions.setting_version_id"],
                             name="fk_lib_setting_impact_previous"),
        ForeignKeyConstraint(["setting_id", "to_version_id"],
                             ["nf_library_setting_versions.setting_id", "nf_library_setting_versions.setting_version_id"],
                             name="fk_lib_setting_impact_next"),
        ForeignKeyConstraint(["assigned_grant_id"], ["nf_grants.grant_id"], name="fk_lib_setting_impact_assignee"),
        CheckConstraint("status IN ('PENDING','ASSIGNED','RECHECKED','CLOSED','SUPERSEDED')", name="ck_lib_setting_impact_status"),
        CheckConstraint("epoch > 0", name="ck_lib_setting_impact_epoch"),
    )
    Index("ix_lib_setting_impacts_lookup", impacts.c.setting_id, impacts.c.work_id, impacts.c.branch_id, impacts.c.impact_id)

    return {
        "library_universes": universes,
        "library_series": series,
        "library_memberships": memberships,
        "library_settings": settings,
        "library_setting_versions": setting_versions,
        "library_setting_pins": setting_pins,
        "library_setting_usages": usages,
        "library_setting_impacts": impacts,
    }
