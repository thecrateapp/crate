from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import text

from crate.db.repositories.tasks_mutation_shared import (
    new_task_id,
    task_runtime_config,
    utc_now_iso,
)
from crate.db.repositories.task_control import (
    record_task_provenance,
    request_cancellation,
)
from crate.db.repositories.tasks_shared import _register_task_transition_signal
from crate.db.tx import optional_scope, register_after_commit


def create_task(
    task_type: str,
    params: dict | None = None,
    *,
    priority: int | None = None,
    pool: str | None = None,
    parent_task_id: str | None = None,
    dedup_key: str | None = None,
    dispatch: bool = True,
    session=None,
    origin="unknown",
    actor_user_id=None,
    agent_context=None,
    required_grants=None,
    retry_of=None,
    schedule_name=None,
    dispatch_task_fn: Callable[[str, str], None],
    dumps_fn: Callable[..., str],
    register_tasks_surface_signal_fn: Callable[[object], None],
) -> str:
    if priority is None or pool is None:
        default_priority, default_pool, max_duration, max_retries = task_runtime_config(
            task_type
        )
        priority = default_priority if priority is None else priority
        pool = default_pool if pool is None else pool
    else:
        _, _, max_duration, max_retries = task_runtime_config(task_type)

    task_id = new_task_id()
    now = utc_now_iso()

    with optional_scope(session) as s:
        register_tasks_surface_signal_fn(s)
        parent = None
        if parent_task_id:
            parent = (
                s.execute(
                    text("SELECT * FROM tasks WHERE id=:id FOR UPDATE"),
                    {"id": parent_task_id},
                )
                .mappings()
                .first()
            )
            if parent:
                origin = parent["origin"]
                actor_user_id = parent["actor_user_id"]
                agent_context = parent["origin_context"]
                required_grants = parent["required_grants"]
        s.execute(
            text(
                """
                INSERT INTO tasks (
                    id,
                    type,
                    status,
                    params_json,
                    priority,
                    pool,
                    parent_task_id,
                    dedup_key,
                    max_duration_sec,
                    max_retries,
                    created_at,
                    updated_at
                )
                VALUES (
                    :id,
                    :type,
                    'pending',
                    :params_json,
                    :priority,
                    :pool,
                    :parent_task_id,
                    NULLIF(:dedup_key, ''),
                    :max_duration,
                    :max_retries,
                    :created_at,
                    :updated_at
                )
                """
            ),
            {
                "id": task_id,
                "type": task_type,
                "params_json": dumps_fn(params or {}),
                "priority": priority,
                "pool": pool,
                "parent_task_id": parent_task_id,
                "dedup_key": (dedup_key or "").strip(),
                "max_duration": max_duration,
                "max_retries": max_retries,
                "created_at": now,
                "updated_at": now,
            },
        )
        _register_task_transition_signal(
            s,
            {
                "id": task_id,
                "type": task_type,
                "status": "pending",
                "pool": pool,
                "created_at": now,
                "updated_at": now,
            },
        )

        record_task_provenance(
            task_id,
            origin=origin,
            actor_user_id=actor_user_id,
            agent_context=agent_context,
            required_grants=required_grants,
            retry_of=retry_of,
            schedule_name=schedule_name,
            session=s,
        )
        if parent and (
            parent["cancellation_requested_at"] is not None
            or parent["status"] in {"completed", "failed", "cancelled", "completing"}
        ):
            request_cancellation(task_id, session=s)
            dispatch = False
        if dispatch:
            register_after_commit(s, lambda: dispatch_task_fn(task_type, task_id))

    return task_id


def _dedup_lock_key(task_type: str, dedup_identity: str) -> str:
    return f"{task_type}:{dedup_identity}"


def release_task_dedup_key(task_id: str, *, session=None) -> bool:
    """Stop an active task from suppressing new tasks with its dedup key.

    ``create_task_dedup`` skips a new task while one with the same key is
    pending or running. A handler that reads state which may change while it
    runs calls this before reading: the key is cleared under the advisory
    lock ``create_task_dedup`` holds until its caller commits, so writers
    that were deduplicated against this task have committed before it reads,
    and later writers enqueue a new task instead of being swallowed.
    """
    with optional_scope(session) as current:
        row = (
            current.execute(
                text("SELECT type, dedup_key FROM tasks WHERE id = :id"),
                {"id": task_id},
            )
            .mappings()
            .first()
        )
        if not row or not row["dedup_key"]:
            return False
        current.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:dedup_lock_key))"),
            {"dedup_lock_key": _dedup_lock_key(row["type"], row["dedup_key"])},
        )
        current.execute(
            text("UPDATE tasks SET dedup_key = NULL WHERE id = :id"),
            {"id": task_id},
        )
    return True


def create_task_dedup(
    task_type: str,
    params: dict | None = None,
    dedup_key: str = "",
    dispatch: bool = True,
    session=None,
    origin="unknown",
    actor_user_id=None,
    agent_context=None,
    required_grants=None,
    retry_of=None,
    schedule_name=None,
    *,
    priority: int | None = None,
    pool: str | None = None,
    max_retries: int | None = None,
    dispatch_task_fn: Callable[[str, str], None],
    dumps_fn: Callable[..., str],
    register_tasks_surface_signal_fn: Callable[[object], None],
) -> str | None:
    payload = params or {}
    params_json = dumps_fn(payload, sort_keys=True)
    explicit_dedup_key = dedup_key.strip()
    dedup_identity = explicit_dedup_key or params_json
    dedup_lock_key = _dedup_lock_key(task_type, dedup_identity)
    task_id = new_task_id()
    now = utc_now_iso()

    requested_priority = priority
    default_priority, default_pool, max_duration, default_max_retries = (
        task_runtime_config(task_type)
    )
    priority = default_priority if priority is None else priority
    pool = default_pool if pool is None else pool
    max_retries = default_max_retries if max_retries is None else max_retries

    with optional_scope(session) as current:
        register_tasks_surface_signal_fn(current)
        current.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:dedup_lock_key))"),
            {"dedup_lock_key": dedup_lock_key},
        )
        result = current.execute(
            text(
                """
                INSERT INTO tasks (
                    id,
                    type,
                    status,
                    dedup_key,
                    params_json,
                    priority,
                    pool,
                    max_duration_sec,
                    max_retries,
                    created_at,
                    updated_at
                )
                SELECT
                    :id,
                    :type,
                    'pending',
                    NULLIF(:dedup_key, ''),
                    CAST(:params_json AS jsonb),
                    :priority,
                    :pool,
                    :max_duration,
                    :max_retries,
                    :created_at,
                    :updated_at
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM tasks
                    WHERE type = :type
                      AND status IN ('pending', 'running', 'delegated', 'completing')
                      AND (
                          (:dedup_key <> '' AND dedup_key = :dedup_key)
                          OR (:dedup_key = '' AND params_json = CAST(:params_json AS jsonb))
                      )
                )
                """
            ),
            {
                "id": task_id,
                "type": task_type,
                "dedup_key": explicit_dedup_key,
                "params_json": params_json,
                "priority": priority,
                "pool": pool,
                "max_duration": max_duration,
                "max_retries": max_retries,
                "created_at": now,
                "updated_at": now,
            },
        )
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            if requested_priority is not None:
                current.execute(
                    text(
                        """
                        UPDATE tasks
                        SET priority = LEAST(priority, :priority), updated_at = :updated_at
                        WHERE type = :type
                          AND status = 'pending'
                          AND (
                              (:dedup_key <> '' AND dedup_key = :dedup_key)
                              OR (:dedup_key = '' AND params_json = CAST(:params_json AS jsonb))
                          )
                        """
                    ),
                    {
                        "type": task_type,
                        "dedup_key": explicit_dedup_key,
                        "params_json": params_json,
                        "priority": requested_priority,
                        "updated_at": now,
                    },
                )
            return None

        _register_task_transition_signal(
            current,
            {
                "id": task_id,
                "type": task_type,
                "status": "pending",
                "pool": pool,
                "created_at": now,
                "updated_at": now,
            },
        )
        record_task_provenance(
            task_id,
            origin=origin,
            actor_user_id=actor_user_id,
            agent_context=agent_context,
            required_grants=required_grants,
            retry_of=retry_of,
            schedule_name=schedule_name,
            session=current,
        )
        if dispatch:
            register_after_commit(current, lambda: dispatch_task_fn(task_type, task_id))

    return task_id


def find_active_task_by_type_params(
    task_type: str,
    params: dict | None = None,
    *,
    dedup_key: str = "",
    session=None,
    dumps_fn: Callable[..., str],
) -> str | None:
    payload = params or {}
    params_json = dumps_fn(payload, sort_keys=True)
    explicit_dedup_key = dedup_key.strip()
    with optional_scope(session) as current:
        row = (
            current.execute(
                text(
                    """
                SELECT id
                FROM tasks
                WHERE type = :type
                  AND status IN ('pending', 'running', 'delegated', 'completing')
                  AND (
                      (:dedup_key <> '' AND dedup_key = :dedup_key)
                      OR (:dedup_key = '' AND params_json = CAST(:params_json AS jsonb))
                  )
                ORDER BY created_at ASC
                LIMIT 1
                """
                ),
                {
                    "type": task_type,
                    "dedup_key": explicit_dedup_key,
                    "params_json": params_json,
                },
            )
            .mappings()
            .first()
        )
    return str(row["id"]) if row and row.get("id") else None


__all__ = [
    "create_task",
    "create_task_dedup",
    "find_active_task_by_type_params",
    "release_task_dedup_key",
]
