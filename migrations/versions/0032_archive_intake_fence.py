"""Prevent older queue writers from resuming archived trial branches."""

from alembic import op

revision = "0032_archive_intake_fence"
down_revision = "0031_author_branch_archive"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE nf_branches ADD CONSTRAINT ck_branch_archive_intake
        CHECK (NOT author_archived OR queue_paused)
    """)


def downgrade():
    op.drop_constraint("ck_branch_archive_intake", "nf_branches", type_="check")
