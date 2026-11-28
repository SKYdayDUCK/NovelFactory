"""Track exact draft passages and the editorial impact of changed setting pins."""

from alembic import op

revision = "0033_setting_impact_review"
down_revision = "0032_archive_intake_fence"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE nf_library_setting_usages (
            usage_id uuid PRIMARY KEY,
            work_id uuid NOT NULL,
            branch_id uuid NOT NULL,
            setting_id uuid NOT NULL,
            setting_version_id uuid NOT NULL,
            scene_id uuid NOT NULL,
            evidence jsonb NOT NULL,
            CONSTRAINT fk_lib_setting_usage_branch FOREIGN KEY (work_id, branch_id)
                REFERENCES nf_branches (work_id, branch_id),
            CONSTRAINT fk_lib_setting_usage_version FOREIGN KEY (setting_id, setting_version_id)
                REFERENCES nf_library_setting_versions (setting_id, setting_version_id),
            CONSTRAINT uq_lib_setting_usage_scope UNIQUE (work_id, branch_id, usage_id)
        );
        CREATE INDEX ix_lib_setting_usages_lookup ON nf_library_setting_usages (setting_id, work_id, branch_id, usage_id);
        CREATE INDEX ix_lib_setting_usages_scene ON nf_library_setting_usages (work_id, branch_id, scene_id);

        CREATE TABLE nf_library_setting_impacts (
            impact_id uuid PRIMARY KEY,
            work_id uuid NOT NULL,
            branch_id uuid NOT NULL,
            usage_id uuid NOT NULL,
            setting_id uuid NOT NULL,
            from_version_id uuid NOT NULL,
            to_version_id uuid NOT NULL,
            status text NOT NULL,
            epoch integer NOT NULL,
            assigned_grant_id uuid,
            original jsonb NOT NULL,
            verification jsonb,
            CONSTRAINT fk_lib_setting_impact_usage FOREIGN KEY (work_id, branch_id, usage_id)
                REFERENCES nf_library_setting_usages (work_id, branch_id, usage_id),
            CONSTRAINT fk_lib_setting_impact_previous FOREIGN KEY (setting_id, from_version_id)
                REFERENCES nf_library_setting_versions (setting_id, setting_version_id),
            CONSTRAINT fk_lib_setting_impact_next FOREIGN KEY (setting_id, to_version_id)
                REFERENCES nf_library_setting_versions (setting_id, setting_version_id),
            CONSTRAINT fk_lib_setting_impact_assignee FOREIGN KEY (assigned_grant_id)
                REFERENCES nf_grants (grant_id),
            CONSTRAINT ck_lib_setting_impact_status CHECK (status IN ('PENDING','ASSIGNED','RECHECKED','CLOSED','SUPERSEDED')),
            CONSTRAINT ck_lib_setting_impact_epoch CHECK (epoch > 0)
        );
        CREATE INDEX ix_lib_setting_impacts_lookup ON nf_library_setting_impacts (setting_id, work_id, branch_id, impact_id);
    """)


def downgrade():
    op.execute("""
        LOCK TABLE nf_library_setting_impacts, nf_library_setting_usages IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM nf_library_setting_usages) THEN
                RAISE EXCEPTION 'Preserve setting usage and review records before rollback';
            END IF;
        END $$;
        DROP TABLE nf_library_setting_impacts, nf_library_setting_usages;
    """)
