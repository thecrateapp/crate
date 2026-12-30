"""Writes triggered by the API for Soulseek discography batches."""

from __future__ import annotations

import json

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from crate.db.tx import optional_scope

_LIVE_BATCH_STATUSES = ("searching", "review", "downloading")
ENDED_TASK_STATUSES = ("completed", "failed", "cancelled")


DOWNLOAD_ENDED_ERROR = "download task ended without a result"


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
    return int(result.rowcount or 0)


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
                release_batch_downloads(current, live.id, error=DOWNLOAD_ENDED_ERROR)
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
            raise ValueError(f"batch {batch_id} is not in review")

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


__all__ = [
    "DOWNLOAD_ENDED_ERROR",
    "ENDED_TASK_STATUSES",
    "ActiveDiscographyBatchExists",
    "attach_discography_batch_task",
    "batch_task_dead_sql",
    "create_discography_batch",
    "queue_discography_downloads",
    "release_batch_downloads",
]
