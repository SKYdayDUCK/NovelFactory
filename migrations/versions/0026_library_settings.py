"""Add universe settings, immutable versions, and branch pins.

0025 -> 0026 creates three empty tables and their indexes in one transaction.
Foreign key installation locks the referenced universes, branches and revisions
while the constraints are created. There is no backfill. Keep the tables for a
code rollback. Database downgrade only drops empty tables. Verify the foreign
keys in pg_constraint and the version trigger in pg_trigger after upgrading.
"""
from alembic import op

revision = "0026_library_settings"
down_revision = "0025_library_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE nf_library_settings (
            setting_id uuid NOT NULL,
            universe_id uuid NOT NULL,
            title text NOT NULL,
            category text NOT NULL,
            CONSTRAINT pk_nf_library_settings PRIMARY KEY (setting_id),
            CONSTRAINT fk_lib_setting_universe FOREIGN KEY (universe_id)
                REFERENCES nf_library_universes (universe_id),
            CONSTRAINT ck_lib_setting_title CHECK (length(btrim(title)) > 0),
            CONSTRAINT ck_lib_setting_category CHECK (length(btrim(category)) > 0)
        );
        CREATE INDEX ix_library_settings_universe ON nf_library_settings (universe_id, setting_id);

        CREATE TABLE nf_library_setting_versions (
            setting_version_id uuid NOT NULL,
            setting_id uuid NOT NULL,
            version_number integer NOT NULL,
            work_id uuid NOT NULL,
            branch_id uuid NOT NULL,
            world_revision_id uuid NOT NULL,
            dossier_ref jsonb NOT NULL,
            review_ref jsonb NOT NULL,
            section text NOT NULL,
            CONSTRAINT pk_nf_library_setting_versions PRIMARY KEY (setting_version_id),
            CONSTRAINT fk_lib_setting_version_entry FOREIGN KEY (setting_id)
                REFERENCES nf_library_settings (setting_id),
            CONSTRAINT fk_lib_setting_version_revision FOREIGN KEY (work_id, branch_id, world_revision_id)
                REFERENCES nf_revisions (work_id, branch_id, world_revision_id),
            CONSTRAINT uq_lib_setting_version_id UNIQUE (setting_id, setting_version_id),
            CONSTRAINT uq_lib_setting_version_number UNIQUE (setting_id, version_number),
            CONSTRAINT ck_lib_setting_version_number CHECK (version_number > 0),
            CONSTRAINT ck_lib_setting_version_section CHECK (length(btrim(section)) > 0),
            CONSTRAINT ck_lib_setting_dossier_ref CHECK (jsonb_typeof(dossier_ref) = 'object'),
            CONSTRAINT ck_lib_setting_review_ref CHECK (jsonb_typeof(review_ref) = 'object')
        );
        CREATE INDEX ix_library_setting_versions_source
            ON nf_library_setting_versions (work_id, branch_id, world_revision_id);
        CREATE TRIGGER nf_immutable BEFORE UPDATE OR DELETE ON nf_library_setting_versions
            FOR EACH ROW EXECUTE FUNCTION nf_reject_immutable_mutation();

        CREATE TABLE nf_library_setting_pins (
            setting_id uuid NOT NULL,
            work_id uuid NOT NULL,
            branch_id uuid NOT NULL,
            setting_version_id uuid NOT NULL,
            target_world_revision_id uuid NOT NULL,
            CONSTRAINT pk_nf_library_setting_pins PRIMARY KEY (setting_id, work_id, branch_id),
            CONSTRAINT fk_lib_setting_pin_version FOREIGN KEY (setting_id, setting_version_id)
                REFERENCES nf_library_setting_versions (setting_id, setting_version_id),
            CONSTRAINT fk_lib_setting_pin_branch FOREIGN KEY (work_id, branch_id)
                REFERENCES nf_branches (work_id, branch_id),
            CONSTRAINT fk_lib_setting_pin_revision FOREIGN KEY (work_id, branch_id, target_world_revision_id)
                REFERENCES nf_revisions (work_id, branch_id, world_revision_id)
        );
        CREATE INDEX ix_library_setting_pins_target
            ON nf_library_setting_pins (work_id, branch_id, target_world_revision_id);
    """)


def downgrade():
    op.execute("""
        LOCK TABLE nf_library_settings, nf_library_setting_versions, nf_library_setting_pins
            IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM nf_library_settings) THEN
                RAISE EXCEPTION 'Preserve the library settings and retain their tables before rollback';
            END IF;
        END $$;
        DROP TABLE nf_library_setting_pins, nf_library_setting_versions, nf_library_settings;
    """)
