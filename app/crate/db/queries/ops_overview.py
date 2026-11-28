"""Read-only signal queries for the admin system overview evaluator."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope


def count_failed_tasks_since(since: datetime, *, session: Session | None = None) -> int:
    def _impl(current):
        return int(
            current.execute(
                text(
                    "SELECT COUNT(*) FROM tasks "
                    "WHERE status = 'failed' AND updated_at >= :since"
                ),
                {"since": since},
            ).scalar_one()
        )

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def count_play_events_between(
    start: datetime, end: datetime, *, session: Session | None = None
) -> int:
    def _impl(current):
        return int(
            current.execute(
                text(
                    "SELECT COUNT(*) FROM user_play_events "
                    "WHERE created_at >= :start AND created_at < :end"
                ),
                {"start": start, "end": end},
            ).scalar_one()
        )

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def count_imported_since(since: datetime, *, session: Session | None = None) -> int:
    def _impl(current):
        return int(
            current.execute(
                text(
                    "SELECT COUNT(*) FROM import_queue_items "
                    "WHERE status = 'imported' AND updated_at >= :since"
                ),
                {"since": since},
            ).scalar_one()
        )

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def oldest_pending_import_at(*, session: Session | None = None) -> datetime | None:
    def _impl(current):
        return current.execute(
            text(
                "SELECT MIN(discovered_at) FROM import_queue_items "
                "WHERE status = 'pending'"
            )
        ).scalar_one()

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = [
    "count_failed_tasks_since",
    "count_imported_since",
    "count_play_events_between",
    "oldest_pending_import_at",
]
