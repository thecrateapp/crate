"""Reads for Soulseek discography batches."""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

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
        items = (
            current.execute(
                text(
                    """
                    SELECT id, batch_id::text AS batch_id, position, release_group_mbid,
                           title, primary_type, secondary_types, first_release_date,
                           local_album_id, upgrade, status, edition_track_counts,
                           search_id, search_started_at, search_query_index, candidates,
                           selected_candidate, download_task_id, result, error, updated_at
                    FROM soulseek_discography_items
                    WHERE batch_id = CAST(:batch_id AS uuid)
                    ORDER BY position
                    """
                ),
                {"batch_id": batch_id},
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
                    """
                    SELECT b.id::text AS id, b.artist_name, b.artist_mbid,
                           b.library_artist_id, b.status, b.task_id, b.created_by,
                           b.next_search_at, b.last_dispatched_at, b.error,
                           b.created_at, b.updated_at,
                           COALESCE(
                               (
                                   SELECT jsonb_object_agg(s.status, s.n)
                                   FROM (
                                       SELECT i.status, count(*) AS n
                                       FROM soulseek_discography_items i
                                       WHERE i.batch_id = b.id
                                       GROUP BY i.status
                                   ) s
                               ),
                               '{}'::jsonb
                           ) AS counts
                    FROM soulseek_discography_batches b
                    ORDER BY b.created_at DESC, b.id
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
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
