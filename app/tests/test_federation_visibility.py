"""Hidden peers and the canonical visibility fragment (FED4b)."""

import uuid

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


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


def _artist(*, has_local: bool, sources: list[tuple[str, str]]) -> str:
    """Create a canonical artist; ``sources`` are (kind, node_uid|'') pairs."""
    from crate.db.tx import transaction_scope

    uid = str(uuid.uuid4())
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_catalog_artists "
                "(global_artist_uid, canonical_name, sort_name, normalized_name, has_local) "
                "VALUES (CAST(:uid AS uuid), :n, :n, :n, :hl)"
            ),
            {"uid": uid, "n": f"artist {uid}", "hl": has_local},
        )
        for kind, node in sources:
            session.execute(
                text(
                    "INSERT INTO global_catalog_sources "
                    "(entity_type, global_entity_uid, source_kind, node_uid, "
                    " remote_entity_uid, local_entity_uid, match_key) "
                    "VALUES ('artist', CAST(:uid AS uuid), :kind, "
                    " CAST(NULLIF(:node, '') AS uuid), :remote, "
                    " CAST(:local AS uuid), :mk)"
                ),
                {
                    "uid": uid,
                    "kind": kind,
                    "node": node,
                    "remote": f"r-{uuid.uuid4()}" if kind == "federated" else None,
                    "local": str(uuid.uuid4()) if kind == "local" else None,
                    "mk": f"mk-{uuid.uuid4()}",
                },
            )
    return uid


@pg
def test_hidden_peers_are_revoked_or_expired_only(pg_db):
    from crate.db.queries.federation_visibility import (
        clear_hidden_peer_cache,
        hidden_peer_uids,
    )

    valid, null_exp, revoked, expired, no_cursor = (str(uuid.uuid4()) for _ in range(5))
    _cursor(valid, "lease_expires_at = NOW() + INTERVAL '1 hour'")
    _cursor(null_exp)
    _cursor(revoked, "lease_revoked_at = NOW()")
    _cursor(expired, "lease_expires_at = NOW() - INTERVAL '1 hour'")
    for node in (valid, null_exp, revoked, expired, no_cursor):
        _artist(has_local=False, sources=[("federated", node)])
    clear_hidden_peer_cache()
    hidden = hidden_peer_uids()
    assert isinstance(hidden, frozenset)
    assert {revoked, expired} <= hidden
    assert not ({valid, null_exp, no_cursor} & hidden)


def _set_source_state(node_uid: str, assignment: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                f"UPDATE global_catalog_sources SET {assignment} "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        )


@pg
def test_peer_without_live_sources_is_not_hidden(pg_db):
    """An invalid lease with nothing live to hide keeps the TRUE fast path."""
    from crate.db.queries.federation_visibility import (
        clear_hidden_peer_cache,
        hidden_peer_uids,
    )

    empty, tombstoned, stale = (str(uuid.uuid4()) for _ in range(3))
    for node in (empty, tombstoned, stale):
        _cursor(node, "lease_expires_at = NOW() - INTERVAL '2 days'")
    _artist(has_local=False, sources=[("federated", tombstoned)])
    _artist(has_local=False, sources=[("federated", stale)])
    _set_source_state(tombstoned, "source_deleted_at = NOW(), source_stale = TRUE")
    _set_source_state(stale, "source_stale = TRUE")
    clear_hidden_peer_cache()
    assert hidden_peer_uids() == frozenset()


@pg
def test_hidden_set_follows_live_sources_of_an_invalid_lease(pg_db):
    """Gaining a live source hides the peer; losing the last one un-hides it."""
    from crate.db.queries.federation_visibility import (
        clear_hidden_peer_cache,
        hidden_peer_uids,
        load_hidden_peer_uids,
    )

    peer = str(uuid.uuid4())
    _cursor(peer, "lease_revoked_at = NOW()")
    clear_hidden_peer_cache()
    assert hidden_peer_uids() == frozenset()

    _artist(has_local=False, sources=[("federated", peer)])
    # The unmemoised read sees the gain at once; the memo after a clear.
    assert load_hidden_peer_uids() == frozenset({peer})
    clear_hidden_peer_cache()
    assert hidden_peer_uids() == frozenset({peer})

    _set_source_state(peer, "source_deleted_at = NOW(), source_stale = TRUE")
    assert load_hidden_peer_uids() == frozenset()
    clear_hidden_peer_cache()
    assert hidden_peer_uids() == frozenset()


def test_hidden_peer_query_requires_a_live_federated_source():
    """The guard matches the keep predicate's notion of a live source."""
    from crate.db.queries.federation_visibility import HIDDEN_PEERS_SQL

    sql = " ".join(HIDDEN_PEERS_SQL.split())
    assert "EXISTS (SELECT 1 FROM global_catalog_sources live" in sql
    assert "live.node_uid = c.node_uid" in sql
    assert "live.source_kind = 'federated'" in sql
    assert "live.source_deleted_at IS NULL" in sql
    assert "NOT live.source_stale" in sql


def test_read_plane_hidden_peer_query_matches_python():
    """The Go read plane keeps its own copy; both must select the same peers."""
    import re
    from pathlib import Path

    from crate.db.queries.federation_visibility import HIDDEN_PEERS_SQL

    go_source = (
        Path(__file__).resolve().parents[1]
        / "readplane/internal/catalog/global_visibility.go"
    ).read_text()
    match = re.search(r"const hiddenPeersSQL = `([^`]*)`", go_source)
    assert match is not None

    def _normal(sql: str) -> str:
        return " ".join(sql.replace("AS node_uid", "").split())

    assert _normal(match.group(1)) == _normal(HIDDEN_PEERS_SQL)


def test_fragment_is_true_when_nothing_hidden():
    from crate.db.queries.federation_visibility import (
        remote_visibility_sql,
        visibility_params,
    )

    sql = remote_visibility_sql(
        entity_alias="a",
        uid_column="global_artist_uid",
        entity_type="artist",
        hidden=frozenset(),
    )
    assert sql == "TRUE"
    assert visibility_params(frozenset()) == {}
    assert visibility_params(frozenset({"b", "a"})) == {"hidden_peer_uids": ["a", "b"]}


@pg
@pytest.mark.parametrize("form", ["literal", "column"])
def test_fragment_keeps_local_and_other_peer_sources(pg_db, form):
    from crate.db.queries.federation_visibility import (
        remote_visibility_sql,
        visibility_params,
    )
    from crate.db.tx import read_scope

    hidden_peer, ok_peer = str(uuid.uuid4()), str(uuid.uuid4())
    only_hidden = _artist(has_local=False, sources=[("federated", hidden_peer)])
    with_local = _artist(has_local=True, sources=[("federated", hidden_peer)])
    with_visible = _artist(
        has_local=False,
        sources=[("federated", hidden_peer), ("federated", ok_peer)],
    )
    hidden = frozenset({hidden_peer})
    if form == "literal":
        frag = remote_visibility_sql(
            entity_alias="a",
            uid_column="global_artist_uid",
            entity_type="artist",
            hidden=hidden,
        )
        select = (
            f"SELECT global_artist_uid::text FROM global_catalog_artists a WHERE {frag}"
        )
    else:
        frag = remote_visibility_sql(
            entity_alias="a",
            uid_column="global_artist_uid",
            entity_type_column="t.etype",
            hidden=hidden,
        )
        select = (
            "SELECT global_artist_uid::text FROM global_catalog_artists a, "
            f"(SELECT 'artist'::text AS etype) t WHERE {frag}"
        )
    with read_scope() as session:
        kept = set(session.execute(text(select), visibility_params(hidden)).scalars())
    assert only_hidden not in kept
    assert {with_local, with_visible} <= kept


def test_identifiers_are_validated():
    from crate.db.queries.federation_visibility import remote_visibility_sql

    h = frozenset({"x"})
    ok = {"entity_alias": "a", "uid_column": "global_artist_uid", "hidden": h}
    with pytest.raises(ValueError):
        remote_visibility_sql(**{**ok, "entity_alias": "a; DROP"}, entity_type="artist")
    with pytest.raises(ValueError):
        remote_visibility_sql(**{**ok, "uid_column": "x y"}, entity_type="artist")
    with pytest.raises(ValueError):
        remote_visibility_sql(**ok, entity_type="playlist")
    with pytest.raises(ValueError):
        remote_visibility_sql(**ok)  # neither
    with pytest.raises(ValueError):
        remote_visibility_sql(**ok, entity_type="artist", entity_type_column="d.t")
    for bad in ("d.t; --", "a.b.c", "1x", "d t"):
        with pytest.raises(ValueError):
            remote_visibility_sql(**ok, entity_type_column=bad)
    assert "vis.entity_type = document.entity_type" in remote_visibility_sql(
        **ok, entity_type_column="document.entity_type"
    )
    assert "vis.entity_type = 'artist'" in remote_visibility_sql(
        **ok, entity_type="artist"
    )


def test_memo_ttl(monkeypatch):
    from crate.db.queries import federation_visibility as fv

    now = [100.0]
    calls = []

    class _S:
        def execute(self, *_a, **_k):
            calls.append(1)

            class _R:
                def scalars(self_):
                    return [f"n{len(calls)}"]

            return _R()

    monkeypatch.setattr(fv, "_monotonic", lambda: now[0])
    fv.clear_hidden_peer_cache()
    assert fv.hidden_peer_uids(session=_S()) == frozenset({"n1"})
    now[0] += fv.HIDDEN_PEERS_TTL_S - 1
    assert fv.hidden_peer_uids(session=_S()) == frozenset({"n1"})
    assert len(calls) == 1
    now[0] += 2
    assert fv.hidden_peer_uids(session=_S()) == frozenset({"n2"})
    fv.clear_hidden_peer_cache()
    assert fv.hidden_peer_uids(session=_S()) == frozenset({"n3"})
    fv.clear_hidden_peer_cache()


def test_source_skip_is_empty_when_nothing_hidden_and_null_safe_otherwise():
    from crate.db.queries.federation_visibility import hidden_source_skip_sql

    assert hidden_source_skip_sql(source_alias="src", hidden=frozenset()) == ""
    clause = hidden_source_skip_sql(source_alias="src", hidden=frozenset({"p"}))
    assert clause == (
        "AND (src.node_uid IS NULL "
        "OR src.node_uid <> ALL(CAST(:hidden_peer_uids AS uuid[])))"
    )
    with pytest.raises(ValueError):
        hidden_source_skip_sql(source_alias="src; DROP", hidden=frozenset({"p"}))


def test_clear_during_an_in_flight_load_is_not_overwritten(monkeypatch):
    """A load that started before a clear must not repopulate the memo (I1)."""
    from crate.db.queries import federation_visibility as fv

    loads = []

    class _S:
        def execute(self, *_a, **_k):
            loads.append(1)
            if len(loads) == 1:
                # A lease transition lands while this load reads the old state.
                fv.clear_hidden_peer_cache()

            class _R:
                def scalars(self_):
                    return [f"n{len(loads)}"]

            return _R()

    monkeypatch.setattr(fv, "_monotonic", lambda: 100.0)
    fv.clear_hidden_peer_cache()
    # The stale read is still returned to its caller ...
    assert fv.hidden_peer_uids(session=_S()) == frozenset({"n1"})
    # ... but not memoised: the next caller reloads.
    assert fv.hidden_peer_uids(session=_S()) == frozenset({"n2"})
    assert fv.hidden_peer_uids(session=_S()) == frozenset({"n2"})
    assert len(loads) == 2
    fv.clear_hidden_peer_cache()
