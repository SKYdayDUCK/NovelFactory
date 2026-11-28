"""Index branch history in the canonical outbox.

0023 -> 0024. The transactional build scans nf_outbox once and acquires a
SHARE lock for the build. Schedule a write maintenance window for large
installations. A failed transaction can be retried after rollback. Verify
ix_outbox_author_history in pg_indexes after upgrading. Downgrade drops the
derived index and retains the outbox and its existing event records.
"""
from alembic import op

revision = "0024_author_history_index"
down_revision = "0023_author_scene_drafts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE INDEX ix_outbox_author_history ON nf_outbox (
            (payload #>> '{world_ref,work_id}'),
            (payload #>> '{world_ref,branch_id}'),
            created_at DESC,
            outbox_id DESC
        ) WHERE payload ? 'world_ref'
    """)


def downgrade():
    op.execute("DROP INDEX ix_outbox_author_history")
