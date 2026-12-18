"""Per-user facet summary and heard/new artist lists over the real rollups."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from crate.db.queries.entities import list_entity_members
from crate.db.queries.genres_library_detail import get_genre_detail
from crate.db.queries.user_facet_summary import (
    get_user_facet_summary,
    list_user_facet_artists,
)
from crate.db.repositories.entities import (
    add_alias,
    assign_artist,
    create_entity,
    unassign_artist,
)
from crate.db.repositories.genres_assignments import set_artist_genres
from crate.db.repositories.user_library_aggregate_runner import (
    refresh_user_listening_aggregates,
)
from crate.db.repositories.user_library_playback_writes import record_play_event
from crate.db.tx import read_scope, transaction_scope
from tests.conftest import PG_AVAILABLE
from tests.stats_history import seed_stats_library

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

_SUMMARY_KEYS = {
    "kind",
    "slug",
    "window",
    "plays",
    "heard_artists",
    "total_artists",
    "new_artists",
    "last_played_at",
}


def _create_user(email: str) -> int:
    with transaction_scope() as session:
        return int(
            session.execute(
                text(
                    """
                    INSERT INTO users (email, name, password_hash, created_at, timezone)
                    VALUES (:email, 'Facet listener', 'test-hash', NOW(), 'UTC')
                    RETURNING id
                    """
                ),
                {"email": email},
            ).scalar_one()
        )


def _library() -> dict[str, int]:
    seed_stats_library()
    with transaction_scope() as session:
        session.execute(text("UPDATE users SET timezone = 'UTC'"))
    with read_scope() as session:
        rows = session.execute(text("SELECT name, id FROM library_artists")).all()
    return {row.name: int(row.id) for row in rows}


def _moment(days_ago: int, minutes: int = 0) -> datetime:
    moment = datetime.now(timezone.utc) - timedelta(days=days_ago, minutes=minutes)
    return moment.replace(microsecond=0)


def _play(user_id: int, artist: str, days_ago: int, n: int = 0) -> datetime:
    with read_scope() as session:
        track = (
            session.execute(
                text(
                    "SELECT id, title, album FROM library_tracks WHERE artist = :artist "
                    "ORDER BY id LIMIT 1"
                ),
                {"artist": artist},
            )
            .mappings()
            .one()
        )
    ended = _moment(days_ago, minutes=n)
    record_play_event(
        user_id,
        client_event_id=f"facet-{user_id}-{artist}-{days_ago}-{n}",
        track_id=track["id"],
        title=track["title"],
        artist=artist,
        album=track["album"],
        started_at=(ended - timedelta(seconds=200)).isoformat(),
        ended_at=ended.isoformat(),
        played_seconds=200.0,
        track_duration_seconds=200.0,
        completion_ratio=1.0,
        was_skipped=False,
        was_completed=True,
        play_source_type="album",
        device_type="web",
        app_platform="listen-web",
    )
    return ended


def _scene(name: str, ids: dict[str, int], members: list[str]) -> str:
    entity = create_entity(
        "scene", {"name": name, "kind": "collective"}, source="manual"
    )
    for artist in members:
        assign_artist("scene", ids[artist], entity["slug"], source="manual")
    return entity["slug"]


def _label(name: str, ids: dict[str, int], members: list[str]) -> str:
    entity = create_entity("label", {"name": name}, source="manual")
    for artist in members:
        assign_artist("label", ids[artist], entity["slug"], source="manual")
    return entity["slug"]


def _members(kind: str, slug: str) -> list[dict]:
    return list_entity_members(kind, slug, limit=500)


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def test_summary_of_an_unplayed_scene_is_zero_with_total(pg_db):
    ids = _library()
    slug = _scene("Quiet Scene", ids, ["Converge", "Dredg", "High Vis"])
    refresh_user_listening_aggregates(1)

    summary = get_user_facet_summary(1, "scene", slug)

    assert summary == {
        "kind": "scene",
        "slug": slug,
        "window": "90d",
        "plays": 0,
        "heard_artists": 0,
        "total_artists": 3,
        "new_artists": 3,
        "last_played_at": None,
    }


def test_summary_counts_heard_new_and_plays_for_a_scene(pg_db):
    ids = _library()
    slug = _scene(
        "Boston Hardcore", ids, ["Converge", "High Vis", "Birds In Row", "Dredg"]
    )
    _play(1, "Converge", 10)
    latest = _play(1, "Converge", 2)
    # Heard all time, but not in the last 90 days.
    _play(1, "High Vis", 200)
    # Not a member: never counted.
    _play(1, "Black Curse", 1)
    refresh_user_listening_aggregates(1)

    summary = get_user_facet_summary(1, "scene", slug)

    assert set(summary) == _SUMMARY_KEYS
    assert summary["kind"] == "scene"
    assert summary["slug"] == slug
    assert summary["window"] == "90d"
    assert summary["plays"] == 2
    assert summary["heard_artists"] == 1
    assert summary["total_artists"] == 4
    assert summary["new_artists"] == 2
    assert isinstance(summary["last_played_at"], str)
    assert _parse(summary["last_played_at"]) == latest


def test_alias_slug_resolves_to_the_canonical_scene(pg_db):
    ids = _library()
    slug = _scene("Boston Hardcore", ids, ["Converge", "High Vis"])
    add_alias("scene", slug, "Beantown HC")
    _play(1, "Converge", 3)
    refresh_user_listening_aggregates(1)

    summary = get_user_facet_summary(1, "scene", "beantown-hc")
    heard = list_user_facet_artists(1, "scene", "beantown-hc", "heard")

    assert summary["slug"] == slug
    assert summary["total_artists"] == 2
    assert summary["heard_artists"] == 1
    assert [artist["name"] for artist in heard] == ["Converge"]


def test_label_summary_matches_label_members(pg_db):
    ids = _library()
    slug = _label("Deathwish", ids, ["Converge", "Birds In Row", "Alcala Norte"])
    _play(1, "Birds In Row", 5)
    _play(1, "Birds In Row", 4)
    _play(1, "Alcala Norte", 150)
    refresh_user_listening_aggregates(1)

    summary = get_user_facet_summary(1, "label", slug)
    members = _members("label", slug)

    assert summary["kind"] == "label"
    assert summary["total_artists"] == len(members) == 3
    assert summary["plays"] == 2
    assert summary["heard_artists"] == 1
    assert summary["new_artists"] == 1
    heard = list_user_facet_artists(1, "label", slug, "heard")
    new = list_user_facet_artists(1, "label", slug, "new")
    assert len(heard) + len(new) == summary["total_artists"]
    assert [artist["name"] for artist in new] == ["Converge"]


def test_genre_summary_joins_members_with_artist_stats(pg_db):
    _library()
    set_artist_genres("Converge", [("facetcore", 1.0, "test")])
    set_artist_genres("Birds In Row", [("facetcore", 0.8, "test")])
    set_artist_genres("High Vis", [("facetcore", 0.75, "test")])
    # Below the genre page's artist cutoff: not a member, plays never count.
    set_artist_genres("Dredg", [("facetcore", 0.5, "test")])
    _play(1, "Converge", 6)
    _play(1, "Converge", 3, n=1)
    latest = _play(1, "Converge", 1, n=2)
    _play(1, "High Vis", 300)
    _play(1, "Dredg", 1)
    refresh_user_listening_aggregates(1)

    summary = get_user_facet_summary(1, "genre", "facetcore")

    assert summary == {
        "kind": "genre",
        "slug": "facetcore",
        "window": "90d",
        "plays": 3,
        "heard_artists": 1,
        "total_artists": 3,
        "new_artists": 1,
        "last_played_at": summary["last_played_at"],
    }
    assert _parse(summary["last_played_at"]) == latest
    detail = get_genre_detail("facetcore", include_global_entities=False)
    assert summary["total_artists"] == len(detail["artists"])


def test_genre_canonical_slug_resolves_like_the_genre_page(pg_db):
    _library()
    set_artist_genres("Converge", [("facet raw", 1.0, "test")])
    set_artist_genres("Birds In Row", [("facet raw", 0.9, "test")])
    with transaction_scope() as session:
        node_id = session.execute(
            text(
                "INSERT INTO genre_taxonomy_nodes (slug, name) "
                "VALUES ('facet-node', 'Facet Node') RETURNING id"
            )
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO genre_taxonomy_aliases (alias_slug, alias_name, genre_id, origin) "
                "VALUES ('facet-raw', 'facet raw', :node, 'manual')"
            ),
            {"node": node_id},
        )
    _play(1, "Birds In Row", 2)
    refresh_user_listening_aggregates(1)

    summary = get_user_facet_summary(1, "genre", "facet-node")
    heard = list_user_facet_artists(1, "genre", "facet-node", "heard")

    assert summary["slug"] == "facet-raw"
    assert summary["total_artists"] == 2
    assert summary["heard_artists"] == 1
    assert [artist["artist_name"] for artist in heard] == ["Birds In Row"]


def test_genre_artist_filters_use_the_genre_page_shape_and_order(pg_db):
    _library()
    for name, weight in (
        ("Converge", 1.0),
        ("Birds In Row", 0.95),
        ("High Vis", 0.8),
        ("Alcala Norte", 0.72),
    ):
        set_artist_genres(name, [("shapecore", weight, "test")])
    _play(1, "High Vis", 4)
    _play(1, "Converge", 200)
    refresh_user_listening_aggregates(1)

    page_artists = get_genre_detail("shapecore", include_global_entities=False)[
        "artists"
    ]
    heard = list_user_facet_artists(1, "genre", "shapecore", "heard")
    new = list_user_facet_artists(1, "genre", "shapecore", "new")

    heard_names = {"High Vis", "Converge"}
    assert heard == [a for a in page_artists if a["artist_name"] in heard_names]
    assert new == [a for a in page_artists if a["artist_name"] not in heard_names]
    assert list_user_facet_artists(1, "genre", "shapecore", "new", limit=1) == new[:1]


def test_unknown_facet_returns_none(pg_db):
    _library()
    for kind in ("scene", "label", "genre"):
        assert get_user_facet_summary(1, kind, "no-such-facet") is None
        assert list_user_facet_artists(1, kind, "no-such-facet", "heard") is None
        assert list_user_facet_artists(1, kind, "no-such-facet", "new") is None


def test_heard_filter_lists_only_played_members_in_member_order(pg_db):
    ids = _library()
    members = ["Converge", "High Vis", "Birds In Row", "Dredg", "Alcala Norte"]
    slug = _scene("Order Scene", ids, members)
    _play(1, "Dredg", 5)
    _play(1, "Converge", 120)
    _play(1, "Alcala Norte", 1)
    refresh_user_listening_aggregates(1)

    heard = list_user_facet_artists(1, "scene", slug, "heard")

    heard_names = {"Dredg", "Converge", "Alcala Norte"}
    expected = [m for m in _members("scene", slug) if m["name"] in heard_names]
    assert heard == expected
    assert list_user_facet_artists(1, "scene", slug, "heard", limit=2) == expected[:2]


def test_new_filter_excludes_played_members(pg_db):
    ids = _library()
    members = ["Converge", "High Vis", "Birds In Row", "Dredg"]
    slug = _label("Relapse", ids, members)
    _play(1, "High Vis", 30)
    _play(1, "Dredg", 365)
    refresh_user_listening_aggregates(1)

    new = list_user_facet_artists(1, "label", slug, "new")

    expected = [
        m for m in _members("label", slug) if m["name"] not in {"High Vis", "Dredg"}
    ]
    assert new == expected
    assert {m["name"] for m in new} == {"Converge", "Birds In Row"}


def test_summary_is_scoped_to_the_user(pg_db):
    ids = _library()
    other = _create_user("facet-other@test.local")
    scene = _scene("Shared Scene", ids, ["Converge", "High Vis", "Dredg"])
    label = _label("Shared Label", ids, ["Converge", "High Vis"])
    set_artist_genres("Converge", [("sharedcore", 1.0, "test")])
    set_artist_genres("High Vis", [("sharedcore", 0.9, "test")])
    for artist in ("Converge", "High Vis", "Dredg"):
        _play(other, artist, 3)
    _play(1, "Birds In Row", 2)
    refresh_user_listening_aggregates(other)
    refresh_user_listening_aggregates(1)

    for kind, slug, total in (
        ("scene", scene, 3),
        ("label", label, 2),
        ("genre", "sharedcore", 2),
    ):
        mine = get_user_facet_summary(1, kind, slug)
        assert mine["plays"] == 0
        assert mine["heard_artists"] == 0
        assert mine["new_artists"] == total
        assert mine["last_played_at"] is None
        assert list_user_facet_artists(1, kind, slug, "heard") == []
        assert len(list_user_facet_artists(1, kind, slug, "new")) == total
        theirs = get_user_facet_summary(other, kind, slug)
        assert theirs["heard_artists"] == total
        assert theirs["new_artists"] == 0


def test_new_plus_heard_never_exceeds_total(pg_db):
    ids = _library()
    slug = _scene("Stale Scene", ids, ["Converge", "High Vis", "Dredg"])
    for artist in ("Converge", "High Vis", "Dredg"):
        _play(1, artist, 4)
    refresh_user_listening_aggregates(1)
    # Membership changes after the last refresh: the rollup still counts three
    # heard artists while the scene now has one member.
    unassign_artist("scene", ids["High Vis"], slug)
    unassign_artist("scene", ids["Dredg"], slug)
    with read_scope() as session:
        stale = session.execute(
            text(
                "SELECT artist_count FROM user_scene_stats stats "
                "JOIN scenes scene ON scene.id = stats.scene_id "
                "WHERE stats.user_id = 1 AND scene.slug = :slug "
                "AND stats.stat_window = '90d'"
            ),
            {"slug": slug},
        ).scalar_one()
    assert stale == 3

    summary = get_user_facet_summary(1, "scene", slug)

    assert summary["total_artists"] == 1
    assert summary["heard_artists"] == 1
    assert summary["new_artists"] == 0
    assert summary["heard_artists"] + summary["new_artists"] <= summary["total_artists"]


def _age_recent_rows(table: str, days: int = 120) -> None:
    """A user who stopped playing: the 90d rows keep their last refresh."""
    with transaction_scope() as session:
        session.execute(
            text(
                f"UPDATE {table} SET last_played_at = NOW() - make_interval(days => :days) "
                "WHERE stat_window = '90d'"
            ),
            {"days": days},
        )


def test_a_scene_summary_ignores_a_90d_row_that_aged_out(pg_db):
    ids = _library()
    slug = _scene("Boston Hardcore", ids, ["Converge", "High Vis", "Dredg"])
    _play(1, "Converge", 10)
    _play(1, "High Vis", 11)
    refresh_user_listening_aggregates(1)
    assert get_user_facet_summary(1, "scene", slug)["plays"] == 2

    # No refresh runs for a user who stopped playing, so the rolling row freezes.
    _age_recent_rows("user_scene_stats")

    summary = get_user_facet_summary(1, "scene", slug)
    assert summary["plays"] == 0
    assert summary["heard_artists"] == 0
    assert summary["last_played_at"] is None
    # All time is not a rolling window: the artists are still heard.
    assert summary["new_artists"] == 1
    assert summary["total_artists"] == 3


def test_a_label_summary_ignores_a_90d_row_that_aged_out(pg_db):
    ids = _library()
    slug = _label("Deathwish", ids, ["Converge", "Birds In Row"])
    _play(1, "Converge", 10)
    refresh_user_listening_aggregates(1)
    _age_recent_rows("user_label_stats")

    summary = get_user_facet_summary(1, "label", slug)

    assert (summary["plays"], summary["heard_artists"]) == (0, 0)
    assert summary["last_played_at"] is None
    assert summary["new_artists"] == 1


def test_a_genre_summary_ignores_a_90d_artist_row_that_aged_out(pg_db):
    _library()
    set_artist_genres("Converge", [("facetcore", 1.0, "test")])
    set_artist_genres("High Vis", [("facetcore", 0.75, "test")])
    _play(1, "Converge", 10)
    refresh_user_listening_aggregates(1)
    assert get_user_facet_summary(1, "genre", "facetcore")["plays"] == 1
    _age_recent_rows("user_artist_stats")

    summary = get_user_facet_summary(1, "genre", "facetcore")

    assert (summary["plays"], summary["heard_artists"]) == (0, 0)
    assert summary["last_played_at"] is None
    assert summary["new_artists"] == 1


def test_a_90d_row_without_a_last_play_is_not_treated_as_expired(pg_db):
    ids = _library()
    slug = _scene("Boston Hardcore", ids, ["Converge", "High Vis"])
    _play(1, "Converge", 10)
    refresh_user_listening_aggregates(1)
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE user_scene_stats SET last_played_at = NULL "
                "WHERE stat_window = '90d'"
            )
        )

    summary = get_user_facet_summary(1, "scene", slug)

    # Same as Home's reader: only a known old last play expires a row.
    assert (summary["plays"], summary["heard_artists"]) == (1, 1)
    assert summary["last_played_at"] is None
