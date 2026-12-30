from __future__ import annotations

from crate.db.repositories.tasks_creation import create_task as _create_task
from crate.db.repositories.tasks_creation import create_task_dedup as _create_task_dedup
from crate.db.repositories.tasks_creation import (
    find_active_task_by_type_params as _find_active_task_by_type_params,
)
from crate.db.repositories.tasks_creation import release_task_dedup_key
from crate.db.repositories.tasks_scan_results import (
    save_scan_result as _save_scan_result,
)
from crate.db.repositories.tasks_shared import (
    dispatch_task,
    dumps,
    register_tasks_surface_signal,
)
from crate.db.repositories.tasks_updates import (
    fail_or_retry_task as _fail_or_retry_task,
)
from crate.db.repositories.tasks_updates import heartbeat_task as _heartbeat_task
from crate.db.repositories.tasks_updates import (
    requeue_running_task as _requeue_running_task,
)
from crate.db.repositories.tasks_updates import start_task as _start_task
from crate.db.repositories.tasks_updates import update_task as _update_task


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
) -> str:
    return _create_task(
        task_type,
        params,
        priority=priority,
        pool=pool,
        parent_task_id=parent_task_id,
        dedup_key=dedup_key,
        dispatch=dispatch,
        session=session,
        origin=origin,
        actor_user_id=actor_user_id,
        agent_context=agent_context,
        required_grants=required_grants,
        retry_of=retry_of,
        schedule_name=schedule_name,
        dispatch_task_fn=dispatch_task,
        dumps_fn=dumps,
        register_tasks_surface_signal_fn=register_tasks_surface_signal,
    )


def create_task_dedup(
    task_type: str,
    params: dict | None = None,
    dedup_key: str = "",
    dispatch: bool = True,
    *,
    priority: int | None = None,
    pool: str | None = None,
    max_retries: int | None = None,
    session=None,
    origin="unknown",
    actor_user_id=None,
    agent_context=None,
    required_grants=None,
    retry_of=None,
    schedule_name=None,
) -> str | None:
    return _create_task_dedup(
        task_type,
        params,
        dedup_key,
        dispatch,
        session,
        priority=priority,
        pool=pool,
        max_retries=max_retries,
        origin=origin,
        actor_user_id=actor_user_id,
        agent_context=agent_context,
        required_grants=required_grants,
        retry_of=retry_of,
        schedule_name=schedule_name,
        dispatch_task_fn=dispatch_task,
        dumps_fn=dumps,
        register_tasks_surface_signal_fn=register_tasks_surface_signal,
    )


def find_active_task_by_type_params(
    task_type: str,
    params: dict | None = None,
    *,
    dedup_key: str = "",
    session=None,
) -> str | None:
    return _find_active_task_by_type_params(
        task_type, params, dedup_key=dedup_key, session=session, dumps_fn=dumps
    )


def update_task(
    task_id: str,
    *,
    status: str | None = None,
    progress: str | None = None,
    result: dict | None = None,
    error: str | None = None,
    session=None,
):
    _update_task(
        task_id,
        status=status,
        progress=progress,
        result=result,
        error=error,
        session=session,
        dumps_fn=dumps,
        register_tasks_surface_signal_fn=register_tasks_surface_signal,
    )


def start_task(
    task_id: str,
    *,
    worker_id: str | None = None,
    session=None,
    expected_policy_revision: int | None = None,
    expected_policy_hash: str | None = None,
) -> dict | None:
    return _start_task(
        task_id,
        worker_id=worker_id,
        session=session,
        expected_policy_revision=expected_policy_revision,
        expected_policy_hash=expected_policy_hash,
    )


def fail_or_retry_task(task_id: str, error: str, *, session=None) -> str:
    return _fail_or_retry_task(task_id, error, session=session)


def heartbeat_task(task_id: str, *, session=None):
    _heartbeat_task(task_id, session=session)


def requeue_running_task(task_id: str, *, progress: str, session=None) -> dict | None:
    return _requeue_running_task(task_id, progress=progress, session=session)


def save_scan_result(task_id: str, issues: list[dict], *, session=None):
    _save_scan_result(task_id, issues, session=session, dumps_fn=dumps)


__all__ = [
    "create_task",
    "create_task_dedup",
    "fail_or_retry_task",
    "find_active_task_by_type_params",
    "heartbeat_task",
    "release_task_dedup_key",
    "requeue_running_task",
    "save_scan_result",
    "start_task",
    "update_task",
]
