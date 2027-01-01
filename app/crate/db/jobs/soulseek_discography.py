"""Worker-side writes for Soulseek discography batches."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult

from crate.db.repositories.soulseek_discography import (
    DOWNLOAD_ENDED_ERROR,
    DOWNLOAD_TASK_TYPE,
    ENDED_TASK_STATUSES,
    batch_task_dead_sql,
    item_download_alive_sql,
    release_frozen_batch_items,
)
from crate.db.repositories.tasks import (
    create_task_dedup,
    find_active_task_by_type_params,
)
from crate.db.tx import transaction_scope

ORPHAN_DOWNLOAD_GRACE_SECONDS = 300

_ITEM_FIELDS = frozenset(
    {
        "status",
        "edition_track_counts",
        "search_id",
        "search_started_at",
        "search_query_index",
        "candidates",
        "selected_candidate",
        "download_task_id",
        "result",
        "error",
    }
)
_ITEM_JSON_FIELDS = frozenset({"edition_track_counts", "candidates", "result"})
_ITEM_COLUMNS = """
    id, batch_id::text AS batch_id, position, release_group_mbid, title, primary_type,
    secondary_types, first_release_date, local_album_id, upgrade, status,
    edition_track_counts, search_id, search_started_at, search_query_index, candidates,
    selected_candidate, download_task_id, result, error, updated_at
"""


def get_next_search_item(batch_id: str) -> dict | None:
    with transaction_scope() as session:
        row = (
            session.execute(
                text(
                    f"""
                    SELECT {_ITEM_COLUMNS}
                    FROM soulseek_discography_items
                    WHERE batch_id = CAST(:batch_id AS uuid)
                      AND status IN ('searching', 'pending')
                    ORDER BY (status = 'searching') DESC, position
                    LIMIT 1
                    """
                ),
                {"batch_id": batch_id},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


_FROZEN_BATCH_STATUSES = ("cancelled", "interrupted")


def update_discography_item(item_id: int, **fields) -> bool:
    """Update an item unless its batch was cancelled or interrupted.

    Returns ``False`` when nothing was written because the batch is frozen. The
    batch row is share-locked first so a concurrent cancel is waited for and its
    committed status is seen.
    """
    unknown = set(fields) - _ITEM_FIELDS
    if unknown:
        raise ValueError(f"unknown discography item fields: {sorted(unknown)}")
    if not fields:
        return True
    assignments = []
    params: dict = {"item_id": item_id}
    for name, value in fields.items():
        if name in _ITEM_JSON_FIELDS:
            assignments.append(f"{name} = CAST(:{name} AS jsonb)")
            params[name] = None if value is None else json.dumps(value)
        else:
            assignments.append(f"{name} = :{name}")
            params[name] = value
    with transaction_scope() as session:
        batch_status = session.execute(
            text(
                "SELECT b.status FROM soulseek_discography_batches b "
                "JOIN soulseek_discography_items i ON i.batch_id = b.id "
                "WHERE i.id = :item_id FOR SHARE OF b"
            ),
            {"item_id": item_id},
        ).scalar_one_or_none()
        if batch_status is None or batch_status in _FROZEN_BATCH_STATUSES:
            return False
        session.execute(
            text(
                "UPDATE soulseek_discography_items "
                f"SET {', '.join(assignments)}, updated_at = now() WHERE id = :item_id"
            ),
            params,
        )
    return True


def set_discography_batch_state(
    batch_id: str,
    *,
    status: str | None = None,
    next_search_at: datetime | None | Literal["keep"] = "keep",
    error: str | None = None,
) -> bool:
    """Update a batch; ``status`` and ``error`` left as ``None`` keep their value.

    Never touches a ``cancelled`` or ``interrupted`` batch: returns ``False`` when
    nothing was written.
    """
    assignments = ["updated_at = now()"]
    params: dict = {"batch_id": batch_id}
    if status is not None:
        assignments.append("status = :status")
        params["status"] = status
    if next_search_at != "keep":
        assignments.append("next_search_at = :next_search_at")
        params["next_search_at"] = next_search_at
    if error is not None:
        assignments.append("error = :error")
        params["error"] = error
    with transaction_scope() as session:
        result = session.execute(
            text(
                f"UPDATE soulseek_discography_batches SET {', '.join(assignments)} "
                "WHERE id = CAST(:batch_id AS uuid) "
                "AND status NOT IN ('cancelled', 'interrupted')"
            ),
            params,
        )
    return bool(cast(CursorResult[Any], result).rowcount)


def cancel_discography_batch_by_driver(batch_id: str, task_id: str) -> bool:
    """Cancel a batch whose driver task was cancelled, as the cancel endpoint does.

    Locks the batch row first (the order of ``cancel_discography_batch``), then
    marks it ``cancelled`` and releases its items with
    ``release_frozen_batch_items``. Returns ``False`` without writing when the
    batch is missing, done, already cancelled or interrupted (whoever froze
    it released its items), or no longer owned by ``task_id`` (another driver
    was attached after the caller read the batch).
    """
    with transaction_scope() as session:
        row = session.execute(
            text(
                "SELECT status, task_id FROM soulseek_discography_batches "
                "WHERE id = CAST(:batch_id AS uuid) FOR UPDATE"
            ),
            {"batch_id": batch_id},
        ).one_or_none()
        if row is None:
            return False
        status, owner = row
        if status == "done" or status in _FROZEN_BATCH_STATUSES:
            return False
        if owner is not None and str(owner) != str(task_id):
            return False
        session.execute(
            text(
                "UPDATE soulseek_discography_batches "
                "SET status = 'cancelled', updated_at = now() "
                "WHERE id = CAST(:batch_id AS uuid)"
            ),
            {"batch_id": batch_id},
        )
        release_frozen_batch_items(session, batch_id, actor_user_id=None)
    return True


def reconcile_discography_downloads(batch_id: str) -> int:
    with transaction_scope() as session:
        failed = cast(
            CursorResult[Any],
            session.execute(
                text(
                    """
                UPDATE soulseek_discography_items i
                SET status = 'failed', error = :error, updated_at = now()
                WHERE i.batch_id = CAST(:batch_id AS uuid)
                  AND i.status = 'downloading'
                  AND i.download_task_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM tasks t
                      WHERE t.id = i.download_task_id
                        AND t.status NOT IN ('completed', 'failed', 'cancelled')
                  )
                """
                ),
                {"batch_id": batch_id, "error": DOWNLOAD_ENDED_ERROR},
            ),
        ).rowcount
        requeued = cast(
            CursorResult[Any],
            session.execute(
                text(
                    """
                UPDATE soulseek_discography_items
                SET status = 'queued', updated_at = now()
                WHERE batch_id = CAST(:batch_id AS uuid)
                  AND status = 'downloading'
                  AND download_task_id IS NULL
                  AND updated_at < now() - make_interval(secs => :grace)
                """
                ),
                {"batch_id": batch_id, "grace": ORPHAN_DOWNLOAD_GRACE_SECONDS},
            ),
        ).rowcount
    return int(failed or 0) + int(requeued or 0)


def claim_and_enqueue_discography_download(
    batch_id: str,
    *,
    quota: int,
    build_task_params: Callable[[dict, dict], tuple[dict, str]],
) -> dict | None:
    """Start the next queued item of a batch, honouring quota and batch turns.

    Returns the claimed item, or ``None`` when the quota is full, another batch
    is due first, or nothing is queued.

    Locks the batch row before any item, the same order as
    ``cancel_discography_batch``, so a claim and a cancel never deadlock and a
    claim never dispatches from a batch cancelled meanwhile.
    """
    with transaction_scope() as session:
        session.execute(
            text(
                "SELECT pg_advisory_xact_lock(hashtext('soulseek_discography_dispatch'))"
            )
        )
        batch = (
            session.execute(
                text(
                    """
                    SELECT id::text AS id, artist_name, artist_mbid, library_artist_id,
                           status, created_by, last_dispatched_at
                    FROM soulseek_discography_batches
                    WHERE id = CAST(:batch_id AS uuid)
                    FOR UPDATE
                    """
                ),
                {"batch_id": batch_id},
            )
            .mappings()
            .first()
        )
        if batch is None or batch["status"] != "downloading":
            return None

        # Count live downloads whatever their batch's status: a cancelled batch's
        # running downloads still hold semaphore slots, and an item whose task
        # ended or is missing holds none.
        in_flight = session.execute(
            text(
                f"""
                SELECT count(*)
                FROM soulseek_discography_items i
                WHERE i.status = 'downloading' AND {item_download_alive_sql("i")}
                """
            ),
            {"ended": list(ENDED_TASK_STATUSES)},
        ).scalar_one()
        if int(in_flight) >= quota:
            return None

        other_is_due = session.execute(
            text(
                f"""
                SELECT EXISTS (
                    SELECT 1 FROM soulseek_discography_batches o
                    JOIN soulseek_discography_batches me ON me.id = CAST(:batch_id AS uuid)
                    WHERE o.id <> me.id
                      AND o.status = 'downloading'
                      AND NOT {batch_task_dead_sql("o")}
                      AND EXISTS (
                          SELECT 1 FROM soulseek_discography_items i
                          WHERE i.batch_id = o.id AND i.status = 'queued'
                      )
                      AND (COALESCE(o.last_dispatched_at, '-infinity'::timestamptz), o.created_at, o.id)
                        < (COALESCE(me.last_dispatched_at, '-infinity'::timestamptz), me.created_at, me.id)
                )
                """
            ),
            {"batch_id": batch_id, "ended": list(ENDED_TASK_STATUSES)},
        ).scalar_one()
        if other_is_due:
            return None

        item = (
            session.execute(
                text(
                    f"""
                    SELECT {_ITEM_COLUMNS}
                    FROM soulseek_discography_items
                    WHERE batch_id = CAST(:batch_id AS uuid) AND status = 'queued'
                    ORDER BY position
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                    """
                ),
                {"batch_id": batch_id},
            )
            .mappings()
            .first()
        )
        if item is None:
            return None
        item = dict(item)

        params, dedup_key = build_task_params(dict(batch), item)
        # The batch is the retry mechanism: a failed child is never retried.
        task_id = create_task_dedup(
            DOWNLOAD_TASK_TYPE, params, dedup_key, session=session, max_retries=0
        )
        if task_id is None:
            task_id = find_active_task_by_type_params(
                DOWNLOAD_TASK_TYPE, params, dedup_key=dedup_key, session=session
            )
        if task_id is None:
            return None

        session.execute(
            text(
                """
                UPDATE soulseek_discography_items
                SET status = 'downloading', download_task_id = :task_id, updated_at = now()
                WHERE id = :item_id
                """
            ),
            {"item_id": item["id"], "task_id": task_id},
        )
        session.execute(
            text(
                "UPDATE soulseek_discography_batches "
                "SET last_dispatched_at = now(), updated_at = now() "
                "WHERE id = CAST(:batch_id AS uuid)"
            ),
            {"batch_id": batch_id},
        )
        item.update(status="downloading", download_task_id=task_id)
        return item


def finish_discography_item(
    item_id: int,
    *,
    status: Literal["completed", "failed"],
    result: dict | None = None,
    error: str | None = None,
) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                """
                UPDATE soulseek_discography_items
                SET status = :status, result = CAST(:result AS jsonb), error = :error,
                    updated_at = now()
                WHERE id = :item_id
                """
            ),
            {
                "item_id": item_id,
                "status": status,
                "result": None if result is None else json.dumps(result),
                "error": error,
            },
        )


__all__ = [
    "cancel_discography_batch_by_driver",
    "claim_and_enqueue_discography_download",
    "finish_discography_item",
    "get_next_search_item",
    "reconcile_discography_downloads",
    "set_discography_batch_state",
    "update_discography_item",
]
