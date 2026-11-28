"""Author desk projection of the branch's durable task queue."""

from sqlalchemy import text

from novel_factory.orchestration.workflow import WorkflowService

RECENT_TASK_LIMIT = 50

_RECENT_TASKS = text("""
    WITH recent AS (
        SELECT task_id, role_id, task_kind, state, generation, updated_at, priority, priority_version
        FROM nf_tasks
        WHERE work_id = :work AND branch_id = :branch
        ORDER BY updated_at DESC, task_id DESC
        LIMIT :limit
    )
    SELECT t.task_id::text AS task_id, t.role_id, t.task_kind, t.state, t.generation, t.updated_at,
           t.priority, t.priority_version,
           CASE split_part(j.config->>'production_node', ':', 1)
               WHEN 'draft' THEN 'draft'
               WHEN 'knowledge' THEN 'epistemic'
               WHEN 'facts' THEN 'facts'
               WHEN 'review' THEN 'review'
               WHEN 'plan' THEN 'plan'
               WHEN 'reassessment' THEN 'reassessment'
               WHEN 'verification' THEN 'internal_verification'
               ELSE CASE
                   WHEN j.config ? 'book_review_packet' THEN 'book_review'
                   WHEN j.config ? 'frozen_editing' THEN 'frozen_editing'
                   WHEN j.config ? 'editorial' THEN 'editorial'
               END
           END AS stage,
           CASE
               WHEN d.task_id IS NOT NULL THEN 'RUNTIME_CAPACITY_LIMIT'
               WHEN t.state = 'BLOCKED' AND w.task_id IS NOT NULL THEN 'DEPENDENCY_WAIT'
               WHEN t.state = 'WAITING_REVIEW' THEN
                   CASE WHEN e.payload->>'reason' = 'AUTHOR_DECISION_REQUIRED'
                        THEN 'AUTHOR_DECISION_REQUIRED' ELSE 'REVIEW_REQUIRED' END
               WHEN t.state = 'PAUSED' AND EXISTS (
                   SELECT FROM nf_call_attempts c WHERE c.task_id = t.task_id
                       AND c.state IN ('PREPARED', 'SENT', 'UNKNOWN')
               ) THEN 'CALL_RECONCILIATION_REQUIRED'
               WHEN t.state = 'FAILED' AND closed.reason IN (
                   'WAIT_DEADLINE', 'PREREQUISITE_CLOSED', 'DEADLINE_EXCEEDED'
               ) THEN closed.reason
               WHEN t.state IN ('BLOCKED', 'PAUSED', 'FAILED', 'STALE') THEN 'UNSPECIFIED'
           END AS blocker_reason,
           CASE
               WHEN d.task_id IS NOT NULL THEN u.recorded_at
               WHEN t.state = 'BLOCKED' THEN coalesce(w.created_at, t.updated_at)
               WHEN t.state = 'WAITING_REVIEW' THEN coalesce(e.created_at, t.updated_at)
               WHEN t.state IN ('PAUSED', 'FAILED', 'STALE') THEN t.updated_at
           END AS blocked_since,
           d.retry_not_before
    FROM recent t
    LEFT JOIN nf_supervisor_jobs j USING (task_id)
    LEFT JOIN nf_workflow_waits w ON w.task_id = t.task_id AND w.generation = t.generation
        AND w.woken_at IS NULL
    LEFT JOIN nf_quota_retry_deadlines d ON d.task_id = t.task_id AND d.generation = t.generation
        AND t.state = 'READY' AND d.retry_not_before > statement_timestamp()
    LEFT JOIN nf_runtime_unsent u ON u.attempt_id = d.attempt_id
    LEFT JOIN nf_outbox e ON t.state = 'WAITING_REVIEW' AND e.aggregate_type = 'task'
        AND e.aggregate_id = t.task_id::text AND e.topic = 'supervisor.editorial.delivery'
        AND e.dedupe_key = concat_ws(':', 'editorial', t.task_id, t.generation)
        AND e.payload->>'status' = 'WAITING_REVIEW'
    LEFT JOIN LATERAL (
        SELECT o.payload->>'reason' AS reason
        FROM nf_outbox o
        WHERE t.state = 'FAILED' AND o.aggregate_type = 'task' AND o.aggregate_id = t.task_id::text
          AND ((o.topic = 'workflow.wait.closed'
                AND o.dedupe_key = concat_ws(':', 'workflow', t.task_id, t.generation, 'closed'))
            OR (o.topic = 'supervisor.task.expired'
                AND o.dedupe_key = concat_ws(':', 'supervisor', t.task_id, t.generation, 'expired')))
        ORDER BY o.created_at DESC, o.outbox_id DESC
        LIMIT 1
    ) closed ON true
    ORDER BY t.updated_at DESC, t.task_id DESC
""")


def author_workflow_status(desk):
    work, branch = desk.work_id, desk.branch_id
    with desk.kernel.db.uow(write=False, repeatable_read=True) as repo:
        desk.authorize(repo)
        # Use the scheduler's summary in the snapshot that supplies the task details.
        summary = WorkflowService(desk.kernel.tasks)._counts(repo.conn, work, branch)
        rows = repo.conn.execute(
            _RECENT_TASKS, {"work": work, "branch": branch, "limit": RECENT_TASK_LIMIT + 1},
        ).mappings().all()
    tasks = []
    for row in rows[:RECENT_TASK_LIMIT]:
        task = dict(row)
        for key in ("updated_at", "blocked_since", "retry_not_before"):
            if task[key] is not None:
                task[key] = task[key].isoformat()
        tasks.append(task)
    return {
        "work_id": work,
        "branch_id": branch,
        **summary,
        "recent_tasks": tasks,
        "recent_tasks_truncated": len(rows) > RECENT_TASK_LIMIT,
    }
