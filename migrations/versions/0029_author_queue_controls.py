"""Persist versioned branch intake and task priority without rewriting task input."""

from alembic import op

revision = "0029_author_queue_controls"
down_revision = "0028_unicode_author_search"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE nf_branches
          ADD COLUMN queue_paused boolean NOT NULL DEFAULT false,
          ADD COLUMN queue_version bigint NOT NULL DEFAULT 0
    """)
    op.execute("""
        ALTER TABLE nf_tasks
          ADD COLUMN priority integer NOT NULL DEFAULT 0,
          ADD COLUMN priority_version bigint NOT NULL DEFAULT 0,
          ADD CONSTRAINT ck_task_priority CHECK (priority BETWEEN -1 AND 1) NOT VALID
    """)
    op.execute("ALTER TABLE nf_tasks VALIDATE CONSTRAINT ck_task_priority")


def downgrade():
    op.drop_constraint("ck_task_priority", "nf_tasks", type_="check")
    for table, columns in (("nf_tasks", ("priority_version", "priority")),
                           ("nf_branches", ("queue_version", "queue_paused"))):
        for column in columns:
            op.drop_column(table, column)
