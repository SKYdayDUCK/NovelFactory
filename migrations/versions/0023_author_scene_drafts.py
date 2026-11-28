"""Add the branch-scoped scene draft index.

The upgrade creates an empty table and index in one transaction. The foreign
key takes a lock on nf_branches while the constraint is installed. There is
no backfill. Older code can run with the table retained. Downgrade requires
an empty table; preserve the database and referenced objects if drafts exist.
"""
from alembic import op

revision = "0023_author_scene_drafts"
down_revision = "0022_quota_retry"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE nf_author_scene_drafts (
            work_id uuid NOT NULL,
            branch_id uuid NOT NULL,
            scene_id uuid NOT NULL,
            volume integer NOT NULL,
            chapter integer NOT NULL,
            position integer NOT NULL,
            title text NOT NULL,
            artifact_ref jsonb NOT NULL,
            epoch bigint NOT NULL,
            CONSTRAINT pk_nf_author_scene_drafts PRIMARY KEY (work_id, branch_id, scene_id),
            CONSTRAINT fk_nf_author_scene_drafts_work_id_nf_branches
                FOREIGN KEY (work_id, branch_id) REFERENCES nf_branches (work_id, branch_id)
        );
        CREATE INDEX ix_author_scene_drafts_order
            ON nf_author_scene_drafts (work_id, branch_id, volume, chapter, position, scene_id);
    """)


def downgrade():
    op.execute("""
        LOCK TABLE nf_author_scene_drafts IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (SELECT FROM nf_author_scene_drafts) THEN
                RAISE EXCEPTION 'Preserve author scene drafts and retain the table before rollback';
            END IF;
        END $$;
        DROP TABLE nf_author_scene_drafts;
    """)
