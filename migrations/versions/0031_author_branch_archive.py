"""Persist reversible editorial branch archival."""

from alembic import op

revision = "0031_author_branch_archive"
down_revision = "0030_author_branch_baseline"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE nf_branches ADD COLUMN author_archived boolean NOT NULL DEFAULT false")


def downgrade():
    op.drop_column("nf_branches", "author_archived")
