from __future__ import annotations

import logging

from crate.db.cache_settings import get_setting
from crate.db.repositories.user_erasure import (
    DEFAULT_RETENTION_DAYS,
    RETENTION_SETTING,
    erase_user,
    list_users_due_for_erasure,
)
from crate.worker_handlers import TaskHandler

log = logging.getLogger(__name__)

ERASE_DELETED_USERS_TASK_TYPE = "erase_deleted_users"
SWEEP_BATCH_SIZE = 50


def retention_days() -> int | None:
    """Days a deleted account is kept before erasure; None disables the sweep."""
    raw = get_setting(RETENTION_SETTING)
    if raw is None or str(raw).strip() == "":
        return DEFAULT_RETENTION_DAYS
    try:
        days = int(str(raw).strip())
    except ValueError:
        log.warning("Ignoring invalid %s=%r", RETENTION_SETTING, raw)
        return DEFAULT_RETENTION_DAYS
    return None if days < 0 else days


def _handle_erase_deleted_users(task_id: str, params: dict, config: dict) -> dict:
    raw_user_id = params.get("user_id")
    if raw_user_id is not None:
        # An admin asked for this account to be purged now.
        result = erase_user(int(raw_user_id))
        if result is None:
            return {"erased": 0, "skipped": "not_deleted"}
        return {"erased": 1, **result}

    days = retention_days()
    if days is None:
        return {"erased": 0, "skipped": "retention_disabled"}
    due = list_users_due_for_erasure(retention_days=days, limit=SWEEP_BATCH_SIZE)
    erased = 0
    failed: list[int] = []
    for user_id in due:
        try:
            if erase_user(user_id) is not None:
                erased += 1
        except Exception:
            log.exception("Could not erase deleted user %s", user_id)
            failed.append(user_id)
    result: dict = {"erased": erased, "due": len(due)}
    if failed:
        result["failed_user_ids"] = failed
    return result


USER_ERASURE_TASK_HANDLERS: dict[str, TaskHandler] = {
    ERASE_DELETED_USERS_TASK_TYPE: _handle_erase_deleted_users,
}
