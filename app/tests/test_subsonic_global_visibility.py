"""Subsonic global listings hide remote-only entities of lease-invalid peers (FED4b)."""

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE
from tests.test_global_catalog_visibility import (
    TERM,
    _browse_world,
    _canon_track,
    _fresh_hidden_cache,  # noqa: F401  (autouse fixture)
    _regrant,
    _src,
)

pg = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


def _genre_name() -> str:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return session.execute(
            text(
                "SELECT name FROM genre_taxonomy_nodes "
                "WHERE taxonomy_id = 'crate-core' AND slug = 'death-metal' "
                "AND origin = 'core'"
            )
        ).scalar_one()


def _uids(rows: list[dict], key: str) -> set[str]:
    return {str(row[key]) for row in rows}


@pg
def test_artists_listing_hides_hidden_only_and_shrinks_album_count(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    rows = subsonic_global.list_global_artists()
    by_uid = {str(r["global_artist_uid"]): r for r in rows}
    assert w["artist_hidden"] not in by_uid
    assert by_uid[w["artist_kept"]]["album_count"] == 1  # kept lp only


@pg
def test_artist_albums_hide_hidden_only(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    rows = subsonic_global.list_global_artist_albums(w["artist_kept"])
    assert _uids(rows, "global_album_uid") == {w["album_kept"]}


@pg
def test_album_tracks_hide_hidden_only(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    rows = subsonic_global.list_global_album_tracks(w["album_kept"])
    assert _uids(rows, "global_track_uid") == {w["track_kept"]}


@pg
def test_album_lists_hide_hidden_only(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    rows = subsonic_global.list_global_albums("alphabeticalByName", size=50, offset=0)
    found = _uids(rows, "global_album_uid")
    assert w["album_kept"] in found
    assert not {w["album_hidden"], w["album_kept_ghost"]} & found
    by_genre = subsonic_global.list_global_albums(
        "byGenre", size=50, offset=0, genre=_genre_name()
    )
    assert _uids(by_genre, "global_album_uid") == {w["album_kept"]}


@pg
def test_tracks_by_genre_and_random_hide_hidden_only(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    rows = subsonic_global.get_global_tracks_by_genre(_genre_name(), size=50, offset=0)
    assert _uids(rows, "global_track_uid") == {w["track_kept"]}
    random_rows = subsonic_global.get_random_global_tracks(50, genre=_genre_name())
    assert _uids(random_rows, "global_track_uid") == {w["track_kept"]}


@pg
def test_search_hides_hidden_only_and_keeps_local_and_visible(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    # A local track whose only federated source is the hidden peer stays.
    local_track = _canon_track(
        "local song", w["artist_kept"], w["album_kept"], 3, has_local=True
    )
    _src("track", local_track, w["hidden_peer"])
    result = subsonic_global.search_global_catalog(TERM, include_track_total=True)
    assert _uids(result["artists"], "global_artist_uid") == {w["artist_kept"]}
    assert _uids(result["albums"], "global_album_uid") == {w["album_kept"]}
    assert _uids(result["tracks"], "global_track_uid") == {
        w["track_kept"],
        local_track,
    }
    assert result["track_total"] == 2
    # The inline album count of an artist skips hidden-only albums too.
    assert result["artists"][0]["album_count"] == 1


@pg
def test_regrant_restores_listings(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    _regrant(w)
    found = _uids(subsonic_global.list_global_artists(), "global_artist_uid")
    assert {w["artist_hidden"], w["artist_kept"]} <= found
    albums = subsonic_global.list_global_artist_albums(w["artist_kept"])
    assert _uids(albums, "global_album_uid") == {
        w["album_kept"],
        w["album_kept_ghost"],
    }


@pg
def test_hidden_set_is_bound_only_when_something_is_hidden(pg_db, monkeypatch):
    from crate.db.queries import subsonic_global

    seen: list[tuple[str, dict]] = []

    class _Spy:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, statement, params=None):
            seen.append((str(statement), dict(params or {})))
            return self._inner.execute(statement, params)

    real_scope = subsonic_global.read_scope

    from contextlib import contextmanager

    @contextmanager
    def spy_scope():
        with real_scope() as session:
            yield _Spy(session)

    monkeypatch.setattr(subsonic_global, "read_scope", spy_scope)

    def run() -> list[tuple[str, dict]]:
        seen.clear()
        subsonic_global.list_global_artists()
        subsonic_global.list_global_artist_albums(
            "00000000-0000-0000-0000-000000000000"
        )
        subsonic_global.list_global_albums("newest", size=5, offset=0)
        subsonic_global.get_global_tracks_by_genre("x", size=5, offset=0)
        subsonic_global.search_global_catalog(TERM, include_track_total=True)
        # The hidden-peer lookup itself reads federation_catalog_cursors.
        return [
            s
            for s in seen
            if "global_catalog_" in s[0] and "federation_catalog_cursors" not in s[0]
        ]

    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    clear_hidden_peer_cache()
    statements = run()
    assert statements
    for sql, params in statements:
        assert "hidden_peer_uids" not in sql
        assert "hidden_peer_uids" not in params

    _browse_world()
    clear_hidden_peer_cache()
    statements = run()
    assert statements
    for sql, params in statements:
        assert "node_uid IS NULL" in sql
        assert params["hidden_peer_uids"]


@pg
def test_similar_artist_lookup_hides_hidden_only_when_asked(pg_db):
    from crate.db.queries import subsonic_global

    w = _browse_world()
    names = [f"{TERM} ghost", f"{TERM} kept"]
    kwargs = {"include_not_present": True, "limit": 10}
    hidden = subsonic_global.get_global_artists_by_names(
        names, hide_lease_invalid=True, **kwargs
    )
    assert _uids(hidden, "global_artist_uid") == {w["artist_kept"]}
    default = subsonic_global.get_global_artists_by_names(names, **kwargs)
    assert _uids(default, "global_artist_uid") == {
        w["artist_hidden"],
        w["artist_kept"],
    }


@pg
def test_get_artist_info_similar_artist_omits_hidden_only(pg_db):
    from unittest.mock import MagicMock, patch

    from crate.subsonic.services import catalog

    w = _browse_world()
    similar = [{"name": f"{TERM} ghost"}, {"name": f"{TERM} kept"}]
    with (
        patch(
            "crate.subsonic.services.catalog.get_global_artist_metadata",
            return_value={"similar_json": similar},
        ),
        patch(
            "crate.subsonic.services.catalog._artist_uid_from_identifier",
            return_value=w["artist_kept"],
            create=True,
        ),
    ):
        result = catalog.artist_metadata(
            f"ga-{w['artist_kept']}",
            request=MagicMock(),
            count=5,
            include_not_present=True,
        )
    assert [a["id"] for a in result["similarArtist"]] == [f"ga-{w['artist_kept']}"]


# ── Final review M1: getIndexes ifModifiedSince follows lease transitions ──


def _set_lease(node: str, assignment: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                f"UPDATE federation_catalog_cursors SET {assignment} "
                "WHERE node_uid = CAST(:n AS uuid)"
            ),
            {"n": node},
        )


def _freeze_catalog(at: str = "2020-01-01") -> None:
    """Pin canonical ``updated_at`` so only lease transitions move the clock."""
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        for table in (
            "global_catalog_artists",
            "global_catalog_albums",
            "global_catalog_tracks",
        ):
            session.execute(
                text(f"UPDATE {table} SET updated_at = CAST(:at AS timestamptz)"),
                {"at": at},
            )


@pg
def test_last_modified_advances_on_every_lease_transition(pg_db):
    from crate.db.queries.subsonic_global import get_global_catalog_last_modified

    w = _browse_world()
    peer = w["hidden_peer"]
    _freeze_catalog()
    # Spaced an hour apart in the past, so each step is strictly later.
    _set_lease(  # granted 4 h ago, still valid
        peer,
        "lease_revoked_at = NULL, "
        "lease_expires_at = NOW() - INTERVAL '4 hours' + INTERVAL '24 hours'",
    )
    _set_lease(w["ok_peer"], "lease_expires_at = TIMESTAMPTZ '2020-01-02'")
    granted = get_global_catalog_last_modified()
    assert granted == get_global_catalog_last_modified()  # stable while unchanged

    _set_lease(peer, "lease_revoked_at = NOW() - INTERVAL '3 hours'")
    revoked = get_global_catalog_last_modified()
    assert revoked > granted

    _set_lease(  # restored: the renewal clears the revocation
        peer,
        "lease_revoked_at = NULL, "
        "lease_expires_at = NOW() - INTERVAL '2 hours' + INTERVAL '24 hours'",
    )
    restored = get_global_catalog_last_modified()
    assert restored > revoked

    # The lease ran out (no renewal): hidden since its expiry.
    _set_lease(peer, "lease_expires_at = NOW() - INTERVAL '1 hour'")
    assert get_global_catalog_last_modified() > restored


@pg
def test_last_modified_ignores_routine_sync_writes(pg_db):
    from crate.db.queries.subsonic_global import get_global_catalog_last_modified

    w = _browse_world()
    _freeze_catalog()
    before = get_global_catalog_last_modified()
    # Every sync run bumps the cursor's updated_at and generation; that is
    # not a visibility change and must not make clients refetch.
    _set_lease(
        w["ok_peer"], "updated_at = NOW(), sync_generation = sync_generation + 1"
    )
    assert get_global_catalog_last_modified() == before
