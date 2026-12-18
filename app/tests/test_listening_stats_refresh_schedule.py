from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from crate.db.jobs.user_listening_projections import (
    FACET_BACKFILL_PER_SWEEP,
    FACET_STATS_VERSION,
    users_pending_facet_backfill,
)
from crate.db.repositories.tasks import release_task_dedup_key
from crate.db.repositories.user_library_aggregate_runner import (
    refresh_user_listening_aggregates,
    schedule_dirty_listening_refreshes,
    schedule_user_listening_refresh,
)
from crate.db.repositories.user_library_playback_writes import (
    _schedule_stats_refresh,
)
from crate.db.tx import read_scope, transaction_scope


def _mark_dirty(user_id: int = 1, day: date = date(2026, 10, 25)) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO user_listening_dirty_days (user_id, day) "
                "VALUES (:user_id, :day) ON CONFLICT DO NOTHING"
            ),
            {"user_id": user_id, "day": day},
        )


def _refresh_tasks() -> list[dict]:
    with read_scope() as session:
        return [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT id, status, dedup_key, params_json FROM tasks "
                    "WHERE type = 'refresh_user_listening_stats' ORDER BY created_at"
                )
            ).mappings()
        ]


def test_sweep_queues_one_refresh_per_user_with_dirty_days(pg_db):
    _mark_dirty()

    assert schedule_dirty_listening_refreshes() == [1]
    assert schedule_dirty_listening_refreshes() == [1]

    tasks = _refresh_tasks()
    assert len(tasks) == 1
    assert tasks[0]["dedup_key"] == "listening-stats:1"
    assert tasks[0]["params_json"] == {"user_id": 1}


def test_sweep_does_nothing_without_dirty_days(pg_db):
    assert schedule_dirty_listening_refreshes() == []
    assert _refresh_tasks() == []


def test_a_running_refresh_that_released_its_key_lets_new_plays_queue(pg_db):
    first = schedule_user_listening_refresh(1)
    assert first is not None
    pg_db.update_task(first, status="running")
    assert schedule_user_listening_refresh(1) is None

    release_task_dedup_key(first)

    assert schedule_user_listening_refresh(1) is not None


def test_the_sweep_rescues_a_play_swallowed_by_the_debounce(pg_db, monkeypatch):
    cache: dict[str, object] = {}
    monkeypatch.setattr(
        "crate.db.repositories.user_library_playback_writes.get_cache",
        lambda key, max_age_seconds=None: cache.get(key),
    )
    monkeypatch.setattr(
        "crate.db.repositories.user_library_playback_writes.set_cache",
        lambda key, value, ttl=None: cache.__setitem__(key, value),
    )

    _schedule_stats_refresh(1)
    [first] = _refresh_tasks()
    pg_db.update_task(first["id"], status="completed")

    _mark_dirty()
    _schedule_stats_refresh(1)
    assert len(_refresh_tasks()) == 1

    schedule_dirty_listening_refreshes()
    tasks = _refresh_tasks()
    assert len(tasks) == 2
    assert tasks[-1]["status"] == "pending"


def test_the_sweep_is_scheduled_every_five_minutes():
    from crate.scheduler import DEFAULT_SCHEDULES
    from crate.worker_handlers.analysis import ANALYSIS_TASK_HANDLERS

    assert DEFAULT_SCHEDULES["refresh_dirty_listening_stats"] == 300
    assert "refresh_dirty_listening_stats" in ANALYSIS_TASK_HANDLERS


def _record_refresh_handler(monkeypatch, *, fail: bool = False) -> list:
    """Stub the refresh handler's collaborators into one ordered call log."""
    log: list = []

    def _refresh(user_id: int) -> dict:
        if fail:
            raise RuntimeError("refresh failed")
        log.append(("refresh", user_id))
        return {}

    monkeypatch.setattr(
        "crate.db.repositories.user_library_aggregate_runner."
        "refresh_user_listening_aggregates",
        _refresh,
    )
    monkeypatch.setattr(
        "crate.db.repositories.tasks.release_task_dedup_key", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "crate.db.domain_events.append_domain_event",
        lambda event_type, *a, **k: log.append(("event", event_type)),
    )
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_invalidation",
        lambda *scopes: log.append(("broadcast", scopes)),
    )
    monkeypatch.setattr(
        "crate.worker_handlers.analysis.emit_progress", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "crate.worker_handlers.analysis.emit_task_event", lambda *a, **k: None
    )
    return log


def test_a_completed_refresh_invalidates_history_once(monkeypatch):
    from crate.worker_handlers.analysis import _handle_refresh_user_listening_stats

    log = _record_refresh_handler(monkeypatch)

    result = _handle_refresh_user_listening_stats("task", {"user_id": 7}, {})

    assert result == {"ok": True, "user_id": 7}
    # The play-events route broadcasts history before the debounced refresh
    # runs; the listening line reads the rollups, so it needs a second
    # invalidation once they are committed.
    assert [entry for entry in log if entry[0] == "broadcast"] == [
        ("broadcast", ("history",))
    ]
    assert log.index(("refresh", 7)) < log.index(("broadcast", ("history",)))


def test_a_failed_or_invalid_refresh_does_not_invalidate_history(monkeypatch):
    from crate.worker_handlers.analysis import _handle_refresh_user_listening_stats

    log = _record_refresh_handler(monkeypatch)
    assert _handle_refresh_user_listening_stats("task", {}, {})["ok"] is False
    assert log == []

    log = _record_refresh_handler(monkeypatch, fail=True)
    with pytest.raises(RuntimeError):
        _handle_refresh_user_listening_stats("task", {"user_id": 7}, {})
    assert log == []


def _legacy_users(count: int) -> list[int]:
    """Users built before migration 185: a state row, no facet marker."""
    with transaction_scope() as session:
        ids = [
            session.execute(
                text(
                    "INSERT INTO users (email, name, created_at) "
                    "VALUES (:email, :name, NOW()) RETURNING id"
                ),
                {"email": f"legacy-{index}@test.local", "name": f"Legacy {index}"},
            ).scalar_one()
            for index in range(count)
        ]
        session.execute(
            text(
                "INSERT INTO user_listening_projection_state "
                "(user_id, timezone, built_at, refreshed_at, facet_stats_version) "
                "SELECT id, 'UTC', NOW(), NOW(), 0 FROM unnest(:ids) AS id"
            ),
            {"ids": ids},
        )
    return ids


def test_sweep_queues_at_most_the_backfill_batch(pg_db):
    ids = _legacy_users(FACET_BACKFILL_PER_SWEEP + 5)

    first = schedule_dirty_listening_refreshes()

    assert FACET_BACKFILL_PER_SWEEP == 25
    assert len(first) == FACET_BACKFILL_PER_SWEEP
    assert set(first) <= set(ids)
    tasks = _refresh_tasks()
    assert len(tasks) == FACET_BACKFILL_PER_SWEEP
    assert {task["dedup_key"] for task in tasks} == {
        f"listening-stats:{user_id}" for user_id in first
    }

    # Users whose refresh is still queued do not eat the next sweep's batch.
    second = schedule_dirty_listening_refreshes()
    assert set(second).isdisjoint(first)
    assert len(second) == 5
    assert len(_refresh_tasks()) == len(ids)


def test_a_refresh_takes_a_user_out_of_the_backfill(pg_db):
    [user_id] = _legacy_users(1)
    assert schedule_dirty_listening_refreshes() == [user_id]

    refresh_user_listening_aggregates(user_id)
    for task in _refresh_tasks():
        pg_db.update_task(task["id"], status="completed")

    assert schedule_dirty_listening_refreshes() == []
    with read_scope() as session:
        marker = session.execute(
            text(
                "SELECT facet_stats_version FROM user_listening_projection_state "
                "WHERE user_id = :u"
            ),
            {"u": user_id},
        ).scalar_one()
    assert marker == FACET_STATS_VERSION


def test_new_user_without_plays_is_not_swept(pg_db):
    # A user who never played has no projection state, so nothing is stale.
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO users (email, name, created_at) "
                "VALUES ('quiet@test.local', 'Quiet', NOW())"
            )
        )

    assert schedule_dirty_listening_refreshes() == []
    assert _refresh_tasks() == []


def _stateless_user(email: str, *, plays: int) -> int:
    """A user whose only plays predate migration 105: raw events, no state row."""
    with transaction_scope() as session:
        user_id = session.execute(
            text(
                "INSERT INTO users (email, name, created_at) "
                "VALUES (:email, :email, NOW()) RETURNING id"
            ),
            {"email": email},
        ).scalar_one()
        for index in range(plays):
            session.execute(
                text(
                    """
                    INSERT INTO user_play_events (
                        user_id, title, artist, album, started_at, ended_at,
                        played_seconds, was_completed, created_at
                    )
                    VALUES (
                        :user_id, :title, 'Old Artist', 'Old Album',
                        TIMESTAMPTZ '2020-03-01 10:00+00' + make_interval(mins => :i * 5),
                        TIMESTAMPTZ '2020-03-01 10:04+00' + make_interval(mins => :i * 5),
                        240, TRUE,
                        TIMESTAMPTZ '2020-03-01 10:04+00' + make_interval(mins => :i * 5)
                    )
                    """
                ),
                {"user_id": user_id, "title": f"Song {index}", "i": index},
            )
    return user_id


def test_a_stateless_user_with_plays_is_swept_then_built(pg_db):
    quiet = _stateless_user("never-played@test.local", plays=0)
    user_id = _stateless_user("pre-105@test.local", plays=3)

    assert schedule_dirty_listening_refreshes() == [user_id]
    assert quiet not in [task["params_json"]["user_id"] for task in _refresh_tasks()]

    refresh_user_listening_aggregates(user_id)
    for task in _refresh_tasks():
        pg_db.update_task(task["id"], status="completed")

    with read_scope() as session:
        assert users_pending_facet_backfill(session) == []
        marker = session.execute(
            text(
                "SELECT facet_stats_version FROM user_listening_projection_state "
                "WHERE user_id = :u"
            ),
            {"u": user_id},
        ).scalar_one()
    assert marker == FACET_STATS_VERSION
    assert schedule_dirty_listening_refreshes() == []


def test_stateless_users_rank_with_the_never_tried_and_respect_the_cap(pg_db):
    [legacy] = _legacy_users(1)
    stateless = _stateless_user("pre-105@test.local", plays=1)
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE user_listening_projection_state "
                "SET refreshed_at = NOW() - INTERVAL '2 days' WHERE user_id = :u"
            ),
            {"u": legacy},
        )

    with read_scope() as session:
        # Never refreshed sorts before the oldest refresh.
        assert users_pending_facet_backfill(session, limit=2) == [stateless, legacy]
        assert users_pending_facet_backfill(session, limit=1) == [stateless]

    task_id = schedule_user_listening_refresh(stateless)
    assert task_id is not None
    pg_db.update_task(task_id, status="running")
    release_task_dedup_key(task_id)
    with read_scope() as session:
        assert users_pending_facet_backfill(session) == [legacy]


def test_a_user_whose_refresh_is_running_is_not_swept(pg_db):
    [user_id, other] = _legacy_users(2)
    task_id = schedule_user_listening_refresh(user_id)
    assert task_id is not None
    pg_db.update_task(task_id, status="running")
    # The handler releases the dedup key on start, so only the task params and
    # status still say that this user is being refreshed.
    release_task_dedup_key(task_id)

    assert schedule_dirty_listening_refreshes() == [other]


def test_users_whose_last_attempt_is_oldest_are_swept_first(pg_db):
    first, second, third = _legacy_users(3)
    # A user whose refresh keeps failing is retried after the users that have
    # not been tried yet, so it cannot hold the front of every batch.
    failed = schedule_user_listening_refresh(first)
    assert failed is not None
    pg_db.update_task(failed, status="failed")

    with read_scope() as session:
        batch = users_pending_facet_backfill(session, limit=2)

    assert batch == [second, third]
    with read_scope() as session:
        assert users_pending_facet_backfill(session, limit=3) == [
            second,
            third,
            first,
        ]

    # Among tried users the older attempt goes first, whatever the ids: first
    # was tried just now, second an hour ago and third three hours ago.
    for user_id, age in ((second, "1 hour"), (third, "3 hours")):
        task = schedule_user_listening_refresh(user_id)
        assert task is not None
        pg_db.update_task(task, status="failed")
        with transaction_scope() as session:
            session.execute(
                text(
                    "UPDATE tasks SET created_at = NOW() - CAST(:age AS interval) "
                    "WHERE id = :id"
                ),
                {"age": age, "id": task},
            )
    with read_scope() as session:
        assert users_pending_facet_backfill(session, limit=3) == [
            third,
            second,
            first,
        ]


def test_nothing_pending_returns_an_empty_batch(pg_db):
    _legacy_users(2)
    with transaction_scope() as session:
        session.execute(
            text("UPDATE user_listening_projection_state SET facet_stats_version = :v"),
            {"v": FACET_STATS_VERSION},
        )

    with read_scope() as session:
        assert users_pending_facet_backfill(session) == []


def test_equal_attempts_fall_back_to_the_oldest_refresh_then_the_id(pg_db):
    first, second, third = _legacy_users(3)
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE user_listening_projection_state "
                "SET refreshed_at = NOW() - INTERVAL '2 days' WHERE user_id = :u"
            ),
            {"u": third},
        )

    with read_scope() as session:
        assert users_pending_facet_backfill(session, limit=3) == [
            third,
            first,
            second,
        ]
