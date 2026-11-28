"""Record manuscript heads when a candidate branches from an exact world head."""

from alembic import op

revision = "0030_author_branch_baseline"
down_revision = "0029_author_queue_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE nf_author_branch_bases (
            branch_id uuid PRIMARY KEY REFERENCES nf_branches(branch_id),
            scene_refs jsonb NOT NULL,
            title text
        )
    """)


def downgrade():
    op.drop_table("nf_author_branch_bases")
