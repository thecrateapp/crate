"""The multi-seed bliss query answers each seed through the HNSW index (AA6).

An artist station in POST /api/me/device/queue spent 5.1 of 5.3 s in this
query when it ranked every analysed track for every seed with ROW_NUMBER().
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from crate.db.queries import bliss_similarity_candidates as candidates


def _session(previous=("40", "off")):
    session = MagicMock()
    rows = MagicMock()
    rows.mappings.return_value.all.return_value = [
        {"seed_path": "/a.flac", "track_id": 7, "path": "/b.flac", "seed_rank": 1}
    ]

    def execute(statement, parameters=None):
        sql = str(statement).lower()
        if "current_setting" in sql:
            snapshot = MagicMock()
            snapshot.mappings.return_value.one.return_value = {
                "ef_search": previous[0],
                "iterative_scan": previous[1],
            }
            return snapshot
        return rows

    session.execute.side_effect = execute
    return session


def _statements(session) -> list[str]:
    return [str(call.args[0]).strip() for call in session.execute.call_args_list]


def test_each_seed_is_a_bounded_nearest_neighbour_scan():
    sql = " ".join(candidates._MULTI_SEED_SQL.split())

    assert "CROSS JOIN LATERAL" in sql
    assert (
        "ORDER BY t.bliss_embedding <=> s.seed_bliss_embedding ASC "
        "LIMIT :per_seed_limit"
    ) in sql
    # The rank is computed over each seed's bounded rows, never the full join.
    assert "seed_rank <= :per_seed_limit" not in sql
    assert "ORDER BY n.seed_distance ASC, n.track_id ASC" in sql


def test_hnsw_scan_settings_precede_the_query_and_are_restored():
    session = _session(previous=("64", "relaxed_order"))

    rows = candidates.get_multi_seed_bliss_candidates(
        session=session,
        bliss_seed_paths=["/a.flac"],
        all_seed_paths=["/a.flac"],
        per_seed_limit=150,
    )

    assert rows == [
        {"seed_path": "/a.flac", "track_id": 7, "path": "/b.flac", "seed_rank": 1}
    ]
    statements = _statements(session)
    ann = next(i for i, sql in enumerate(statements) if "<=>" in sql)
    assert statements.index("SET LOCAL hnsw.ef_search = 150") < ann
    assert statements.index("SET LOCAL hnsw.iterative_scan = strict_order") < ann
    restore = session.execute.call_args_list[-1]
    assert "set_config" in str(restore.args[0])
    assert restore.args[1] == {"ef_search": "64", "iterative_scan": "relaxed_order"}


def test_ef_search_is_bounded():
    session = _session()

    candidates.get_multi_seed_bliss_candidates(
        session=session,
        bliss_seed_paths=["/a.flac"],
        all_seed_paths=["/a.flac"],
        per_seed_limit=5000,
    )

    assert "SET LOCAL hnsw.ef_search = 1000" in _statements(session)


def test_no_seeds_makes_no_query():
    session = _session()

    assert (
        candidates.get_multi_seed_bliss_candidates(
            session=session,
            bliss_seed_paths=[],
            all_seed_paths=["/a.flac"],
            per_seed_limit=10,
        )
        == []
    )
    session.execute.assert_not_called()


def _has_pgvector() -> bool:
    from sqlalchemy import text

    from crate.db.tx import read_scope

    with read_scope() as session:
        return bool(
            session.execute(
                text("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector')")
            ).scalar()
        )


def test_each_seed_gets_its_nearest_playable_tracks_in_order(pg_db):
    from tests.test_bliss_queries import (
        _insert_album,
        _insert_artist,
        _insert_track,
        _quarantine_album,
        _set_bliss_embedding,
    )

    if not _has_pgvector():
        pytest.skip("pgvector extension not available")

    def vec(*head: float) -> list[float]:
        return [*head, *([0.0] * (20 - len(head)))]

    _insert_artist(pg_db, "Seeds")
    album = _insert_album(pg_db, "Seeds", "Seeds", "/music/Seeds/Seeds")
    seed_a = "/music/Seeds/Seeds/01 - A.flac"
    seed_b = "/music/Seeds/Seeds/02 - B.flac"
    for title, path, embedding in (
        ("A", seed_a, vec(1.0, 0.0)),
        ("B", seed_b, vec(0.0, 1.0)),
        ("Near A", "/music/Seeds/Seeds/03.flac", vec(1.0, 0.1)),
        ("Mid A", "/music/Seeds/Seeds/04.flac", vec(1.0, 0.5)),
        ("Near B", "/music/Seeds/Seeds/05.flac", vec(0.1, 1.0)),
    ):
        _set_bliss_embedding(
            _insert_track(pg_db, album, "Seeds", "Seeds", title, path), embedding
        )
    _insert_artist(pg_db, "Hidden")
    hidden = _insert_album(pg_db, "Hidden", "Hidden", "/music/Hidden/Hidden")
    _set_bliss_embedding(
        _insert_track(
            pg_db, hidden, "Hidden", "Hidden", "Twin", "/music/Hidden/Hidden/1.flac"
        ),
        vec(1.0, 0.0),
    )
    _quarantine_album(hidden)

    rows = candidates.get_multi_seed_bliss_candidates(
        bliss_seed_paths=[seed_a, seed_b],
        all_seed_paths=[seed_a, seed_b],
        per_seed_limit=2,
    )

    by_seed: dict[str, list[tuple[int, str]]] = {}
    for row in rows:
        by_seed.setdefault(row["seed_path"], []).append(
            (row["seed_rank"], row["title"])
        )
    # Seeds never list each other or the quarantined twin; ranks follow distance.
    assert sorted(by_seed[seed_a]) == [(1, "Near A"), (2, "Mid A")]
    assert sorted(by_seed[seed_b])[0] == (1, "Near B")
    assert all(title not in {"A", "B", "Twin"} for _, title in by_seed[seed_b])
    assert "seed_distance" not in rows[0]
