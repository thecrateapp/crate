"""Reads for Soulseek discography batches."""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.repositories.soulseek_discography import (
    DOWNLOAD_ENDED_ERROR,
    ENDED_TASK_STATUSES,
    item_download_alive_sql,
)
from crate.db.tx import read_scope


def _released_sql(batch_status: str, alias: str = "i") -> str:
    """SQL predicate: the item would have been released when its batch froze.

    A ``downloading`` item of a cancelled or interrupted batch whose download
    task ended or never existed: ``release_frozen_batch_items`` fails it, and
    reads report it the same way when the batch was frozen without releasing
    its items. Binds ``:ended``.
    """
    return (
        f"({batch_status} IN ('cancelled', 'interrupted') "
        f"AND {alias}.status = 'downloading' "
        f"AND NOT {item_download_alive_sql(alias)})"
    )


_BATCH_COLUMNS = """
    id::text AS id, artist_name, artist_mbid, library_artist_id, status, task_id,
    created_by, next_search_at, last_dispatched_at, error, created_at, updated_at
"""


def get_discography_batch(
    batch_id: str, *, session: Session | None = None
) -> dict | None:
    def _impl(current: Session) -> dict | None:
        batch = (
            current.execute(
                text(
                    f"SELECT {_BATCH_COLUMNS} FROM soulseek_discography_batches "
                    "WHERE id = CAST(:batch_id AS uuid)"
                ),
                {"batch_id": batch_id},
            )
            .mappings()
            .first()
        )
        if batch is None:
            return None
        released = _released_sql(":batch_status")
        items = (
            current.execute(
                text(
                    f"""
                    SELECT i.id, i.batch_id::text AS batch_id, i.position,
                           i.release_group_mbid, i.title, i.primary_type,
                           i.secondary_types, i.first_release_date, i.local_album_id,
                           i.upgrade,
                           CASE WHEN {released} THEN 'failed' ELSE i.status END AS status,
                           i.edition_track_counts, i.search_id, i.search_started_at,
                           i.search_query_index, i.candidates, i.selected_candidate,
                           i.download_task_id, i.result,
                           CASE WHEN {released} THEN :released_error ELSE i.error END
                               AS error,
                           i.updated_at
                    FROM soulseek_discography_items i
                    WHERE i.batch_id = CAST(:batch_id AS uuid)
                    ORDER BY i.position
                    """
                ),
                {
                    "batch_id": batch_id,
                    "batch_status": batch["status"],
                    "ended": list(ENDED_TASK_STATUSES),
                    "released_error": DOWNLOAD_ENDED_ERROR,
                },
            )
            .mappings()
            .all()
        )
        return {**batch, "items": [dict(item) for item in items]}

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def list_discography_batches(
    *, limit: int = 20, session: Session | None = None
) -> list[dict]:
    def _impl(current: Session) -> list[dict]:
        rows = (
            current.execute(
                text(
                    f"""
                    SELECT b.id::text AS id, b.artist_name, b.artist_mbid,
                           b.library_artist_id, b.status, b.task_id, b.created_by,
                           b.next_search_at, b.last_dispatched_at, b.error,
                           b.created_at, b.updated_at,
                           COALESCE(
                               (
                                   SELECT jsonb_object_agg(s.status, s.n)
                                   FROM (
                                       SELECT r.status, count(*) AS n
                                       FROM (
                                           SELECT CASE WHEN {_released_sql("b.status")}
                                                       THEN 'failed' ELSE i.status
                                                  END AS status
                                           FROM soulseek_discography_items i
                                           WHERE i.batch_id = b.id
                                       ) r
                                       GROUP BY r.status
                                   ) s
                               ),
                               '{{}}'::jsonb
                           ) AS counts
                    FROM soulseek_discography_batches b
                    ORDER BY b.created_at DESC, b.id
                    LIMIT :limit
                    """
                ),
                {"limit": limit, "ended": list(ENDED_TASK_STATUSES)},
            )
            .mappings()
            .all()
        )
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def count_active_manual_download_tasks(
    task_types: Collection[str], *, session: Session | None = None
) -> int:
    def _impl(current: Session) -> int:
        return int(
            current.execute(
                text(
                    """
                    SELECT count(*) FROM tasks
                    WHERE type = ANY(:types)
                      AND status IN ('pending', 'running')
                      AND params_json->>'discography_item_id' IS NULL
                    """
                ),
                {"types": list(task_types)},
            ).scalar_one()
        )

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = [
    "count_active_manual_download_tasks",
    "get_discography_batch",
    "list_discography_batches",
]
