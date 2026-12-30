from __future__ import annotations

from collections.abc import Callable

import json

from sqlalchemy import text

from crate.db.repositories.tasks_shared import (
    _register_task_transition_signal,
    dispatch_task,
    log,
    register_tasks_surface_signal,
)
from crate.db.tx import optional_scope, transaction_scope


def _rowcount(result: object) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


def check_siblings_complete(parent_task_id: str) -> dict:
    with transaction_scope() as session:
        parent = (
            session.execute(
                text(
                    "SELECT status,cancellation_requested_at FROM tasks WHERE id=:id FOR UPDATE"
                ),
                {"id": parent_task_id},
            )
            .mappings()
            .first()
        )
        row = (
            session.execute(
                text(
                    """
                SELECT
                    COUNT(*)::int AS total,
                    COUNT(*) FILTER (WHERE status IN ('completed','failed','cancelled'))::int AS done,
                    COUNT(*) FILTER (WHERE status = 'completed')::int AS completed,
                    COUNT(*) FILTER (WHERE status IN ('failed','cancelled'))::int AS failed
                FROM tasks
                WHERE parent_task_id = :pid
                """
                ),
                {"pid": parent_task_id},
            )
            .mappings()
            .first()
        )
        total = row["total"] if row else 0
        done = row["done"] if row else 0
        all_done = (
            total > 0
            and done == total
            and parent is not None
            and parent["status"] == "delegated"
        )

        if (
            all_done
            and parent is not None
            and parent["cancellation_requested_at"] is not None
        ):
            from crate.db.repositories.task_control import acknowledge_cancellation

            acknowledge_cancellation(parent_task_id, session=session)
            all_done = False
        if all_done:
            claimed = (
                session.execute(
                    text(
                        """
                    UPDATE tasks
                    SET status = 'completing',
                        updated_at = NOW()
                    WHERE id = :pid AND status IN ('running', 'delegated')
                    RETURNING *
                    """
                    ),
                    {"pid": parent_task_id},
                )
                .mappings()
                .first()
            )
            if claimed is None:
                all_done = False
            else:
                _register_task_transition_signal(session, dict(claimed))

    return {
        "all_done": all_done,
        "total": total,
        "completed": row["completed"] if row else 0,
        "failed": row["failed"] if row else 0,
    }


def get_child_task_results(parent_task_id: str) -> list[dict]:
    """Return terminal child statuses and decoded results for a fan-out parent."""
    with transaction_scope() as session:
        rows = (
            session.execute(
                text(
                    """
                    SELECT status, result_json
                    FROM tasks
                    WHERE parent_task_id = :parent_task_id
                    ORDER BY created_at, id
                    """
                ),
                {"parent_task_id": parent_task_id},
            )
            .mappings()
            .all()
        )

    children: list[dict] = []
    for row in rows:
        result = row.get("result_json")
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except json.JSONDecodeError:
                result = None
        children.append({"status": row.get("status"), "result": result})
    return children


def cleanup_zombie_tasks(
    heartbeat_timeout_min: int = 5, no_heartbeat_timeout_min: int = 2, *, session=None
) -> int:
    recovered: list[dict[str, str]] = []
    with optional_scope(session) as s:
        register_tasks_surface_signal(s)
        rows = (
            s.execute(
                text(
                    """
                WITH stale AS (
                    SELECT id, retry_count, max_retries, cancellation_requested_at
                    FROM tasks
                    WHERE status = 'running'
                      AND (
                          (heartbeat_at IS NOT NULL
                           AND heartbeat_at < (NOW() - make_interval(mins => :hb_timeout)))
                          OR
                          (heartbeat_at IS NULL
                           AND updated_at < (NOW() - make_interval(mins => :no_hb_timeout)))
                      )
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE tasks t
                SET status = CASE
                        WHEN stale.cancellation_requested_at IS NULL AND stale.retry_count < stale.max_retries THEN 'pending'
                        ELSE 'failed'
                    END,
                    retry_count = CASE
                        WHEN stale.cancellation_requested_at IS NULL AND stale.retry_count < stale.max_retries THEN stale.retry_count + 1
                        ELSE stale.retry_count
                    END,
                    error = CASE
                        WHEN stale.cancellation_requested_at IS NULL AND stale.retry_count < stale.max_retries
                        THEN 'Worker died (no heartbeat); requeued'
                        ELSE 'Worker died (no heartbeat)'
                    END,
                    progress = CASE
                        WHEN stale.cancellation_requested_at IS NULL AND stale.retry_count < stale.max_retries
                        THEN 'Retrying after lost worker heartbeat'
                        ELSE t.progress
                    END,
                    result_json = CASE WHEN stale.cancellation_requested_at IS NOT NULL
                        THEN COALESCE(t.result_json,'{}'::jsonb) || jsonb_build_object(
                            'execution',COALESCE(t.result_json->'execution','{}'::jsonb)||'{"status": "partial"}'::jsonb,
                            'verification',COALESCE(t.result_json->'verification','{}'::jsonb)||'{"status": "manual_reconciliation_required"}'::jsonb)
                        ELSE t.result_json END,
                    updated_at = NOW(),
                    heartbeat_at = NULL,
                    worker_id = NULL
                FROM stale
                WHERE t.id = stale.id
                RETURNING t.*
                """
                ),
                {
                    "hb_timeout": heartbeat_timeout_min,
                    "no_hb_timeout": no_heartbeat_timeout_min,
                },
            )
            .mappings()
            .all()
        )
        for row in rows:
            _register_task_transition_signal(s, dict(row))
        recovered = [
            {
                "id": str(row["id"]),
                "type": str(row["type"]),
                "status": str(row["status"]),
            }
            for row in rows
        ]

    for task in recovered:
        if task["status"] == "pending":
            dispatch_task(task["type"], task["id"])

    count = len(recovered)
    if count > 0:
        log.warning("Cleaned %d zombie tasks", count)
    return count


def redispatch_stale_pending_tasks(
    age_seconds: int = 300,
    limit: int = 100,
    *,
    already_enqueued: Callable[[list[dict[str, str]]], set[str] | None] | None = None,
    session=None,
) -> int:
    """Re-send pending tasks whose Dramatiq message was lost.

    ``already_enqueued`` returns the ids of the given tasks that still have a
    message in the broker (queued, delayed or fetched but not acked). Those are
    only waiting behind a backlog; sending them again would add a duplicate on
    every pass and make the backlog grow. ``None`` means the broker could not
    be read, and every stale task is sent as before.
    """
    tasks: list[dict[str, str]] = []
    with optional_scope(session) as s:
        register_tasks_surface_signal(s)
        rows = (
            s.execute(
                text(
                    """
                WITH stale AS (
                    SELECT id, type
                    FROM tasks
                    WHERE status = 'pending'
                      AND updated_at < (NOW() - make_interval(secs => :age_seconds))
                    ORDER BY priority ASC, created_at ASC
                    LIMIT :limit
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE tasks t
                SET updated_at = NOW(),
                    progress = CASE
                        WHEN COALESCE(NULLIF(t.progress, ''), '') = ''
                        THEN 'Redispatched after stale pending queue'
                        ELSE t.progress
                    END
                FROM stale
                WHERE t.id = stale.id
                RETURNING t.id, t.type
                """
                ),
                {"age_seconds": max(1, int(age_seconds)), "limit": max(1, int(limit))},
            )
            .mappings()
            .all()
        )
        tasks = [{"id": str(row["id"]), "type": str(row["type"])} for row in rows]

    if tasks and already_enqueued is not None:
        enqueued = already_enqueued(tasks)
        if enqueued:
            tasks = [task for task in tasks if task["id"] not in enqueued]

    for task in tasks:
        dispatch_task(task["type"], task["id"])

    count = len(tasks)
    if count > 0:
        log.warning("Redispatched %d stale pending tasks", count)
    return count


def delete_tasks_by_status(status: str, *, session=None) -> int:
    with optional_scope(session) as s:
        register_tasks_surface_signal(s)
        s.execute(
            text(
                "DELETE FROM task_events WHERE task_id IN (SELECT id FROM tasks WHERE status = :status)"
            ),
            {"status": status},
        )
        s.execute(
            text(
                "DELETE FROM scan_results WHERE task_id IN (SELECT id FROM tasks WHERE status = :status)"
            ),
            {"status": status},
        )
        result = s.execute(
            text("DELETE FROM tasks WHERE status = :status"), {"status": status}
        )
        return _rowcount(result)


def delete_old_finished_tasks(cutoff_iso: str, *, session=None) -> int:
    with optional_scope(session) as s:
        register_tasks_surface_signal(s)
        result = s.execute(
            text(
                "DELETE FROM tasks WHERE status IN ('completed', 'failed', 'cancelled') AND created_at < :cutoff"
            ),
            {"cutoff": cutoff_iso},
        )
        return _rowcount(result)


def cleanup_orphaned_tasks(*, pools: list[str] | None = None, session=None) -> int:
    pool_filter = ""
    params: dict[str, object] = {}
    if pools:
        pool_filter = "AND COALESCE(pool, 'default') = ANY(:pools)"
        params["pools"] = pools
    with optional_scope(session) as s:
        register_tasks_surface_signal(s)
        rows = (
            s.execute(
                text(
                    f"""
                UPDATE tasks
                SET status = 'failed',
                    error = 'Orphaned: worker restarted',
                    updated_at = NOW(),
                    heartbeat_at = NULL,
                    worker_id = NULL
                WHERE status = 'running'
                  {pool_filter}
                RETURNING *
                """
                ),
                params,
            )
            .mappings()
            .all()
        )
        for row in rows:
            _register_task_transition_signal(s, dict(row))
    count = len(rows)
    if count > 0:
        log.warning("Marked %d orphaned tasks as failed", count)
    return count


__all__ = [
    "check_siblings_complete",
    "get_child_task_results",
    "cleanup_orphaned_tasks",
    "cleanup_zombie_tasks",
    "delete_old_finished_tasks",
    "delete_tasks_by_status",
    "redispatch_stale_pending_tasks",
]
