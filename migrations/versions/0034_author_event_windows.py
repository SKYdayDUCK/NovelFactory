"""Index authorized timeline event windows before joining a selected revision."""

from alembic import op

revision = "0034_author_event_windows"
down_revision = "0033_setting_impact_review"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE INDEX nf_event_work_exact_time ON nf_events (
            work_id,
            ((payload #>> '{occurrence_time,at,tick}')::bigint),
            ((payload #>> '{occurrence_time,at,phase}')::integer)
        ) WHERE payload #>> '{occurrence_time,kind}' = 'EXACT'
    """)
    op.execute("""
        CREATE INDEX nf_event_work_flexible_time ON nf_events (work_id)
        WHERE coalesce(payload #>> '{occurrence_time,kind}', 'UNSPECIFIED') <> 'EXACT'
    """)


def downgrade():
    op.execute("DROP INDEX nf_event_work_flexible_time")
    op.execute("DROP INDEX nf_event_work_exact_time")
