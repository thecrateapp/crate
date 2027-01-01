"""Writes triggered by the API for Soulseek discography batches."""

from __future__ import annotations

import json
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from crate.acquisition_tasks import discography_batch_dedup_key
from crate.agent_diagnostics import DiagnosticError
from crate.db.repositories.task_control import request_cancellation
from crate.db.repositories.tasks import (
    create_task_dedup,
    find_active_task_by_type_params,
    release_task_dedup_key,
)
from crate.db.tx import optional_scope, transaction_scope

_LIVE_BATCH_STATUSES = ("searching", "review", "downloading")
ENDED_TASK_STATUSES = ("completed", "failed", "cancelled")


DOWNLOAD_ENDED_ERROR = "download task ended without a result"
DRIVER_TASK_TYPE = "soulseek_discography"
DOWNLOAD_TASK_TYPE = "soulseek_download"
# Items that never started downloading: cancelling a batch skips them.
CANCEL_SKIPPED_ITEM_STATUSES = (
    "pending",
    "searching",
    "found",
    "doubtful",
    "not_found",
    "queued",
)


class DiscographyBatchNotFound(Exception):
    """The batch does not exist."""


class DiscographyBatchConflict(Exception):
    """The batch is not in a state that allows the requested action."""


class BatchNotInReview(DiscographyBatchConflict, ValueError):
    """Downloads can only be queued from a batch in ``review``."""


class ActiveDiscographyBatchExists(Exception):
    """A live batch already exists for the artist's MusicBrainz id."""

    def __init__(self, batch_id: str) -> None:
        super().__init__(f"active discography batch exists: {batch_id}")
        self.batch_id = batch_id


def batch_task_dead_sql(alias: str) -> str:
    """SQL predicate: the batch's driver task is unset, missing or ended.

    Binds ``:ended`` (see ``ENDED_TASK_STATUSES``).
    """
    return (
        f"({alias}.task_id IS NULL OR NOT EXISTS ("
        f"SELECT 1 FROM tasks t WHERE t.id = {alias}.task_id AND t.status <> ALL(:ended)))"
    )


def item_download_alive_sql(alias: str) -> str:
    """SQL predicate: the item's download task exists and has not ended.

    Binds ``:ended`` (see ``ENDED_TASK_STATUSES``).
    """
    return (
        f"EXISTS (SELECT 1 FROM tasks t WHERE t.id = {alias}.download_task_id "
        "AND t.status <> ALL(:ended))"
    )


def release_batch_downloads(session: Session, batch_id: str, *, error: str) -> int:
    """Fail every ``downloading`` item whose download task ended or never existed."""
    result = session.execute(
        text(
            """
            UPDATE soulseek_discography_items i
            SET status = 'failed', error = :error, updated_at = now()
            WHERE i.batch_id = CAST(:batch_id AS uuid)
              AND i.status = 'downloading'
              AND NOT EXISTS (
                  SELECT 1 FROM tasks t
                  WHERE t.id = i.download_task_id
                    AND t.status <> ALL(:ended)
              )
            """
        ),
        {"batch_id": batch_id, "error": error, "ended": list(ENDED_TASK_STATUSES)},
    )
    return int(cast(CursorResult[Any], result).rowcount or 0)


def _find_live_batch(session: Session, artist_mbid: str, *, lock: bool = False):
    return session.execute(
        text(
            f"""
            SELECT b.id::text AS id, b.status, b.task_id,
                   {batch_task_dead_sql("b")} AS task_dead
            FROM soulseek_discography_batches b
            WHERE b.artist_mbid = :artist_mbid
              AND b.status = ANY(:live)
            {"FOR UPDATE OF b" if lock else ""}
            """
        ),
        {
            "artist_mbid": artist_mbid,
            "live": list(_LIVE_BATCH_STATUSES),
            "ended": list(ENDED_TASK_STATUSES),
        },
    ).first()


def create_discography_batch(
    *,
    artist_name: str,
    artist_mbid: str,
    library_artist_id: int | None,
    created_by: int | None,
    items: list[dict],
    session: Session | None = None,
) -> str:
    def _impl(current: Session) -> str:
        live = _find_live_batch(current, artist_mbid, lock=True)
        if live is not None:
            if live.status in ("searching", "downloading") and live.task_dead:
                current.execute(
                    text(
                        "UPDATE soulseek_discography_batches "
                        "SET status = 'interrupted', updated_at = now() "
                        "WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": live.id},
                )
                release_frozen_batch_items(current, live.id, actor_user_id=created_by)
            else:
                raise ActiveDiscographyBatchExists(live.id)

        try:
            with current.begin_nested():
                batch_id = current.execute(
                    text(
                        """
                        INSERT INTO soulseek_discography_batches
                            (artist_name, artist_mbid, library_artist_id, status, created_by)
                        VALUES
                            (:artist_name, :artist_mbid, :library_artist_id, 'searching', :created_by)
                        RETURNING id::text
                        """
                    ),
                    {
                        "artist_name": artist_name,
                        "artist_mbid": artist_mbid,
                        "library_artist_id": library_artist_id,
                        "created_by": created_by,
                    },
                ).scalar_one()
        except IntegrityError:
            winner = _find_live_batch(current, artist_mbid)
            if winner is None:
                raise
            raise ActiveDiscographyBatchExists(winner.id) from None

        if items:
            current.execute(
                text(
                    """
                    INSERT INTO soulseek_discography_items (
                        batch_id, position, release_group_mbid, title, primary_type,
                        secondary_types, first_release_date, local_album_id, upgrade, status
                    ) VALUES (
                        CAST(:batch_id AS uuid), :position, :release_group_mbid, :title,
                        :primary_type, CAST(:secondary_types AS jsonb),
                        :first_release_date, :local_album_id, :upgrade, 'pending'
                    )
                    """
                ),
                [
                    {
                        "batch_id": batch_id,
                        "position": position,
                        "release_group_mbid": item["release_group_mbid"],
                        "title": item["title"],
                        "primary_type": item.get("primary_type"),
                        "secondary_types": json.dumps(
                            item.get("secondary_types") or []
                        ),
                        "first_release_date": item.get("first_release_date"),
                        "local_album_id": item.get("local_album_id"),
                        "upgrade": bool(item.get("upgrade")),
                    }
                    for position, item in enumerate(items)
                ],
            )
        return batch_id

    with optional_scope(session) as current:
        return _impl(current)


def attach_discography_batch_task(
    batch_id: str, task_id: str, *, session: Session | None = None
) -> None:
    with optional_scope(session) as current:
        current.execute(
            text(
                "UPDATE soulseek_discography_batches "
                "SET task_id = :task_id, updated_at = now() "
                "WHERE id = CAST(:batch_id AS uuid)"
            ),
            {"batch_id": batch_id, "task_id": task_id},
        )


def queue_discography_downloads(
    batch_id: str,
    selections: list[tuple[int, int]],
    *,
    session: Session | None = None,
) -> int:
    chosen = dict(selections)

    def _impl(current: Session) -> int:
        status = current.execute(
            text(
                "SELECT status FROM soulseek_discography_batches "
                "WHERE id = CAST(:batch_id AS uuid) FOR UPDATE"
            ),
            {"batch_id": batch_id},
        ).scalar_one_or_none()
        if status != "review":
            raise BatchNotInReview(f"batch {batch_id} is not in review")

        rows = current.execute(
            text(
                """
                SELECT id, status, jsonb_array_length(candidates) AS candidate_count
                FROM soulseek_discography_items
                WHERE batch_id = CAST(:batch_id AS uuid)
                FOR UPDATE
                """
            ),
            {"batch_id": batch_id},
        ).all()
        by_id = {row.id: row for row in rows}
        for item_id, index in chosen.items():
            row = by_id.get(item_id)
            if row is None:
                raise ValueError(f"item {item_id} does not belong to batch {batch_id}")
            if row.status not in ("found", "doubtful", "not_found"):
                raise ValueError(f"item {item_id} cannot be queued from {row.status}")
            if index < 0 or index >= row.candidate_count:
                raise ValueError(f"item {item_id} has no candidate {index}")

        for item_id, index in chosen.items():
            current.execute(
                text(
                    "UPDATE soulseek_discography_items "
                    "SET status = 'queued', selected_candidate = :index, updated_at = now() "
                    "WHERE id = :item_id"
                ),
                {"item_id": item_id, "index": index},
            )
        current.execute(
            text(
                """
                UPDATE soulseek_discography_items
                SET status = 'skipped', updated_at = now()
                WHERE batch_id = CAST(:batch_id AS uuid)
                  AND status IN ('found', 'doubtful', 'not_found')
                """
            ),
            {"batch_id": batch_id},
        )
        current.execute(
            text(
                "UPDATE soulseek_discography_batches "
                "SET status = 'downloading', updated_at = now() "
                "WHERE id = CAST(:batch_id AS uuid)"
            ),
            {"batch_id": batch_id},
        )
        return len(chosen)

    with optional_scope(session) as current:
        return _impl(current)


def skip_unstarted_items(session: Session, batch_id: str) -> int:
    """Mark every item that never started downloading as ``skipped``."""
    result = session.execute(
        text(
            """
            UPDATE soulseek_discography_items
            SET status = 'skipped', updated_at = now()
            WHERE batch_id = CAST(:batch_id AS uuid)
              AND status = ANY(:statuses)
            """
        ),
        {"batch_id": batch_id, "statuses": list(CANCEL_SKIPPED_ITEM_STATUSES)},
    )
    return int(cast(CursorResult[Any], result).rowcount or 0)


def _lock_batch(session: Session, batch_id: str):
    row = session.execute(
        text(
            "SELECT status, task_id FROM soulseek_discography_batches "
            "WHERE id = CAST(:batch_id AS uuid) FOR UPDATE"
        ),
        {"batch_id": batch_id},
    ).first()
    if row is None:
        raise DiscographyBatchNotFound(batch_id)
    return row


def _enqueue_driver(
    session: Session,
    batch_id: str,
    *,
    actor_user_id: int | None,
    reuse_live: bool = True,
) -> tuple[str, bool]:
    """Create the driver task and attach it, or reuse the live one.

    With ``reuse_live=False`` a deduplicated task is never attached: the caller
    needs a fresh run and a live task would not give it one.

    Returns ``(task_id, deduplicated)``. Runs in the caller's transaction so a
    batch never points at a task that was not committed with it.
    """
    dedup_key = discography_batch_dedup_key(batch_id)
    params = {"batch_id": batch_id}
    task_id = create_task_dedup(
        DRIVER_TASK_TYPE,
        params,
        dedup_key=dedup_key,
        actor_user_id=actor_user_id,
        session=session,
    )
    deduplicated = task_id is None
    if task_id is None and reuse_live:
        task_id = find_active_task_by_type_params(
            DRIVER_TASK_TYPE, params, dedup_key=dedup_key, session=session
        )
    if task_id is None:
        raise DiscographyBatchConflict(
            f"batch {batch_id} driver task is finishing; retry shortly"
        )
    attach_discography_batch_task(batch_id, task_id, session=session)
    return task_id, deduplicated


def create_discography_batch_with_task(
    *,
    artist_name: str,
    artist_mbid: str,
    library_artist_id: int | None,
    created_by: int | None,
    items: list[dict],
) -> tuple[str, str]:
    """Create a batch and its driver task in one transaction.

    A batch without a task counts as dead and can be superseded, so the batch,
    the task and the link between them commit together.
    """
    with transaction_scope() as session:
        batch_id = create_discography_batch(
            artist_name=artist_name,
            artist_mbid=artist_mbid,
            library_artist_id=library_artist_id,
            created_by=created_by,
            items=items,
            session=session,
        )
        task_id, _ = _enqueue_driver(session, batch_id, actor_user_id=created_by)
    return batch_id, task_id


def start_discography_downloads(
    batch_id: str,
    selections: list[tuple[int, int]],
    *,
    actor_user_id: int | None = None,
) -> tuple[str, bool]:
    """Queue the chosen items and re-enqueue the driver in one transaction."""
    with transaction_scope() as session:
        row = _lock_batch(session, batch_id)
        if row.status != "review":
            raise BatchNotInReview(f"batch {batch_id} is not in review")
        queue_discography_downloads(batch_id, selections, session=session)
        # The review-phase driver may still be running or completing and would
        # swallow the new task through its dedup key: release the key first.
        if row.task_id:
            release_task_dedup_key(row.task_id, session=session)
        return _enqueue_driver(
            session, batch_id, actor_user_id=actor_user_id, reuse_live=False
        )


def resume_discography_batch(
    batch_id: str, *, actor_user_id: int | None = None
) -> tuple[str, bool]:
    """Re-enqueue the driver of a ``searching`` or ``downloading`` batch."""
    with transaction_scope() as session:
        status = _lock_batch(session, batch_id).status
        if status not in ("searching", "downloading"):
            raise DiscographyBatchConflict(f"batch {batch_id} is {status}")
        return _enqueue_driver(session, batch_id, actor_user_id=actor_user_id)


def _cancel_pending_downloads(
    session: Session, batch_id: str, *, actor_user_id: int | None
) -> int:
    """Cancel child downloads that have not started and skip their items.

    Runs before ``release_batch_downloads`` so these items end ``skipped``, not
    ``failed``. Running children are left alone and finish normally.
    """
    rows = session.execute(
        text(
            """
            SELECT i.id AS item_id, t.id AS task_id
            FROM soulseek_discography_items i
            JOIN tasks t ON t.id = i.download_task_id
            WHERE i.batch_id = CAST(:batch_id AS uuid)
              AND i.status = 'downloading'
              AND t.type = :task_type
              AND t.status = 'pending'
            ORDER BY i.id
            FOR UPDATE OF i, t
            """
        ),
        {"batch_id": batch_id, "task_type": DOWNLOAD_TASK_TYPE},
    ).all()
    stopped: list[int] = []
    for row in rows:
        try:
            request_cancellation(
                row.task_id, actor_user_id=actor_user_id, session=session
            )
        except DiagnosticError:
            # Raced into a state that cannot be cancelled: let it run.
            continue
        stopped.append(row.item_id)
    if stopped:
        session.execute(
            text(
                "UPDATE soulseek_discography_items "
                "SET status = 'skipped', updated_at = now() WHERE id = ANY(:ids)"
            ),
            {"ids": stopped},
        )
    return len(stopped)


def release_frozen_batch_items(
    session: Session, batch_id: str, *, actor_user_id: int | None
) -> dict:
    """Release the items of a batch that was just cancelled or interrupted.

    Every path that freezes a batch calls this in the same transaction, after
    locking the batch row: child downloads that have not started are cancelled
    and their items skipped, ``downloading`` items whose task ended or never
    existed fail, and items that never started are skipped. Downloads still
    alive finish normally.
    """
    stopped = _cancel_pending_downloads(session, batch_id, actor_user_id=actor_user_id)
    released = release_batch_downloads(session, batch_id, error=DOWNLOAD_ENDED_ERROR)
    skipped = skip_unstarted_items(session, batch_id)
    return {"released": released, "skipped": skipped + stopped}


def cancel_discography_batch(
    batch_id: str, *, actor_user_id: int | None = None
) -> dict:
    """Cancel a batch without relying on the worker, in one transaction.

    Requests cancellation of the driver task (a pending one never runs again),
    marks the batch ``cancelled``, fails ``downloading`` items whose task ended and
    skips every item that never started. Downloads still alive finish normally.
    """
    with transaction_scope() as session:
        row = _lock_batch(session, batch_id)
        if row.status in ("done", "cancelled"):
            raise DiscographyBatchConflict(f"batch {batch_id} is {row.status}")
        if row.task_id:
            try:
                request_cancellation(
                    row.task_id, actor_user_id=actor_user_id, session=session
                )
            except DiagnosticError as exc:
                if exc.code != "NOT_FOUND":
                    raise DiscographyBatchConflict(str(exc)) from exc
        session.execute(
            text(
                "UPDATE soulseek_discography_batches "
                "SET status = 'cancelled', updated_at = now() "
                "WHERE id = CAST(:batch_id AS uuid)"
            ),
            {"batch_id": batch_id},
        )
        return release_frozen_batch_items(
            session, batch_id, actor_user_id=actor_user_id
        )


__all__ = [
    "CANCEL_SKIPPED_ITEM_STATUSES",
    "DOWNLOAD_ENDED_ERROR",
    "BatchNotInReview",
    "DiscographyBatchConflict",
    "DiscographyBatchNotFound",
    "cancel_discography_batch",
    "create_discography_batch_with_task",
    "resume_discography_batch",
    "skip_unstarted_items",
    "start_discography_downloads",
    "ENDED_TASK_STATUSES",
    "ActiveDiscographyBatchExists",
    "attach_discography_batch_task",
    "batch_task_dead_sql",
    "create_discography_batch",
    "queue_discography_downloads",
    "release_batch_downloads",
    "release_frozen_batch_items",
]
