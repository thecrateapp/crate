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


def _found(path: str) -> set[str]:
    from crate.db.queries import global_catalog

    if path == "documents":
        result = global_catalog.search_global_catalog(TERM, 50)
    else:
        result = global_catalog._search_global_catalog_legacy(TERM, 50)
    return {
        str(row.get("global_artist_uid") or row.get("global_uid") or row.get("uid"))
        for row in result["artists"]
    }


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_search_hides_remote_only_entities_of_hidden_peers(pg_db, path):
    _, uids = _scenario()
    found = _found(path)
    assert uids["only_hidden"] not in found
    assert uids["with_local"] in found


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_search_keeps_entities_with_other_sources(pg_db, path):
    _, uids = _scenario()
    found = _found(path)
    assert {uids["with_local"], uids["with_visible"]} <= found


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_regrant_restores_listing_without_reconcile(pg_db, path):
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    hidden_peer, uids = _scenario()
    assert uids["only_hidden"] not in _found(path)
    _cursor(
        hidden_peer,
        "lease_revoked_at = NULL, lease_expires_at = NOW() + INTERVAL '1 hour'",
    )
    clear_hidden_peer_cache()
    assert uids["only_hidden"] in _found(path)


@pg
@pytest.mark.parametrize("path", ["documents", "legacy"])
def test_search_sql_unchanged_when_nothing_hidden(pg_db, path):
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
        _found(path)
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
