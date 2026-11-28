"""Record setting versions alongside the exact editorial fork baseline."""

from alembic import op

revision = "0035_branch_setting_baseline"
down_revision = "0034_author_event_windows"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE nf_author_branch_bases ADD COLUMN setting_versions jsonb")


def downgrade():
    op.drop_column("nf_author_branch_bases", "setting_versions")
