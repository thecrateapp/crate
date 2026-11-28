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
