"""Catalogue-wide discovery feeders hide lease-invalid peers (FED4b final review).

I2: the Home/Explore feeders in ``global_user_library`` scan the whole
canonical catalogue, so they are discovery (G7), not user references.
I3: the library genre detail merges remote-only entities found through
source genre payloads.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE
from tests.test_global_catalog_visibility import (
    _album,
    _artist,
    _browse_world,
    _canon_track,
    _cursor,
    _regrant,
    _src,
)

pg = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


@pytest.fixture(autouse=True)
def _fresh_hidden_cache():
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    clear_hidden_peer_cache()
    yield
    clear_hidden_peer_cache()


def _captured(call) -> list[str]:
    from sqlalchemy import event

    from crate.db.engine import get_engine

    statements: list[str] = []

    def capture(_conn, _cursor_, statement, *_args):
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    return [s for s in statements if "global_catalog" in s]


# ── I2: discovery feeders ─────────────────────────────────────────────


def _feeders():
    from crate.db.repositories.global_user_library import (
        list_global_collection_albums,
        list_global_collection_artists,
        list_recent_global_collection_artists,
    )

    return {
        "artists": lambda: list_global_collection_artists(2000),
        "recent_artists": lambda: list_recent_global_collection_artists(2000),
        "albums": lambda: list_global_collection_albums(2000),
    }


@pg
@pytest.mark.parametrize("feeder", ["artists", "recent_artists"])
def test_artist_feeders_hide_hidden_only_artists(pg_db, feeder):
    w = _browse_world()
    rows = {r["global_artist_uid"]: r for r in _feeders()[feeder]()}
    assert w["artist_hidden"] not in rows
    kept = rows[w["artist_kept"]]
    # ``album_kept_ghost`` and ``track_hidden`` are known only to the hidden peer.
    assert kept["album_count"] == 1
    assert kept["track_count"] == 1

    _regrant(w)
    rows = {r["global_artist_uid"]: r for r in _feeders()[feeder]()}
    assert {w["artist_hidden"], w["artist_kept"]} <= set(rows)
    assert rows[w["artist_kept"]]["album_count"] == 2
    assert rows[w["artist_kept"]]["track_count"] == 2


@pg
def test_recent_artists_ignore_hidden_peer_arrivals(pg_db):
    from crate.db.repositories.global_user_library import (
        list_recent_global_collection_artists,
    )
    from crate.db.tx import transaction_scope

    w = _browse_world()
    with transaction_scope() as session:
        # The hidden peer's copy "landed" last; it must not lift the artist.
        session.execute(
            text(
                "UPDATE global_catalog_sources SET created_at = "
                "TIMESTAMPTZ '2100-01-01' WHERE node_uid = CAST(:n AS uuid)"
            ),
            {"n": w["hidden_peer"]},
        )
    rows = {
        r["global_artist_uid"]: r for r in list_recent_global_collection_artists(2000)
    }
    assert rows[w["artist_kept"]]["created_at"].year < 2100

    _regrant(w)
    rows = {
        r["global_artist_uid"]: r for r in list_recent_global_collection_artists(2000)
    }
    assert rows[w["artist_kept"]]["created_at"].year == 2100


@pg
def test_album_feeder_hides_hidden_only_albums(pg_db):
    w = _browse_world()
    rows = {r["global_album_uid"]: r for r in _feeders()["albums"]()}
    assert w["album_hidden"] not in rows
    assert w["album_kept_ghost"] not in rows
    # Stored count 2 includes the hidden-only ``track_hidden``.
    assert rows[w["album_kept"]]["track_count"] == 1

    _regrant(w)
    rows = {r["global_album_uid"]: r for r in _feeders()["albums"]()}
    assert {w["album_hidden"], w["album_kept_ghost"], w["album_kept"]} <= set(rows)
    assert rows[w["album_kept"]]["track_count"] == 2


@pg
def test_album_feeder_counts_tracks_when_no_count_is_stored(pg_db):
    """A NULL stored count falls back to the filtered computed count."""
    w = _browse_world()
    album = _album("uncounted lp", w["artist_kept"], track_count=None)
    _src("album", album, w["ok_peer"])
    ghost = _canon_track("uncounted ghost", w["artist_kept"], album, 1)
    kept = _canon_track("uncounted kept", w["artist_kept"], album, 2)
    _src("track", ghost, w["hidden_peer"])
    _src("track", kept, w["ok_peer"])
    rows = {r["global_album_uid"]: r for r in _feeders()["albums"]()}
    assert rows[album]["track_count"] == 1

    _regrant(w)
    rows = {r["global_album_uid"]: r for r in _feeders()["albums"]()}
    assert rows[album]["track_count"] == 2


@pg
@pytest.mark.parametrize("feeder", ["artists", "recent_artists", "albums"])
def test_feeder_sql_unchanged_when_nothing_hidden(pg_db, feeder):
    w = _browse_world()
    _regrant(w)
    listed = _captured(_feeders()[feeder])
    assert listed
    assert not any("hidden_peer_uids" in s or " vis " in s for s in listed)


@pg
@pytest.mark.parametrize("feeder", ["artists", "recent_artists", "albums"])
def test_feeder_sql_binds_hidden_peers_when_hidden(pg_db, feeder):
    _browse_world()
    assert any("hidden_peer_uids" in s for s in _captured(_feeders()[feeder]))


# ── I3: library genre detail ──────────────────────────────────────────

GENRE = "zorbcore"
GHOST_GENRE = "ghostwave"


def _genre_detail_world() -> dict[str, str]:
    """Remote-only artists/albums tagged through source genre payloads.

    ``ghost`` and ``ghost lp`` are known only to the hidden peer; ``kept``
    and ``kept lp`` also come from a visible peer, and ``kept`` has a
    hidden-only album and track that its counts must drop.
    """
    import uuid

    hidden_peer, ok_peer = str(uuid.uuid4()), str(uuid.uuid4())
    _cursor(hidden_peer, "lease_revoked_at = NOW()")
    _cursor(ok_peer, "lease_expires_at = NOW() + INTERVAL '1 hour'")
    w = {"hidden_peer": hidden_peer, "ok_peer": ok_peer}
    w["ghost"] = _artist("ghost", has_local=False, peers=[])
    w["kept"] = _artist("kept", has_local=False, peers=[])
    _src("artist", w["ghost"], hidden_peer, payload={"genres": [GENRE]})
    # Only the hidden peer tags ``kept`` as ghostwave.
    _src("artist", w["kept"], hidden_peer, payload={"genres": [GHOST_GENRE]})
    _src("artist", w["kept"], ok_peer, payload={"genres": [GENRE]})
    w["ghost_lp"] = _album("ghost lp", w["ghost"])
    w["kept_lp"] = _album("kept lp", w["kept"], track_count=2)
    w["kept_ghost_lp"] = _album("kept ghost lp", w["kept"])
    _src("album", w["ghost_lp"], hidden_peer, payload={"genres": [GENRE]})
    _src("album", w["kept_lp"], ok_peer, payload={"genres": [GENRE]})
    _src("album", w["kept_ghost_lp"], hidden_peer, payload={"genres": [GHOST_GENRE]})
    w["track_hidden"] = _canon_track("ghost song", w["kept"], w["kept_lp"], 1)
    w["track_kept"] = _canon_track("kept song", w["kept"], w["kept_lp"], 2)
    _src("track", w["track_hidden"], hidden_peer)
    _src("track", w["track_kept"], ok_peer)
    return w


def _library_genre(slug: str):
    from crate.db.queries.genres_library_detail import get_genre_detail

    return get_genre_detail(slug)


@pg
def test_library_genre_detail_hides_hidden_only_remote_entities(pg_db):
    w = _genre_detail_world()
    detail = _library_genre(GENRE)
    assert detail is not None
    artists = {a["global_artist_uid"]: a for a in detail["artists"]}
    albums = {a["global_album_uid"]: a for a in detail["albums"]}
    assert set(artists) == {w["kept"]}
    assert set(albums) == {w["kept_lp"]}
    assert artists[w["kept"]]["album_count"] == 1
    assert artists[w["kept"]]["track_count"] == 1
    assert albums[w["kept_lp"]]["track_count"] == 1
    assert detail["track_count"] == 1

    _regrant(w)
    detail = _library_genre(GENRE)
    assert detail is not None
    assert {a["global_artist_uid"] for a in detail["artists"]} == {
        w["ghost"],
        w["kept"],
    }
    assert {a["global_album_uid"] for a in detail["albums"]} == {
        w["ghost_lp"],
        w["kept_lp"],
    }
    kept = next(a for a in detail["artists"] if a["global_artist_uid"] == w["kept"])
    assert (kept["album_count"], kept["track_count"]) == (2, 2)


@pg
def test_library_genre_known_only_to_a_hidden_peer_is_not_found(pg_db):
    w = _genre_detail_world()
    assert _library_genre(GHOST_GENRE) is None
    _regrant(w)
    detail = _library_genre(GHOST_GENRE)
    assert detail is not None
    assert {a["global_artist_uid"] for a in detail["artists"]} == {w["kept"]}


@pg
def test_library_genre_detail_sql_unchanged_when_nothing_hidden(pg_db):
    w = _genre_detail_world()
    _regrant(w)
    listed = _captured(lambda: _library_genre(GENRE))
    assert listed
    assert not any("hidden_peer_uids" in s or " vis " in s for s in listed)
    _cursor(w["hidden_peer"], "lease_revoked_at = NOW()")
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    clear_hidden_peer_cache()
    assert any(
        "hidden_peer_uids" in s for s in _captured(lambda: _library_genre(GENRE))
    )
