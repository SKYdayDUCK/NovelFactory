"""Add the local library catalog and fixed WorldRef constraints.

0024 -> 0025 creates three empty tables and their indexes in a transaction.
Foreign key installation briefly locks the referenced branch and revision
tables. There is no backfill. Code can roll back with the new tables retained.
Database downgrade only drops an empty catalog. Verify the three tables in
pg_tables and foreign keys in pg_constraint after upgrading.
"""
from alembic import op

revision = "0025_library_catalog"
down_revision = "0024_author_history_index"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE nf_library_universes (
            universe_id uuid NOT NULL,
            owner_principal_id uuid NOT NULL,
            title varchar(200) NOT NULL,
            epoch bigint NOT NULL DEFAULT 0,
            CONSTRAINT pk_nf_library_universes PRIMARY KEY (universe_id),
            CONSTRAINT ck_lib_universe_title CHECK (length(btrim(title)) > 0),
            CONSTRAINT ck_lib_universe_epoch CHECK (epoch >= 0)
        );
        CREATE INDEX ix_library_universes_owner
            ON nf_library_universes (owner_principal_id, universe_id);

        CREATE TABLE nf_library_series (
            series_id uuid NOT NULL,
            universe_id uuid NOT NULL,
            parent_series_id uuid,
            title varchar(200) NOT NULL,
            CONSTRAINT pk_nf_library_series PRIMARY KEY (series_id),
            CONSTRAINT fk_lib_series_universe FOREIGN KEY (universe_id)
                REFERENCES nf_library_universes (universe_id),
            CONSTRAINT uq_lib_series_universe_id UNIQUE (universe_id, series_id),
            CONSTRAINT fk_lib_series_parent FOREIGN KEY (universe_id, parent_series_id)
                REFERENCES nf_library_series (universe_id, series_id),
            CONSTRAINT ck_lib_series_parent_distinct CHECK (series_id <> parent_series_id),
            CONSTRAINT ck_lib_series_title CHECK (length(btrim(title)) > 0)
        );
        CREATE INDEX ix_library_series_parent
            ON nf_library_series (universe_id, parent_series_id, series_id);

        CREATE TABLE nf_library_memberships (
            membership_id uuid NOT NULL,
            series_id uuid NOT NULL,
            work_id uuid NOT NULL,
            branch_id uuid NOT NULL,
            world_revision_id uuid NOT NULL,
            canon_role varchar(32) NOT NULL,
            story_order integer,
            publication_order integer,
            reading_order integer,
            categories jsonb NOT NULL DEFAULT '[]'::jsonb,
            CONSTRAINT pk_nf_library_memberships PRIMARY KEY (membership_id),
            CONSTRAINT fk_lib_membership_series FOREIGN KEY (series_id)
                REFERENCES nf_library_series (series_id),
            CONSTRAINT fk_lib_membership_branch FOREIGN KEY (work_id, branch_id)
                REFERENCES nf_branches (work_id, branch_id),
            CONSTRAINT fk_lib_membership_revision FOREIGN KEY (work_id, branch_id, world_revision_id)
                REFERENCES nf_revisions (work_id, branch_id, world_revision_id),
            CONSTRAINT ck_lib_membership_role CHECK (length(btrim(canon_role)) > 0),
            CONSTRAINT ck_lib_membership_categories CHECK (jsonb_typeof(categories) = 'array')
        );
        CREATE INDEX ix_library_memberships_scope
            ON nf_library_memberships (work_id, branch_id);
        CREATE INDEX ix_library_memberships_story_order
            ON nf_library_memberships (series_id, story_order, membership_id);
        CREATE INDEX ix_library_memberships_publication_order
            ON nf_library_memberships (series_id, publication_order, membership_id);
        CREATE INDEX ix_library_memberships_reading_order
            ON nf_library_memberships (series_id, reading_order, membership_id);
    """)


def downgrade():
    op.execute("""
        LOCK TABLE nf_library_universes, nf_library_series, nf_library_memberships
            IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM nf_library_universes) THEN
                RAISE EXCEPTION 'Preserve the library catalog and retain its tables before rollback';
            END IF;
        END $$;
        DROP TABLE nf_library_memberships, nf_library_series, nf_library_universes;
    """)
