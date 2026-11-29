"""Read queries behind the admin system overview signals."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from crate.db.queries.ops_overview import (
    count_failed_tasks_since,
    count_imported_since,
    count_play_events_between,
    oldest_pending_import_at,
)
from crate.db.tx import transaction_scope


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _insert_task(task_id: str, status: str, updated_at: datetime) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO tasks (id, type, status, created_at, updated_at) "
                "VALUES (:id, 'scan', :status, :ts, :ts)"
            ),
            {"id": task_id, "status": status, "ts": updated_at},
        )


def _insert_import(
    path: str, status: str, discovered: datetime, updated: datetime
) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO import_queue_items "
                "(source, path, artist, album, status, payload_json, discovered_at, updated_at) "
                "VALUES ('test', :path, 'A', 'B', :status, '{}', :disc, :upd)"
            ),
            {"path": path, "status": status, "disc": discovered, "upd": updated},
        )


def _insert_play(created_at: datetime) -> None:
    with transaction_scope() as session:
        user_id = session.execute(
            text("SELECT id FROM users ORDER BY id LIMIT 1")
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO user_play_events (user_id, started_at, ended_at, created_at) "
                "VALUES (:uid, :ts, :ts, :ts)"
            ),
            {"uid": user_id, "ts": created_at},
        )


def test_count_failed_tasks_since_only_counts_recent_failures(pg_db):
    now = _now()
    _insert_task("t-new", "failed", now - timedelta(minutes=30))
    _insert_task("t-old", "failed", now - timedelta(hours=2))
    _insert_task("t-done", "completed", now - timedelta(minutes=10))

    assert count_failed_tasks_since(now - timedelta(hours=1)) == 1


def test_count_play_events_between_is_half_open(pg_db):
    now = _now()
    _insert_play(now - timedelta(hours=1))
    _insert_play(now - timedelta(hours=25))
    _insert_play(now - timedelta(days=7, hours=1))

    assert count_play_events_between(now - timedelta(hours=24), now) == 1
    assert (
        count_play_events_between(now - timedelta(days=8), now - timedelta(days=7)) == 1
    )


def test_import_queue_counts_and_oldest_pending(pg_db):
    now = _now()
    oldest = now - timedelta(days=3)
    _insert_import(
        "/a", "imported", now - timedelta(days=1), now - timedelta(minutes=5)
    )
    _insert_import("/b", "imported", now - timedelta(days=1), now - timedelta(hours=5))
    _insert_import("/c", "pending", oldest, now)
    _insert_import("/d", "pending", now - timedelta(hours=1), now)

    assert count_imported_since(now - timedelta(hours=1)) == 1
    assert oldest_pending_import_at() == oldest


def test_empty_tables_return_zero_or_none(pg_db):
    now = _now()
    since = now - timedelta(hours=1)

    assert count_failed_tasks_since(since) == 0
    assert count_play_events_between(since, now) == 0
    assert count_imported_since(since) == 0
    assert oldest_pending_import_at() is None


def test_functions_accept_an_open_session(pg_db):
    from crate.db.tx import read_scope

    now = _now()
    with read_scope() as session:
        assert count_failed_tasks_since(now, session=session) == 0
        assert oldest_pending_import_at(session=session) is None
