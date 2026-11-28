"""Global search hides remote-only entities of lease-invalid peers (FED4b)."""

import uuid

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

TERM = "Zorblax"


@pytest.fixture(autouse=True)
def _fresh_hidden_cache():
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    clear_hidden_peer_cache()
    yield
    clear_hidden_peer_cache()


def _cursor(node_uid: str, assignment: str | None = None) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors (node_uid) "
                "VALUES (CAST(:uid AS uuid)) ON CONFLICT (node_uid) DO NOTHING"
            ),
            {"uid": node_uid},
        )
        if assignment:
            session.execute(
                text(
                    f"UPDATE federation_catalog_cursors SET {assignment} "
                    "WHERE node_uid = CAST(:uid AS uuid)"
                ),
                {"uid": node_uid},
            )


def _artist(name: str, *, has_local: bool, peers: list[str]) -> str:
    from crate.db.tx import transaction_scope

    uid = str(uuid.uuid4())
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_artists "
                "(global_artist_uid, canonical_name, sort_name, normalized_name, "
                " has_local, has_remote, source_count) "
                "VALUES (CAST(:uid AS uuid), :n, :n, lower(:n), :hl, :hr, :sc)"
            ),
            {
                "uid": uid,
                "n": f"{TERM} {name}",
                "hl": has_local,
                "hr": bool(peers),
                "sc": len(peers),
            },
        )
        for node in peers:
            session.execute(
                text(
                    "INSERT INTO global_catalog_sources "
                    "(entity_type, global_entity_uid, source_kind, node_uid, "
                    " remote_entity_uid, match_key) "
                    "VALUES ('artist', CAST(:uid AS uuid), 'federated', "
                    " CAST(:node AS uuid), :remote, :mk)"
                ),
                {
                    "uid": uid,
                    "node": node,
                    "remote": f"r-{uuid.uuid4()}",
                    "mk": f"mk-{uuid.uuid4()}",
                },
            )
    return uid


def _project(uids: list[str]) -> None:
    from crate.db.global_catalog_search_projection import (
        upsert_global_catalog_search_documents,
    )
    from crate.db.tx import transaction_scope

    upsert_global_catalog_search_documents("artist", uids)
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE global_catalog_search_projection_state "
                "SET status = 'ready' WHERE singleton = true"
            )
        )


def _scenario():
    hidden_peer, ok_peer = str(uuid.uuid4()), str(uuid.uuid4())
    _cursor(hidden_peer, "lease_revoked_at = NOW()")
    _cursor(ok_peer, "lease_expires_at = NOW() + INTERVAL '1 hour'")
    uids = {
        "only_hidden": _artist("only", has_local=False, peers=[hidden_peer]),
        "with_local": _artist("local", has_local=True, peers=[hidden_peer]),
        "with_visible": _artist(
            "visible", has_local=False, peers=[hidden_peer, ok_peer]
        ),
    }
    _project(list(uids.values()))
    return hidden_peer, uids


def _found(path: str, monkeypatch) -> set[str]:
    from crate.db.queries import global_catalog

    if path == "documents":

        def _no_legacy(*_a, **_k):
            raise AssertionError("documents path fell back to legacy search")

        monkeypatch.setattr(global_catalog, "_search_global_catalog_legacy", _no_legacy)
        result = global_catalog.search_global_catalog(TERM, 50)
    else:
        result = global_catalog._search_global_catalog_legacy(TERM, 50)
    return {
        str(row.get("global_artist_uid") or row.get("global_uid") or row.get("uid"))
        for row in result["artists"]
    }


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_search_hides_remote_only_entities_of_hidden_peers(pg_db, path, monkeypatch):
    _, uids = _scenario()
    found = _found(path, monkeypatch)
    assert uids["only_hidden"] not in found
    assert uids["with_local"] in found


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_search_keeps_entities_with_other_sources(pg_db, path, monkeypatch):
    _, uids = _scenario()
    found = _found(path, monkeypatch)
    assert {uids["with_local"], uids["with_visible"]} <= found


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_regrant_restores_listing_without_reconcile(pg_db, path, monkeypatch):
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    hidden_peer, uids = _scenario()
    assert uids["only_hidden"] not in _found(path, monkeypatch)
    _cursor(
        hidden_peer,
        "lease_revoked_at = NULL, lease_expires_at = NOW() + INTERVAL '1 hour'",
    )
    clear_hidden_peer_cache()
    assert uids["only_hidden"] in _found(path, monkeypatch)


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_search_sql_unchanged_when_nothing_hidden(pg_db, path, monkeypatch):
    from sqlalchemy import event

    from crate.db.engine import get_engine

    _cursor(str(uuid.uuid4()), "lease_expires_at = NOW() + INTERVAL '1 hour'")
    uid = _artist("clean", has_local=False, peers=[])
    _project([uid])
    statements: list[str] = []

    def capture(_conn, _cursor_, statement, *_args):
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        _found(path, monkeypatch)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    searched = [s for s in statements if "global_catalog" in s]
    assert searched
    assert not any("hidden_peer_uids" in s or " vis " in s for s in searched)


def test_track_quality_lateral_skips_hidden_peers_only_when_hidden():
    from crate.db.queries import global_catalog

    args = (global_catalog._SEARCH_TRACKS_SQL, "t", "global_track_uid", "track")
    none = str(global_catalog._search_legacy_sql(*args, frozenset()))
    some = str(global_catalog._search_legacy_sql(*args, frozenset({"p"})))
    assert "hidden_peer_uids" not in none
    assert some.count("hidden_peer_uids") == 2  # keep-predicate + LATERAL skip


def _track(name: str, *, has_local: bool, sources: list[tuple[str, str, str]]) -> str:
    """Canonical track; ``sources`` are (kind, node_uid|'', format) triples."""
    import json

    from crate.db.tx import transaction_scope

    artist = _artist(f"trk {name}", has_local=False, peers=[])
    uid = str(uuid.uuid4())
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_tracks "
                "(global_track_uid, global_artist_uid, canonical_title, "
                " normalized_title, artist_name, has_local, has_remote, source_count) "
                "VALUES (CAST(:uid AS uuid), CAST(:artist AS uuid), :t, lower(:t), "
                " 'x', :hl, true, :sc)"
            ),
            {
                "uid": uid,
                "artist": artist,
                "t": f"{TERM} {name}",
                "hl": has_local,
                "sc": len(sources),
            },
        )
        for kind, node, fmt in sources:
            session.execute(
                text(
                    "INSERT INTO global_catalog_sources "
                    "(entity_type, global_entity_uid, source_kind, node_uid, "
                    " remote_entity_uid, local_entity_uid, match_key, "
                    " source_payload_json, preferred_for_playback) "
                    "VALUES ('track', CAST(:uid AS uuid), :kind, "
                    " CAST(NULLIF(:node, '') AS uuid), :remote, "
                    " CAST(:local AS uuid), :mk, CAST(:payload AS jsonb), :pref)"
                ),
                {
                    "uid": uid,
                    "kind": kind,
                    "node": node,
                    "remote": f"r-{uuid.uuid4()}" if kind == "federated" else None,
                    "local": str(uuid.uuid4()) if kind == "local" else None,
                    "mk": f"mk-{uuid.uuid4()}",
                    "payload": json.dumps({"format": fmt}),
                    "pref": kind == "local",
                },
            )
    return uid


@pg
def test_track_quality_comes_from_local_source_when_a_peer_is_hidden(pg_db):
    from crate.db.queries import global_catalog

    hidden_peer = str(uuid.uuid4())
    _cursor(hidden_peer, "lease_revoked_at = NOW()")
    uid = _track(
        "mixed",
        has_local=True,
        sources=[("federated", hidden_peer, "mp3"), ("local", "", "flac")],
    )
    tracks = global_catalog._search_global_catalog_legacy(TERM, 50)["tracks"]
    row = next(t for t in tracks if t["global_track_uid"] == uid)
    assert row["format"] == "flac"


@pg
def test_track_quality_picks_visible_peer_over_hidden_peer(pg_db):
    from crate.db.queries import global_catalog

    hidden_peer, ok_peer = str(uuid.uuid4()), str(uuid.uuid4())
    _cursor(hidden_peer, "lease_revoked_at = NOW()")
    _cursor(ok_peer, "lease_expires_at = NOW() + INTERVAL '1 hour'")
    uid = _track(
        "remote",
        has_local=False,
        sources=[("federated", hidden_peer, "mp3"), ("federated", ok_peer, "ogg")],
    )
    only_hidden = _track(
        "gone", has_local=False, sources=[("federated", hidden_peer, "mp3")]
    )
    tracks = global_catalog._search_global_catalog_legacy(TERM, 50)["tracks"]
    by_uid = {t["global_track_uid"]: t for t in tracks}
    assert by_uid[uid]["format"] == "ogg"
    assert only_hidden not in by_uid


# ── Task 4: browse listings and pages ────────────────────────────────


def _src(
    entity_type: str,
    uid: str,
    node: str,
    *,
    payload: dict | None = None,
    preferred: bool = False,
) -> None:
    import json

    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_sources "
                "(entity_type, global_entity_uid, source_kind, node_uid, "
                " remote_entity_uid, match_key, source_payload_json, "
                " preferred_for_playback) "
                "VALUES (:et, CAST(:uid AS uuid), 'federated', CAST(:node AS uuid), "
                " :remote, :mk, CAST(:payload AS jsonb), :pref)"
            ),
            {
                "et": entity_type,
                "uid": uid,
                "node": node,
                "remote": f"r-{uuid.uuid4()}",
                "mk": f"mk-{uuid.uuid4()}",
                "payload": json.dumps(payload or {}),
                "pref": preferred,
            },
        )


def _album(
    name: str, artist_uid: str, *, year: str = "1995", track_count: int | None = None
) -> str:
    from crate.db.tx import transaction_scope

    uid = str(uuid.uuid4())
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_albums "
                "(global_album_uid, global_artist_uid, canonical_name, "
                " normalized_name, artist_name, year, has_local, has_remote, "
                " source_count, track_count) "
                "VALUES (CAST(:uid AS uuid), CAST(:artist AS uuid), :n, lower(:n), "
                " 'x', :year, false, true, 1, :tc)"
            ),
            {
                "uid": uid,
                "artist": artist_uid,
                "n": f"{TERM} {name}",
                "year": year,
                "tc": track_count,
            },
        )
    return uid


def _canon_track(
    name: str, artist_uid: str, album_uid: str, number: int, *, has_local: bool = False
) -> str:
    from crate.db.tx import transaction_scope

    uid = str(uuid.uuid4())
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_tracks "
                "(global_track_uid, global_album_uid, global_artist_uid, "
                " canonical_title, normalized_title, artist_name, album_name, "
                " track_number, has_local, has_remote, source_count) "
                "VALUES (CAST(:uid AS uuid), CAST(:album AS uuid), "
                " CAST(:artist AS uuid), :t, lower(:t), 'x', 'y', :num, "
                " :hl, true, 1)"
            ),
            {
                "uid": uid,
                "album": album_uid,
                "artist": artist_uid,
                "t": f"{TERM} {name}",
                "num": number,
                "hl": has_local,
            },
        )
    return uid


def _member(entity_type: str, uid: str, genre_uid: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_entity_genres "
                "(entity_type, global_entity_uid, global_genre_uid, direct_score, "
                " aggregate_score, supporting_source_count, supporting_node_count) "
                "VALUES (:et, CAST(:uid AS uuid), CAST(:g AS uuid), 1, 1, 1, 1)"
            ),
            {"et": entity_type, "uid": uid, "g": genre_uid},
        )


GENRE_SLUG = "death-metal"
MOOD = {"bpm": 120, "energy": 0.9}


def _genre_uid() -> str:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return str(
            session.execute(
                text(
                    "SELECT global_genre_uid::text FROM genre_taxonomy_nodes "
                    "WHERE taxonomy_id = 'crate-core' AND slug = :slug "
                    "AND origin = 'core'"
                ),
                {"slug": GENRE_SLUG},
            ).scalar_one()
        )


def _browse_world() -> dict[str, str]:
    """A hidden-only and a kept artist, each with albums and tracks in one genre.

    ``kept`` also has a hidden-only album and a hidden-only track, so its page
    children and counts must shrink while it stays listed.
    """
    hidden_peer, ok_peer = str(uuid.uuid4()), str(uuid.uuid4())
    _cursor(hidden_peer, "lease_revoked_at = NOW()")
    _cursor(ok_peer, "lease_expires_at = NOW() + INTERVAL '1 hour'")
    w = {"hidden_peer": hidden_peer, "ok_peer": ok_peer}
    w["artist_hidden"] = _artist("ghost", has_local=False, peers=[hidden_peer])
    w["artist_kept"] = _artist("kept", has_local=False, peers=[hidden_peer, ok_peer])
    w["album_hidden"] = _album("ghost lp", w["artist_hidden"])
    # The stored count includes the hidden-only track; listings must not.
    w["album_kept"] = _album("kept lp", w["artist_kept"], track_count=2)
    w["album_kept_ghost"] = _album("kept ghost lp", w["artist_kept"], year="1996")
    w["track_hidden"] = _canon_track("ghost song", w["artist_kept"], w["album_kept"], 1)
    w["track_kept"] = _canon_track("kept song", w["artist_kept"], w["album_kept"], 2)
    w["track_ghost_album"] = _canon_track(
        "ghost lp song", w["artist_hidden"], w["album_hidden"], 1
    )
    _src("album", w["album_hidden"], hidden_peer)
    _src("album", w["album_kept"], hidden_peer)
    _src("album", w["album_kept"], ok_peer)
    _src("album", w["album_kept_ghost"], hidden_peer)
    _src("track", w["track_hidden"], hidden_peer, payload={**MOOD, "format": "mp3"})
    _src("track", w["track_ghost_album"], hidden_peer, payload=MOOD)
    # The hidden peer's copy is the preferred one, so only a per-source skip
    # makes the kept track's quality and mood features come from ``ok_peer``.
    _src(
        "track",
        w["track_kept"],
        hidden_peer,
        payload={**MOOD, "format": "mp3"},
        preferred=True,
    )
    _src("track", w["track_kept"], ok_peer, payload={**MOOD, "format": "ogg"})
    genre = _genre_uid()
    for entity_type, key in (
        ("artist", "artist_hidden"),
        ("artist", "artist_kept"),
        ("album", "album_hidden"),
        ("album", "album_kept"),
        ("album", "album_kept_ghost"),
        ("track", "track_hidden"),
        ("track", "track_kept"),
    ):
        _member(entity_type, w[key], genre)
    return w


def _regrant(w: dict[str, str]) -> None:
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    _cursor(
        w["hidden_peer"],
        "lease_revoked_at = NULL, lease_expires_at = NOW() + INTERVAL '1 hour'",
    )
    clear_hidden_peer_cache()


def _genre_summary() -> dict:
    from crate.db.queries.global_catalog import list_global_catalog_genres

    return next(
        item
        for item in list_global_catalog_genres()
        if item["canonical_slug"] == GENRE_SLUG
    )


@pg
def test_genre_list_hides_hidden_only_artists(pg_db):
    w = _browse_world()
    summary = _genre_summary()
    assert summary["top_artist_global_uid"] == w["artist_kept"]
    assert f"{TERM} ghost" not in summary["top_artists"]
    assert f"{TERM} kept" in summary["top_artists"]


@pg
def test_genre_counts_exclude_hidden_only_entities(pg_db):
    from crate.db.queries.global_catalog import get_global_genre_detail

    w = _browse_world()
    summary = _genre_summary()
    assert summary["artist_count"] == 1
    assert summary["album_count"] == 1
    assert summary["track_count"] == 1
    assert summary["entity_count"] == 3

    detail = get_global_genre_detail(GENRE_SLUG)
    assert detail["artist_count"] == 1
    assert detail["album_count"] == 1
    assert detail["track_count"] == 1
    assert [a["track_count"] for a in detail["albums"]] == [1]
    kept = next(
        a for a in detail["artists"] if a["global_artist_uid"] == w["artist_kept"]
    )
    assert kept["album_count"] == 1
    assert kept["track_count"] == 1
    parents = [r for r in detail["related_genres"] if r["relation_type"] == "parent"]
    assert parents
    assert {(r["artist_count"], r["album_count"]) for r in parents} == {(1, 1)}

    _regrant(w)
    summary = _genre_summary()
    assert (
        summary["artist_count"],
        summary["album_count"],
        summary["track_count"],
    ) == (
        2,
        3,
        2,
    )
    detail = get_global_genre_detail(GENRE_SLUG)
    parents = [r for r in detail["related_genres"] if r["relation_type"] == "parent"]
    assert {(r["artist_count"], r["album_count"]) for r in parents} == {(2, 3)}
    kept_album = next(
        a for a in detail["albums"] if a["global_album_uid"] == w["album_kept"]
    )
    assert kept_album["track_count"] == 2


@pg
def test_genre_detail_hides_hidden_only_members(pg_db):
    from crate.db.queries.global_catalog import get_global_genre_detail

    w = _browse_world()
    detail = get_global_genre_detail(GENRE_SLUG)
    artists = {a["global_artist_uid"] for a in detail["artists"]}
    albums = {a["global_album_uid"] for a in detail["albums"]}
    assert artists == {w["artist_kept"]}
    assert albums == {w["album_kept"]}


@pg
def test_decade_artists_hide_hidden_only_artists(pg_db):
    from crate.db.queries.global_catalog import get_global_decade_artists

    w = _browse_world()
    page = get_global_decade_artists(decade_start=1990, decade_end=1999)
    by_uid = {item["global_artist_uid"]: item for item in page["items"]}
    assert set(by_uid) == {w["artist_kept"]}
    assert page["total"] == 1
    assert by_uid[w["artist_kept"]]["albums"] == 1
    assert by_uid[w["artist_kept"]]["tracks"] == 1


@pg
def test_artist_page_children_hide_hidden_only_entities(pg_db):
    from crate.db.queries.global_catalog import get_global_artist_page

    w = _browse_world()
    page = get_global_artist_page(w["artist_kept"])
    albums = {a["global_album_uid"] for a in page["artist"]["albums"]}
    top = {t["global_track_uid"] for t in page["top_tracks"]}
    assert albums == {w["album_kept"]}
    assert top == {w["track_kept"]}
    assert page["artist"]["total_tracks"] == 1


@pg
def test_album_detail_tracks_hide_hidden_only_tracks(pg_db):
    from crate.db.queries.global_catalog import get_global_album_detail

    w = _browse_world()
    detail = get_global_album_detail(w["album_kept"])
    by_uid = {t["global_track_uid"]: t for t in detail["tracks"]}
    assert set(by_uid) == {w["track_kept"]}
    assert detail["track_count"] == 1
    assert by_uid[w["track_kept"]]["format"] == "ogg"


@pg
@pytest.mark.parametrize(
    "seed_type,seed_key",
    [("artist", "artist_kept"), ("album", "album_kept"), ("track", "track_kept")],
)
def test_radio_hides_hidden_only_tracks(pg_db, seed_type, seed_key):
    from crate.db.queries.global_catalog import get_global_radio_seed_tracks

    w = _browse_world()
    radio = get_global_radio_seed_tracks(seed_type, w[seed_key])
    by_uid = {t["global_track_uid"]: t for t in radio["tracks"]}
    assert set(by_uid) == {w["track_kept"]}
    assert by_uid[w["track_kept"]]["format"] == "ogg"


def _artist_genre_world() -> dict[str, str]:
    hidden_peer, ok_peer = str(uuid.uuid4()), str(uuid.uuid4())
    _cursor(hidden_peer, "lease_revoked_at = NOW()")
    _cursor(ok_peer, "lease_expires_at = NOW() + INTERVAL '1 hour'")
    ghost = _artist("ghost", has_local=False, peers=[])
    kept = _artist("kept", has_local=False, peers=[])
    _src("artist", ghost, hidden_peer, payload={"genres": ["zorbcore"]})
    _src("artist", kept, hidden_peer, payload={"genres": ["ghostwave"]})
    _src("artist", kept, ok_peer, payload={"genres": ["zorbcore"]})
    return {
        "ghost": ghost,
        "kept": kept,
        "hidden_peer": hidden_peer,
        "ok_peer": ok_peer,
    }


@pg
def test_browse_filter_genres_skip_hidden_peer_sources(pg_db):
    from crate.db.queries.browse_artist_filters import get_browse_filter_genres

    _artist_genre_world()
    genres = {item["name"]: item for item in get_browse_filter_genres()}
    assert "ghostwave" not in genres
    assert genres["zorbcore"]["count"] == 1
    assert genres["zorbcore"]["top_artists"] == [f"{TERM} kept"]


@pg
def test_mood_tracks_skip_hidden_peer_sources(pg_db):
    from crate.db.queries.browse_media_mood import (
        count_mood_presets,
        count_mood_tracks,
        get_mood_tracks,
    )

    w = _browse_world()
    tracks = get_mood_tracks(["bpm >= %s"], [100], 50)
    by_uid = {t["global_track_uid"]: t for t in tracks}
    assert set(by_uid) == {w["track_kept"]}
    assert by_uid[w["track_kept"]]["node_uid"] == w["ok_peer"]
    assert count_mood_tracks(["bpm >= %s"], [100]) == 1
    assert count_mood_presets({"fast": {"bpm_min": 100}}) == {"fast": 1}
    # Without a bpm condition the hidden-only track must still stay out.
    assert count_mood_tracks(["origin IS NULL OR origin IS NOT NULL"], []) == 1


@pg
def test_browse_listings_restore_on_regrant(pg_db):
    from crate.db.queries.global_catalog import (
        get_global_album_detail,
        get_global_decade_artists,
    )

    w = _browse_world()
    _regrant(w)
    page = get_global_decade_artists(decade_start=1990, decade_end=1999)
    assert {i["global_artist_uid"] for i in page["items"]} == {
        w["artist_hidden"],
        w["artist_kept"],
    }
    detail = get_global_album_detail(w["album_kept"])
    assert {t["global_track_uid"] for t in detail["tracks"]} == {
        w["track_hidden"],
        w["track_kept"],
    }


def _browse_calls(w: dict[str, str]):
    from crate.db.queries.browse_artist_filters import get_browse_filter_genres
    from crate.db.queries.browse_media_mood import count_mood_presets, get_mood_tracks
    from crate.db.queries.global_catalog import (
        get_global_album_detail,
        get_global_artist_page,
        get_global_decade_artists,
        get_global_genre_detail,
        get_global_radio_seed_tracks,
        list_global_catalog_genres,
    )

    return {
        "genres": lambda: list_global_catalog_genres(),
        "genre_detail": lambda: get_global_genre_detail(GENRE_SLUG),
        "decade": lambda: get_global_decade_artists(decade_start=1990, decade_end=1999),
        "artist_page": lambda: get_global_artist_page(w["artist_kept"]),
        "album_detail": lambda: get_global_album_detail(w["album_kept"]),
        "radio": lambda: get_global_radio_seed_tracks("artist", w["artist_kept"]),
        "filter_genres": lambda: get_browse_filter_genres(),
        "mood": lambda: (
            get_mood_tracks(["bpm >= %s"], [100], 50),
            count_mood_presets({"fast": {"bpm_min": 100}}),
        ),
    }


@pg
@pytest.mark.parametrize(
    "call",
    [
        "genres",
        "genre_detail",
        "decade",
        "artist_page",
        "album_detail",
        "radio",
        "filter_genres",
        "mood",
    ],
)
def test_browse_sql_unchanged_when_nothing_hidden(pg_db, call):
    from sqlalchemy import event

    from crate.db.engine import get_engine

    w = _browse_world()
    _regrant(w)
    statements: list[str] = []

    def capture(_conn, _cursor_, statement, *_args):
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        _browse_calls(w)[call]()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    listed = [s for s in statements if "global_catalog" in s]
    assert listed
    assert not any("hidden_peer_uids" in s or " vis " in s for s in listed)


@pg
@pytest.mark.parametrize(
    "call",
    [
        "genres",
        "genre_detail",
        "decade",
        "artist_page",
        "album_detail",
        "radio",
        "filter_genres",
        "mood",
    ],
)
def test_browse_sql_binds_hidden_peers_when_hidden(pg_db, call):
    from sqlalchemy import event

    from crate.db.engine import get_engine

    w = _browse_world()
    statements: list[str] = []

    def capture(_conn, _cursor_, statement, *_args):
        statements.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        _browse_calls(w)[call]()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert any("hidden_peer_uids" in s for s in statements)


@pg
def test_user_references_stay_listed(pg_db):
    from crate.db.queries.user_library_library import get_liked_tracks
    from crate.db.repositories.user_library_preferences import like_track
    from crate.db.tx import transaction_scope
    from crate.federation.global_source_resolver import (
        NoGlobalSource,
        resolve_global_source,
    )

    w = _browse_world()
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO federation_nodes (node_uid, display_name, "
                "api_base_url, active_key_id, trust_state, health_json) "
                "VALUES (:n, 'N', :u, 'k', 'approved', "
                "CAST('{\"healthy\": true}' AS jsonb))"
            ),
            {"n": w["hidden_peer"], "u": f"http://{w['hidden_peer']}.example.test"},
        )
    assert like_track(1, global_track_uid=w["track_hidden"]) is True

    liked = {t["global_track_uid"] for t in get_liked_tracks(1)}
    assert w["track_hidden"] in liked
    with pytest.raises(NoGlobalSource):
        resolve_global_source(
            global_entity_uid=w["track_hidden"], entity_type="track", facet="playback"
        )

    _regrant(w)
    resolved = resolve_global_source(
        global_entity_uid=w["track_hidden"], entity_type="track", facet="playback"
    )
    assert resolved["node_uid"] == w["hidden_peer"]


# ── G2: lease transitions clear the cached browse responses ──────────


def test_global_catalog_scope_clears_cached_browse_responses():
    from crate.db.cache_invalidation import cache_prefixes_for_scopes

    prefixes = cache_prefixes_for_scopes(["global_catalog"])
    assert {
        "listen:browse_filters:",
        "listen:browse_moods:",
        "listen:explore_page:",
    } <= prefixes


def test_global_catalog_scope_clears_cached_global_search():
    """The global search key (``browse_media``) ignores leases (final review M2)."""
    from crate.db.cache_invalidation import cache_prefixes_for_scopes

    prefixes = cache_prefixes_for_scopes(["global_catalog"])
    global_key = "listen:search:v2:zorblax:20:global:u:1:global:7"
    assert any(global_key.startswith(prefix) for prefix in prefixes)
    # The local-only search cache does not list remote entities.
    local_key = "listen:search:local:v3:zorblax:20"
    assert not any(local_key.startswith(prefix) for prefix in prefixes)


def test_remote_global_catalog_invalidation_forgets_hidden_peers(monkeypatch):
    from crate.db import cache_invalidation
    from crate.db.queries import federation_visibility

    cleared: list[bool] = []
    monkeypatch.setattr(
        federation_visibility, "clear_hidden_peer_cache", lambda: cleared.append(True)
    )
    cache_invalidation.apply_remote_invalidation_event({"scope": "library"})
    assert cleared == []
    cache_invalidation.apply_remote_invalidation_event({"scope": "global_catalog"})
    assert cleared == [True]


@pytest.mark.parametrize("restored", [False, True])
def test_lease_transition_broadcasts_global_catalog_invalidation(monkeypatch, restored):
    from crate.api import cache_events
    from crate.db.repositories import global_content_cache
    from crate.federation import events
    from crate.worker_handlers import federation

    broadcasts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cache_events, "broadcast_invalidation", lambda *s: broadcasts.append(s)
    )
    monkeypatch.setattr(global_content_cache, "invalidate_source_cache", lambda _n: 0)
    monkeypatch.setattr(events, "emit_global_catalog_source_changed", lambda **_k: None)
    monkeypatch.setattr(federation.repo, "record_audit_event", lambda **_k: None)

    federation._announce_catalog_access(str(uuid.uuid4()), restored=restored)
    assert broadcasts == [("global_catalog",)]


def test_lease_expiry_broadcasts_global_catalog_invalidation(monkeypatch):
    from datetime import UTC, datetime

    from crate.api import cache_events
    from crate.db.repositories import federation_catalog, global_content_cache
    from crate.federation import events
    from crate.worker_handlers import federation

    broadcasts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        cache_events, "broadcast_invalidation", lambda *s: broadcasts.append(s)
    )
    monkeypatch.setattr(
        federation_catalog,
        "claim_expired_lease_announcements",
        lambda: [(str(uuid.uuid4()), datetime.now(UTC))],
    )
    monkeypatch.setattr(global_content_cache, "invalidate_source_cache", lambda _n: 0)
    monkeypatch.setattr(events, "emit_global_catalog_source_changed", lambda **_k: None)

    assert len(federation._announce_expired_leases()) == 1
    assert broadcasts == [("global_catalog",)]

    broadcasts.clear()
    monkeypatch.setattr(
        federation_catalog, "claim_expired_lease_announcements", lambda: []
    )
    assert federation._announce_expired_leases() == []
    assert broadcasts == []


def _local_src(uid: str, payload: dict) -> None:
    import json

    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_sources "
                "(entity_type, global_entity_uid, source_kind, local_entity_uid, "
                " match_key, source_payload_json) "
                "VALUES ('track', CAST(:uid AS uuid), 'local', CAST(:local AS uuid), "
                " :mk, CAST(:payload AS jsonb))"
            ),
            {
                "uid": uid,
                "local": str(uuid.uuid4()),
                "mk": f"mk-{uuid.uuid4()}",
                "payload": json.dumps(payload),
            },
        )


@pg
@pytest.mark.parametrize("surface", ["album_detail", "artist_page", "radio"])
def test_local_track_keeps_local_quality_while_a_peer_is_hidden(pg_db, surface):
    from crate.db.queries.global_catalog import (
        get_global_album_detail,
        get_global_artist_page,
        get_global_radio_seed_tracks,
    )

    w = _browse_world()
    local = _canon_track(
        "local song", w["artist_kept"], w["album_kept"], 3, has_local=True
    )
    _local_src(local, {"format": "flac"})
    _src("track", local, w["hidden_peer"], payload={"format": "mp3"}, preferred=True)
    if surface == "album_detail":
        tracks = get_global_album_detail(w["album_kept"])["tracks"]
    elif surface == "artist_page":
        tracks = get_global_artist_page(w["artist_kept"])["top_tracks"]
    else:
        tracks = get_global_radio_seed_tracks("album", w["album_kept"])["tracks"]
    by_uid = {t["global_track_uid"]: t for t in tracks}
    assert by_uid[local]["format"] == "flac"


@pg
def test_browse_filter_genres_decade_ignores_hidden_only_albums(pg_db):
    from crate.db.queries.browse_artist_filters import get_browse_filter_genres

    w = _artist_genre_world()
    hidden_peer, ok_peer = w["hidden_peer"], w["ok_peer"]
    nineties = _album("kept ghost lp", w["kept"], year="1994")
    _src("album", nineties, hidden_peer)
    noughties = _album("kept lp", w["kept"], year="2004")
    _src("album", noughties, ok_peer)

    assert "zorbcore" in {g["name"] for g in get_browse_filter_genres(decade="2000s")}
    assert "zorbcore" not in {
        g["name"] for g in get_browse_filter_genres(decade="1990s")
    }
