"""Incremental listening projections must match a full rebuild."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from crate.db.repositories.user_library_aggregate_runner import (
    recompute_user_listening_aggregates,
    refresh_user_listening_aggregates,
)
from crate.db.tx import read_scope, transaction_scope
from tests.conftest import PG_AVAILABLE
from tests.stats_history import (
    FACET_MBID,
    catalog_label,
    hybrid_tag,
    seed_listening_history,
    seed_stats_facets,
    tag_artists,
)

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

_TABLES = {
    "user_daily_listening": "day",
    "user_hourly_listening": "day, hour",
    "user_track_daily": "day, entity_key, artist, album",
    "user_entity_firsts": "entity_type, entity_key",
    "user_listening_sessions": "started_at",
    "user_track_stats": "stat_window, entity_key",
    "user_artist_stats": "stat_window, artist_name",
    "user_album_stats": "stat_window, entity_key",
    "user_genre_stats": "stat_window, genre_name",
    "user_scene_stats": "stat_window, scene_id",
    "user_label_stats": "stat_window, label_id",
}


def _snapshot(user_id: int = 1) -> dict:
    snapshot = {}
    with read_scope() as session:
        for table, order in _TABLES.items():
            rows = (
                session.execute(
                    text(f"SELECT * FROM {table} WHERE user_id = :u ORDER BY {order}"),
                    {"u": user_id},
                )
                .mappings()
                .all()
            )
            snapshot[table] = [
                {
                    key: round(value, 6) if isinstance(value, float) else value
                    for key, value in row.items()
                }
                for row in rows
            ]
    return snapshot


def _set_timezone(tz: str | None, user_id: int = 1) -> None:
    with transaction_scope() as session:
        session.execute(
            text("UPDATE users SET timezone = :tz WHERE id = :u"),
            {"tz": tz, "u": user_id},
        )


def _play(pg_db, track_id: int, ended_at: str, seconds: float = 200.0, n: int = 0):
    from datetime import datetime, timedelta

    ended = datetime.fromisoformat(ended_at)
    with read_scope() as session:
        track = (
            session.execute(
                text("SELECT title, artist, album FROM library_tracks WHERE id = :id"),
                {"id": track_id},
            )
            .mappings()
            .one()
        )
    return pg_db.record_play_event(
        1,
        client_event_id=f"live-{ended_at}-{n}",
        track_id=track_id,
        title=track["title"],
        artist=track["artist"],
        album=track["album"],
        started_at=(ended - timedelta(seconds=seconds)).isoformat(),
        ended_at=ended_at,
        played_seconds=seconds,
        track_duration_seconds=seconds,
        completion_ratio=1.0,
        was_skipped=False,
        was_completed=True,
        play_source_type="album",
        device_type="web",
        app_platform="listen-web",
    )


def test_incremental_refresh_matches_a_full_rebuild(pg_db):
    _set_timezone("Europe/Madrid")
    history = seed_listening_history(events=600, days=90)
    seed_stats_facets()
    recompute_user_listening_aggregates(1)
    assert _snapshot()["user_scene_stats"] and _snapshot()["user_label_stats"]

    track_a, track_b = history.track_ids[0], history.track_ids[5]
    for n, ended_at in enumerate(
        [
            "2026-10-06T21:40:00+00:00",
            "2026-10-06T22:20:00+00:00",
            "2026-09-12T23:30:00+00:00",
            "2026-07-01T10:00:00+00:00",
        ]
    ):
        _play(pg_db, track_a if n % 2 else track_b, ended_at, n=n)

    result = refresh_user_listening_aggregates(1)
    assert result["mode"] == "incremental"
    assert result["days"] == ["2026-07-01", "2026-09-13", "2026-10-06", "2026-10-07"]
    incremental = _snapshot()

    recompute_user_listening_aggregates(1)
    assert _snapshot() == incremental


def test_days_and_hours_follow_the_user_timezone(pg_db):
    _set_timezone("America/Los_Angeles")
    history = seed_listening_history(events=1, days=1)
    with transaction_scope() as session:
        session.execute(text("DELETE FROM user_play_events WHERE user_id = 1"))
    _play(pg_db, history.track_ids[0], "2026-04-02T05:30:00+00:00")
    recompute_user_listening_aggregates(1)

    with read_scope() as session:
        hourly = session.execute(
            text("SELECT day::text, hour FROM user_hourly_listening WHERE user_id = 1")
        ).all()
    assert [tuple(row) for row in hourly] == [("2026-04-01", 22)]


def test_dst_change_keeps_local_days(pg_db):
    _set_timezone("Europe/Madrid")
    history = seed_listening_history(events=1, days=1)
    with transaction_scope() as session:
        session.execute(text("DELETE FROM user_play_events WHERE user_id = 1"))
    _play(pg_db, history.track_ids[0], "2026-03-28T23:30:00+00:00")
    _play(pg_db, history.track_ids[0], "2026-10-24T22:30:00+00:00", n=1)
    recompute_user_listening_aggregates(1)

    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT day::text, hour FROM user_hourly_listening WHERE user_id = 1 ORDER BY day"
            )
        ).all()
    assert [tuple(row) for row in rows] == [("2026-03-29", 0), ("2026-10-25", 0)]


def test_changing_the_timezone_triggers_a_rebuild(pg_db):
    seed_listening_history(events=50, days=10)
    assert refresh_user_listening_aggregates(1)["mode"] == "rebuild"
    assert refresh_user_listening_aggregates(1)["mode"] == "incremental"

    _set_timezone("Asia/Tokyo")

    result = refresh_user_listening_aggregates(1)
    assert result == {
        "mode": "rebuild",
        "timezone": "Asia/Tokyo",
        "days": None,
        "keys": None,
        "full": True,
    }


def test_refresh_reports_rebuilt_days_and_keys(pg_db):
    _set_timezone("UTC")
    history = seed_listening_history(events=200, days=30)
    recompute_user_listening_aggregates(1)
    _play(pg_db, history.track_ids[3], "2026-10-06T21:40:00+00:00")

    result = refresh_user_listening_aggregates(1)

    with read_scope() as session:
        touched = session.execute(
            text(
                "SELECT DISTINCT entity_key, artist, album FROM user_track_daily "
                "WHERE user_id = 1 AND day = '2026-10-06'"
            )
        ).all()
    assert result["full"] is False
    assert result["days"] == ["2026-10-06"]
    assert result["keys"] == {
        "track": sorted({row.entity_key for row in touched}),
        "artist": sorted({row.artist for row in touched}),
        "album": sorted({f"{row.artist}||{row.album}" for row in touched}),
    }

    idle = refresh_user_listening_aggregates(1)
    assert (idle["days"], idle["keys"], idle["full"]) == ([], {}, False)


def test_sessions_split_on_thirty_minute_gaps(pg_db):
    history = seed_listening_history(events=1, days=1)
    with transaction_scope() as session:
        session.execute(text("DELETE FROM user_play_events WHERE user_id = 1"))
    track = history.track_ids[0]
    for n, ended_at in enumerate(
        [
            "2026-05-01T10:00:00+00:00",
            "2026-05-01T10:13:00+00:00",
            "2026-05-01T10:35:00+00:00",
            "2026-05-01T12:00:00+00:00",
        ]
    ):
        _play(pg_db, track, ended_at, seconds=180, n=n)
    recompute_user_listening_aggregates(1)

    with read_scope() as session:
        sessions = session.execute(
            text(
                "SELECT track_count FROM user_listening_sessions WHERE user_id = 1 ORDER BY started_at"
            )
        ).scalars()
        assert list(sessions) == [3, 1]


def test_first_plays_track_discovery_days(pg_db):
    _set_timezone("UTC")
    history = seed_listening_history(events=1, days=1)
    with transaction_scope() as session:
        session.execute(text("DELETE FROM user_play_events WHERE user_id = 1"))
    _play(pg_db, history.track_ids[0], "2026-02-03T12:00:00+00:00")
    _play(pg_db, history.track_ids[0], "2026-01-03T12:00:00+00:00", n=1)
    recompute_user_listening_aggregates(1)

    with read_scope() as session:
        first_day = session.execute(
            text(
                "SELECT first_day::text FROM user_entity_firsts "
                "WHERE user_id = 1 AND entity_type = 'artist'"
            )
        ).scalar_one()
    assert first_day == "2026-01-03"


def test_concurrent_first_builds_for_one_user_do_not_collide(pg_db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from crate.db.repositories.user_library_aggregate_runner import (
        ensure_user_listening_aggregates,
    )

    seed_listening_history(events=600, days=90)
    workers = 4
    barrier = Barrier(workers)

    def _ensure() -> None:
        barrier.wait()
        ensure_user_listening_aggregates(1)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in [pool.submit(_ensure) for _ in range(workers)]:
            future.result()

    built = _snapshot()
    recompute_user_listening_aggregates(1)
    assert _snapshot() == built


def test_refresh_survives_tracks_removed_from_the_library(pg_db):
    history = seed_listening_history(events=300, days=60)
    recompute_user_listening_aggregates(1)
    removed = history.track_ids[0]

    with transaction_scope() as session:
        session.execute(
            text("DELETE FROM library_tracks WHERE id = :id"), {"id": removed}
        )
    _play(pg_db, history.track_ids[1], "2026-10-06T21:40:00+00:00")

    refresh_user_listening_aggregates(1)

    with read_scope() as session:
        stale = session.execute(
            text("SELECT count(*) FROM user_track_stats WHERE track_id = :id"),
            {"id": removed},
        ).scalar_one()
    assert stale == 0


_METRICS = (
    "play_count",
    "complete_play_count",
    "minutes_listened",
    "first_played_at",
    "last_played_at",
)


def _artist_ids(*names: str) -> list[int]:
    with read_scope() as session:
        ids = dict(
            session.execute(
                text("SELECT name, id FROM library_artists WHERE name = ANY(:names)"),
                {"names": list(names)},
            ).all()
        )
    return [ids[name] for name in names]


def _artist_track(artist: str, offset: int = 0) -> int:
    with read_scope() as session:
        return session.execute(
            text(
                "SELECT id FROM library_tracks WHERE artist = :artist "
                "ORDER BY id OFFSET :offset LIMIT 1"
            ),
            {"artist": artist, "offset": offset},
        ).scalar_one()


def _recent(days_ago: int) -> str:
    from datetime import datetime, timedelta, timezone

    moment = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return moment.replace(microsecond=0).isoformat()


def _facet_rows(kind: str) -> dict[tuple[str, str], tuple]:
    with read_scope() as session:
        rows = session.execute(
            text(f"""
                SELECT entity.slug, stats.stat_window, stats.play_count,
                       stats.complete_play_count, stats.minutes_listened,
                       stats.first_played_at, stats.last_played_at, stats.artist_count
                FROM user_{kind}_stats stats
                JOIN {kind}s entity ON entity.id = stats.{kind}_id
                WHERE stats.user_id = 1
            """)
        ).all()
    return {
        (row[0], row[1]): (row[2], row[3], round(row[4], 6), row[5], row[6], row[7])
        for row in rows
    }


def _expected(members: dict[str, list[str]]) -> dict[tuple[str, str], tuple]:
    """Oracle: each window's artist stats summed over the entity's distinct members."""
    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    f"SELECT stat_window, artist_name, {', '.join(_METRICS)} "
                    "FROM user_artist_stats WHERE user_id = 1"
                )
            )
            .mappings()
            .all()
        )
    expected = {}
    for slug, names in members.items():
        for window in sorted({row["stat_window"] for row in rows}):
            heard = [
                row
                for row in rows
                if row["stat_window"] == window and row["artist_name"] in set(names)
            ]
            if not heard:
                continue
            expected[(slug, window)] = (
                sum(row["play_count"] for row in heard),
                sum(row["complete_play_count"] for row in heard),
                round(sum(row["minutes_listened"] for row in heard), 6),
                min(row["first_played_at"] for row in heard),
                max(row["last_played_at"] for row in heard),
                len(heard),
            )
    return expected


def test_scene_rollup_counts_plays_and_distinct_artists_per_window(pg_db):
    from crate.db.repositories.entities import assign_artist, create_entity

    _set_timezone("UTC")
    seed_listening_history(events=400, days=400)
    # Dredg's plays carry a name that is not in library_artists: the name
    # bridge drops them, so Dredg is a member nobody has heard.
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE user_play_events SET artist = 'Dredg Live' WHERE artist = 'Dredg'"
            )
        )
    _play(pg_db, _artist_track("Converge"), _recent(1))
    converge, birds, dredg = _artist_ids("Converge", "Birds In Row", "Dredg")
    create_entity("scene", {"name": "Scene One", "kind": "collective"}, source="manual")
    create_entity("scene", {"name": "Scene Two", "kind": "collective"}, source="manual")
    for artist in (converge, birds, dredg):
        assign_artist("scene", artist, "scene-one", source="manual")
    assign_artist("scene", converge, "scene-two", source="manual")

    recompute_user_listening_aggregates(1)

    rows = _facet_rows("scene")
    assert rows == _expected(
        {
            "scene-one": ["Converge", "Birds In Row", "Dredg"],
            "scene-two": ["Converge"],
        }
    )
    assert rows[("scene-one", "all_time")][5] == 2
    assert rows[("scene-two", "all_time")][5] == 1
    assert rows[("scene-one", "7d")][0] == rows[("scene-two", "7d")][0] == 1
    assert {window for _slug, window in rows} >= {"7d", "90d", "365d", "all_time"}


def test_label_rollup_uses_the_label_view_branches(pg_db):
    from crate.db.repositories.entities import assign_artist, create_entity

    _set_timezone("UTC")
    seed_listening_history(events=400, days=400)
    converge, birds, curse = _artist_ids("Converge", "Birds In Row", "Black Curse")
    create_entity("label", {"name": "Three Ways"}, source="manual")
    # Converge is a member three times (stored, tag, catalog); each other
    # artist arrives through one branch only.
    assign_artist("label", converge, "three-ways", source="manual")
    hybrid_tag("three-ways-tag", label="three-ways")
    tag_artists("three-ways-tag", [converge, birds])
    catalog_label(converge, "three-ways", FACET_MBID)
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO library_artist_catalog_facets
                    (artist_id, dimension, slug, name, confidence, active,
                     catalog_version, label_mbid)
                VALUES (:artist, 'label', 'three-ways', 'Three Ways', 'high', true,
                        'fixture', :mbid)
            """),
            {"artist": curse, "mbid": FACET_MBID},
        )

    recompute_user_listening_aggregates(1)

    rows = _facet_rows("label")
    assert rows == _expected(
        {"three-ways": ["Converge", "Birds In Row", "Black Curse"]}
    )
    assert rows[("three-ways", "all_time")][5] == 3


def test_rollup_rows_vanish_when_the_entity_is_deleted(pg_db):
    from crate.db.repositories.entities import (
        assign_artist,
        create_entity,
        delete_entity,
        unassign_artist,
    )

    seed_listening_history(events=200, days=200)
    (converge,) = _artist_ids("Converge")
    create_entity(
        "scene", {"name": "Gone Scene", "kind": "collective"}, source="manual"
    )
    create_entity("label", {"name": "Gone Label"}, source="manual")
    assign_artist("scene", converge, "gone-scene", source="manual")
    assign_artist("label", converge, "gone-label", source="manual")
    recompute_user_listening_aggregates(1)
    assert _facet_rows("scene") and _facet_rows("label")

    for kind, slug in (("scene", "gone-scene"), ("label", "gone-label")):
        unassign_artist(kind, converge, slug)
        delete_entity(kind, slug)

    with read_scope() as session:
        left = session.execute(
            text(
                "SELECT (SELECT count(*) FROM user_scene_stats) "
                "+ (SELECT count(*) FROM user_label_stats)"
            )
        ).scalar_one()
    assert left == 0


def test_removed_track_updates_the_facet_rollups(pg_db):
    _set_timezone("UTC")
    seed_listening_history(events=300, days=120)
    seed_stats_facets()
    recompute_user_listening_aggregates(1)
    before = _facet_rows("scene")[("boston-hardcore", "all_time")]

    with transaction_scope() as session:
        session.execute(
            text("DELETE FROM library_tracks WHERE id = :id"),
            {"id": _artist_track("Converge")},
        )
    _play(pg_db, _artist_track("Converge"), _recent(2))

    assert refresh_user_listening_aggregates(1)["mode"] == "incremental"
    incremental = _facet_snapshot()
    after = _facet_rows("scene")
    # The removed track's plays keep counting: the artist name is the bridge.
    assert after[("boston-hardcore", "all_time")][0] == before[0] + 1
    assert after[("boston-hardcore", "7d")][0] == 1

    recompute_user_listening_aggregates(1)
    assert _facet_snapshot() == incremental


def _facet_snapshot() -> dict:
    # Only the facet rollups and their source: a full rebuild re-resolves the
    # genre of a removed track's old plays, which the incremental path keeps.
    snapshot = _snapshot()
    return {
        table: snapshot[table]
        for table in ("user_artist_stats", "user_scene_stats", "user_label_stats")
    }


def test_rebuilding_one_user_twice_in_one_transaction_keeps_the_rollups(pg_db):
    from crate.db.repositories.user_library_aggregate_runner import (
        recompute_users_listening_aggregates_in_session,
    )

    seed_listening_history(events=200, days=200)
    seed_stats_facets()
    recompute_user_listening_aggregates(1)
    built = _snapshot()

    with transaction_scope() as session:
        recompute_users_listening_aggregates_in_session(session, [1, 1])

    assert _snapshot() == built


def _facet_marker(user_id: int = 1) -> int | None:
    with read_scope() as session:
        return session.execute(
            text(
                "SELECT facet_stats_version FROM user_listening_projection_state "
                "WHERE user_id = :u"
            ),
            {"u": user_id},
        ).scalar_one_or_none()


def _clear_facet_marker(user_id: int = 1) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE user_listening_projection_state "
                "SET facet_stats_version = 0 WHERE user_id = :u"
            ),
            {"u": user_id},
        )


def _pending(user_id: int = 1) -> bool:
    from crate.db.jobs.user_listening_projections import (
        user_listening_projections_pending,
    )

    with read_scope() as session:
        return user_listening_projections_pending(session, user_id)


def test_user_without_facet_marker_is_pending(pg_db):
    from crate.db.jobs.user_listening_projections import FACET_STATS_VERSION

    seed_listening_history(events=50, days=30)
    recompute_user_listening_aggregates(1)
    assert _facet_marker() == FACET_STATS_VERSION
    assert not _pending()

    # A user built before migration 185 has a state row at the column default.
    _clear_facet_marker()

    assert _pending()


def test_refresh_sets_the_marker_and_clears_pending(pg_db):
    from crate.db.jobs.user_listening_projections import FACET_STATS_VERSION

    seed_listening_history(events=50, days=30)
    recompute_user_listening_aggregates(1)
    _clear_facet_marker()
    assert _pending()

    assert refresh_user_listening_aggregates(1)["mode"] == "incremental"

    assert _facet_marker() == FACET_STATS_VERSION
    assert not _pending()


def test_a_failed_refresh_leaves_the_marker_unchanged(pg_db, monkeypatch):
    seed_listening_history(events=50, days=30)
    recompute_user_listening_aggregates(1)
    _clear_facet_marker()

    def broken(session, user_id):
        raise RuntimeError("rollup failed")

    monkeypatch.setattr(
        "crate.db.jobs.user_listening_projections._rebuild_facet_stats", broken
    )
    with pytest.raises(RuntimeError, match="rollup failed"):
        refresh_user_listening_aggregates(1)

    # The transaction rolled back, so the user is still pending a backfill.
    assert _facet_marker() == 0
    assert _pending()


def test_a_user_with_plays_and_no_state_is_built_at_the_current_version(pg_db):
    from crate.db.jobs.user_listening_projections import FACET_STATS_VERSION

    seed_listening_history(events=50, days=30)
    seed_stats_facets()
    with transaction_scope() as session:
        session.execute(
            text("DELETE FROM user_listening_projection_state WHERE user_id = 1")
        )
    assert _facet_marker() is None

    # The sweep queues such a user (it has raw plays); any refresh builds it.
    assert _pending()
    refresh_user_listening_aggregates(1)

    assert _facet_marker() == FACET_STATS_VERSION
    assert not _pending()


# Facet-only fast path: the backfill and membership edits rebuild just the
# scene/label rollups when nothing else about the user is stale.


def _fast_refresh(user_id: int = 1) -> dict:
    from crate.db.repositories.user_library_aggregate_runner import (
        refresh_user_listening_or_facets,
    )

    return refresh_user_listening_or_facets(user_id)


def _forbid_full_refresh(monkeypatch) -> None:
    def forbidden(*args, **kwargs):
        raise AssertionError("the facet-only path must not rebuild other tables")

    for name in ("_rebuild_days", "_rebuild_sessions", "_rebuild_window_stats"):
        monkeypatch.setattr(
            f"crate.db.jobs.user_listening_projections.{name}", forbidden
        )


def test_facet_only_rebuild_matches_a_full_rebuild(pg_db, monkeypatch):
    from crate.db.jobs.user_listening_projections import FACET_STATS_VERSION
    from crate.db.repositories.entities import assign_artist

    _set_timezone("Europe/Madrid")
    seed_listening_history(events=400, days=120)
    seed_stats_facets()
    recompute_user_listening_aggregates(1)
    before = _snapshot()
    # A membership edit after the last build: the marker drops to 0.
    (birds,) = _artist_ids("Birds In Row")
    assign_artist("scene", birds, "boston-hardcore", source="manual")
    assert _facet_marker() == 0

    with monkeypatch.context() as patched:
        _forbid_full_refresh(patched)
        result = _fast_refresh()

    assert result["mode"] == "facets"
    assert _facet_marker() == FACET_STATS_VERSION
    fast = _snapshot()
    # Nothing but the two rollups changed.
    for table in _TABLES:
        if table not in ("user_scene_stats", "user_label_stats"):
            assert fast[table] == before[table], table
    assert fast["user_scene_stats"] != before["user_scene_stats"]

    recompute_user_listening_aggregates(1)
    assert _snapshot() == fast


def test_facet_only_rebuild_sets_the_marker_for_a_legacy_user(pg_db, monkeypatch):
    from crate.db.jobs.user_listening_projections import FACET_STATS_VERSION

    seed_listening_history(events=100, days=60)
    seed_stats_facets()
    recompute_user_listening_aggregates(1)
    built = _snapshot()
    # Built before migration 185: no rollup rows, marker at the default.
    with transaction_scope() as session:
        session.execute(text("DELETE FROM user_scene_stats"))
        session.execute(text("DELETE FROM user_label_stats"))
    _clear_facet_marker()

    with monkeypatch.context() as patched:
        _forbid_full_refresh(patched)
        assert _fast_refresh()["mode"] == "facets"

    assert _snapshot() == built
    assert _facet_marker() == FACET_STATS_VERSION
    assert not _pending()


def test_dirty_days_take_the_full_refresh(pg_db):
    _set_timezone("UTC")
    history = seed_listening_history(events=100, days=60)
    recompute_user_listening_aggregates(1)
    _clear_facet_marker()
    _play(pg_db, history.track_ids[0], _recent(1))

    assert _fast_refresh()["mode"] == "incremental"
    assert not _pending()


def test_a_timezone_change_takes_the_full_rebuild(pg_db):
    _set_timezone("UTC")
    seed_listening_history(events=100, days=60)
    recompute_user_listening_aggregates(1)
    _clear_facet_marker()
    _set_timezone("Europe/Madrid")

    assert _fast_refresh()["mode"] == "rebuild"
    assert not _pending()


def test_no_state_row_takes_the_full_rebuild(pg_db):
    seed_listening_history(events=100, days=60)
    assert _facet_marker() is None

    assert _fast_refresh()["mode"] == "rebuild"
    assert not _pending()


def test_a_current_marker_takes_the_full_refresh(pg_db):
    # Not pending for the marker: a refresh with no dirty day still rolls the
    # day windows forward, which the facet-only path does not do.
    seed_listening_history(events=100, days=60)
    recompute_user_listening_aggregates(1)

    assert _fast_refresh()["mode"] == "incremental"


def test_the_refresh_task_takes_the_facet_path_and_announces_once(pg_db, monkeypatch):
    from crate.worker_handlers.analysis import _handle_refresh_user_listening_stats

    seed_listening_history(events=100, days=60)
    seed_stats_facets()
    recompute_user_listening_aggregates(1)
    _clear_facet_marker()
    calls: list = []
    monkeypatch.setattr(
        "crate.db.domain_events.append_domain_event",
        lambda event_type, payload, **kwargs: calls.append((event_type, payload)),
    )
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_invalidation",
        lambda *scopes: calls.append(("broadcast", scopes)),
    )
    monkeypatch.setattr(
        "crate.worker_handlers.analysis.emit_progress", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "crate.worker_handlers.analysis.emit_task_event", lambda *a, **k: None
    )
    _forbid_full_refresh(monkeypatch)

    result = _handle_refresh_user_listening_stats("task", {"user_id": 1}, {})

    assert result == {"ok": True, "user_id": 1}
    # One domain event; the downstream snapshot tasks broadcast ``history``
    # themselves, so the handler adds no invalidation of its own.
    assert calls == [("user.listening_aggregates.updated", {"user_id": 1})]
    assert not _pending()


def test_ensure_takes_the_facet_path_when_only_the_marker_is_stale(pg_db, monkeypatch):
    from crate.db.repositories.user_library_aggregate_runner import (
        ensure_user_listening_aggregates,
    )

    seed_listening_history(events=100, days=60)
    seed_stats_facets()
    recompute_user_listening_aggregates(1)
    built = _snapshot()
    _clear_facet_marker()
    _forbid_full_refresh(monkeypatch)

    # The stats dashboard snapshot task calls ensure_ before building.
    assert ensure_user_listening_aggregates(1)["mode"] == "facets"
    assert _snapshot() == built
    assert ensure_user_listening_aggregates(1) is None
