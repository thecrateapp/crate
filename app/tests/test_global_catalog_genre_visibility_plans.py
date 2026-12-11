"""Genre list and detail stay exact and scan their CTEs once (FED4b, B1/B2).

Hiding a peer must only remove what it alone contributes. A seeded world is
read twice: once with the peer hidden, once with the hidden-only entities
removed and nothing hidden (the unfiltered SQL). Both reads must match row
for row. The plan tests pin the fix for B1: the membership CTE was rescanned
per genre and per artist, so the genre list never finished at 150K rows.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

N_ARTISTS = 240
ALBUMS_PER_ARTIST = 3
TRACKS_PER_ALBUM = 4


@pytest.fixture(autouse=True)
def _fresh_hidden_cache():
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    clear_hidden_peer_cache()
    yield
    clear_hidden_peer_cache()


# Source mix per entity, by ``kind`` (an index modulo 6):
#   0 local only           1 visible peer only     2 hidden peer only
#   3 hidden + visible     4 local + hidden peer   5 hidden + stale visible
# Kinds 2 and 5 are hidden-only: no local copy and no live visible source.
_SEED_SQL = """
WITH local_artists AS (
    INSERT INTO library_artists (name, slug, listeners, spotify_popularity)
    SELECT 'Seed Local ' || i, 'seed-local-' || i,
           NULLIF((i * 37) % 900, 0), NULLIF((i * 11) % 100, 0)
    FROM generate_series(1, :n_artists) i
    WHERE i % 6 IN (0, 4)
    RETURNING id, name
),
artists AS (
    INSERT INTO global_catalog_artists
        (global_artist_uid, canonical_name, sort_name, normalized_name,
         has_local, has_remote, source_count, has_photo, local_artist_id)
    SELECT md5('artist-' || i)::uuid,
           'Seed Artist ' || lpad(((i * 7919) % 1000)::text, 4, '0'),
           'seed artist ' || i, 'seed artist ' || i,
           i % 6 IN (0, 4), i % 6 <> 0, 1 + i % 3, i % 5 <> 0,
           (SELECT id FROM local_artists la WHERE la.name = 'Seed Local ' || i)
    FROM generate_series(1, :n_artists) i
    RETURNING global_artist_uid
),
albums AS (
    INSERT INTO global_catalog_albums
        (global_album_uid, global_artist_uid, canonical_name, normalized_name,
         artist_name, year, has_local, has_remote, source_count, track_count,
         has_cover)
    SELECT md5('album-' || i || '-' || k)::uuid, md5('artist-' || i)::uuid,
           'Seed Album ' || i || '-' || k, 'seed album ' || i || '-' || k,
           'Seed Artist ' || i, (1970 + (i + k) % 50)::text,
           (i + k) % 6 IN (0, 4), (i + k) % 6 <> 0, 1, :tracks_per_album,
           (i + k) % 2 = 0
    FROM generate_series(1, :n_artists) i,
         generate_series(1, :albums_per_artist) k
    WHERE EXISTS (SELECT 1 FROM artists)
    RETURNING global_album_uid
)
INSERT INTO global_catalog_tracks
    (global_track_uid, global_album_uid, global_artist_uid, canonical_title,
     normalized_title, artist_name, album_name, track_number, has_local,
     has_remote, source_count)
SELECT md5('track-' || i || '-' || k || '-' || t)::uuid,
       md5('album-' || i || '-' || k)::uuid, md5('artist-' || i)::uuid,
       'Seed Track ' || t, 'seed track ' || t, 'Seed Artist ' || i,
       'Seed Album ' || i || '-' || k, t,
       (i + k + t) % 6 IN (0, 4), (i + k + t) % 6 <> 0, 1
FROM generate_series(1, :n_artists) i,
     generate_series(1, :albums_per_artist) k,
     generate_series(1, :tracks_per_album) t
WHERE EXISTS (SELECT 1 FROM albums)
"""

_SOURCES_SQL = """
WITH entities AS (
    SELECT 'artist' AS entity_type, md5('artist-' || i)::uuid AS uid, i % 6 AS kind
    FROM generate_series(1, :n_artists) i
    UNION ALL
    SELECT 'album', md5('album-' || i || '-' || k)::uuid, (i + k) % 6
    FROM generate_series(1, :n_artists) i, generate_series(1, :albums_per_artist) k
    UNION ALL
    SELECT 'track', md5('track-' || i || '-' || k || '-' || t)::uuid, (i + k + t) % 6
    FROM generate_series(1, :n_artists) i,
         generate_series(1, :albums_per_artist) k,
         generate_series(1, :tracks_per_album) t
),
wanted AS (
    SELECT entity_type, uid, CAST(:visible AS uuid) AS node_uid, kind = 5 AS stale
    FROM entities WHERE kind IN (1, 3, 5)
    UNION ALL
    SELECT entity_type, uid, CAST(:hidden AS uuid), false
    FROM entities WHERE kind IN (2, 3, 4, 5)
)
INSERT INTO global_catalog_sources
    (entity_type, global_entity_uid, source_kind, node_uid, remote_entity_uid,
     match_key, source_stale)
SELECT entity_type, uid, 'federated', node_uid,
       'r-' || md5(entity_type || uid::text || node_uid::text),
       'mk-' || md5(entity_type || uid::text || node_uid::text), stale
FROM wanted
"""

# Scores vary so every ORDER BY key of the genre queries takes part. A second,
# weaker membership per artist adds ties and sub-threshold rows.
_MEMBERSHIP_SQL = """
WITH genres AS (
    SELECT ARRAY_AGG(global_genre_uid ORDER BY slug) AS uids, COUNT(*)::int AS n
    FROM genre_taxonomy_nodes
    WHERE taxonomy_id = 'crate-core' AND origin = 'core'
),
rows AS (
    SELECT 'artist' AS entity_type, md5('artist-' || i)::uuid AS uid,
           g.uids[1 + (i * 7) % g.n] AS genre, i AS seed
    FROM generate_series(1, :n_artists) i, genres g
    UNION ALL
    SELECT 'artist', md5('artist-' || i)::uuid, g.uids[1 + (i * 13 + 5) % g.n], i + 3
    FROM generate_series(1, :n_artists) i, genres g
    UNION ALL
    SELECT 'album', md5('album-' || i || '-' || k)::uuid,
           g.uids[1 + (i * 7 + k) % g.n], i + k
    FROM generate_series(1, :n_artists) i,
         generate_series(1, :albums_per_artist) k, genres g
    UNION ALL
    SELECT 'track', md5('track-' || i || '-' || k || '-' || t)::uuid,
           g.uids[1 + (i * 7 + k + t) % g.n], i + k + t
    FROM generate_series(1, :n_artists) i,
         generate_series(1, :albums_per_artist) k,
         generate_series(1, :tracks_per_album) t, genres g
)
INSERT INTO global_catalog_entity_genres
    (entity_type, global_entity_uid, global_genre_uid, direct_score,
     aggregate_score, supporting_source_count, supporting_node_count)
SELECT entity_type, uid, genre, (seed % 7) / 10.0, 0.6 + (seed % 5) / 10.0,
       seed % 4, seed % 3
FROM rows
ON CONFLICT DO NOTHING
"""


def _cursor(node_uid: str, assignment: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors (node_uid) "
                "VALUES (CAST(:uid AS uuid)) ON CONFLICT (node_uid) DO NOTHING"
            ),
            {"uid": node_uid},
        )
        session.execute(
            text(
                f"UPDATE federation_catalog_cursors SET {assignment} "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        )


def _seed_world() -> dict[str, str]:
    from crate.db.tx import transaction_scope

    hidden, visible = str(uuid.uuid4()), str(uuid.uuid4())
    _cursor(hidden, "lease_revoked_at = NOW()")
    _cursor(visible, "lease_expires_at = NOW() + INTERVAL '1 hour'")
    params = {
        "n_artists": N_ARTISTS,
        "albums_per_artist": ALBUMS_PER_ARTIST,
        "tracks_per_album": TRACKS_PER_ALBUM,
        "hidden": hidden,
        "visible": visible,
    }
    with transaction_scope() as session:
        session.execute(text(_SEED_SQL), params)
        session.execute(text(_SOURCES_SQL), params)
        session.execute(text(_MEMBERSHIP_SQL), params)
    with transaction_scope() as session:
        for table in (
            "global_catalog_artists",
            "global_catalog_albums",
            "global_catalog_tracks",
            "global_catalog_sources",
            "global_catalog_entity_genres",
            "library_artists",
        ):
            session.execute(text(f"ANALYZE {table}"))
    return {"hidden": hidden, "visible": visible}


_HIDDEN_ONLY = {
    "artist": ("global_catalog_artists", "global_artist_uid"),
    "album": ("global_catalog_albums", "global_album_uid"),
    "track": ("global_catalog_tracks", "global_track_uid"),
}


def _hidden_only_sql(entity_type: str, hidden: str) -> str:
    table, uid = _HIDDEN_ONLY[entity_type]
    return (
        f"SELECT e.{uid} FROM {table} e WHERE NOT e.has_local AND NOT EXISTS ("
        "SELECT 1 FROM global_catalog_sources s "
        f"WHERE s.entity_type = '{entity_type}' AND s.global_entity_uid = e.{uid} "
        "AND s.source_kind = 'federated' AND s.source_deleted_at IS NULL "
        f"AND NOT s.source_stale AND s.node_uid <> CAST('{hidden}' AS uuid))"
    )


def _drop_hidden_only_content(hidden: str) -> None:
    """Remove what only ``hidden`` contributes, then make the peer visible.

    Hidden-only tracks and albums go; hidden-only artists keep their row (a
    visible album still names its artist) but lose their genre memberships.
    Stored album track counts drop by the removed tracks, as the hidden read
    subtracts them.
    """
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        tracks = _hidden_only_sql("track", hidden)
        session.execute(
            text(
                "UPDATE global_catalog_albums a SET track_count = a.track_count - c.n "
                "FROM (SELECT global_album_uid, COUNT(*) AS n "
                f"FROM global_catalog_tracks WHERE global_track_uid IN ({tracks}) "
                "GROUP BY global_album_uid) c "
                "WHERE c.global_album_uid = a.global_album_uid"
            )
        )
        for entity_type in ("track", "album", "artist"):
            session.execute(
                text(
                    "DELETE FROM global_catalog_entity_genres "
                    f"WHERE entity_type = '{entity_type}' "
                    f"AND global_entity_uid IN ({_hidden_only_sql(entity_type, hidden)})"
                )
            )
        session.execute(
            text(
                f"DELETE FROM global_catalog_tracks WHERE global_track_uid IN ({tracks})"
            )
        )
        session.execute(
            text(
                "DELETE FROM global_catalog_albums "
                f"WHERE global_album_uid IN ({_hidden_only_sql('album', hidden)})"
            )
        )
    _cursor(
        hidden, "lease_revoked_at = NULL, lease_expires_at = NOW() + INTERVAL '1 hour'"
    )
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache

    clear_hidden_peer_cache()


def _busiest_genre_slugs(limit: int = 6) -> list[str]:
    from crate.db.queries.global_catalog import list_global_catalog_genres

    genres = list_global_catalog_genres()
    return [g["canonical_slug"] for g in genres[:limit]]


def _read_everything(slugs: list[str]) -> dict:
    from crate.db.queries.global_catalog import (
        get_global_genre_detail,
        list_global_catalog_genres,
    )

    return {
        "list": list_global_catalog_genres(),
        "detail": {slug: get_global_genre_detail(slug) for slug in slugs},
    }


@pg
def test_hiding_a_peer_equals_removing_what_only_it_contributes(pg_db):
    from crate.db.queries.federation_visibility import hidden_peer_uids

    world = _seed_world()
    assert hidden_peer_uids() == frozenset({world["hidden"]})
    slugs = _busiest_genre_slugs()
    hidden_read = _read_everything(slugs)

    # The world is mixed: hiding the peer must change something.
    from crate.db.tx import read_scope

    with read_scope() as session:
        removed = session.execute(
            text(
                f"SELECT COUNT(*) FROM ({_hidden_only_sql('artist', world['hidden'])}) x"
            )
        ).scalar_one()
    assert removed > 0

    _drop_hidden_only_content(world["hidden"])
    assert hidden_peer_uids() == frozenset()
    visible_read = _read_everything(slugs)

    assert hidden_read["list"] == visible_read["list"]
    for slug in slugs:
        hidden_detail = hidden_read["detail"][slug]
        visible_detail = visible_read["detail"][slug]
        assert hidden_detail is not None
        assert hidden_detail["artists"], slug
        assert hidden_detail == visible_detail, slug
    # Counts, top artists and order all took part in the comparison.
    top = [g for g in hidden_read["list"] if g["top_artists"]]
    assert top and all(len(g["top_artists"]) <= 3 for g in top)
    assert any(g["artist_count"] and g["album_count"] for g in hidden_read["list"])


def _orphan_world() -> dict[str, str]:
    """One entity with no live source anywhere, one dangling membership."""
    from crate.db.tx import transaction_scope

    world = _seed_world()
    genre_slug = "death-metal"
    orphan = str(uuid.uuid4())
    dangling = str(uuid.uuid4())
    with transaction_scope() as session:
        genre = session.execute(
            text(
                "SELECT global_genre_uid::text FROM genre_taxonomy_nodes "
                "WHERE taxonomy_id = 'crate-core' AND slug = :slug AND origin = 'core'"
            ),
            {"slug": genre_slug},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO global_catalog_artists (global_artist_uid, canonical_name, "
                "sort_name, normalized_name, has_local, has_remote, source_count) "
                "VALUES (CAST(:uid AS uuid), 'Orphan', 'orphan', 'orphan', false, "
                "true, 1)"
            ),
            {"uid": orphan},
        )
        session.execute(
            text(
                "INSERT INTO global_catalog_sources (entity_type, global_entity_uid, "
                "source_kind, node_uid, remote_entity_uid, match_key, source_stale) "
                "VALUES ('artist', CAST(:uid AS uuid), 'federated', "
                "CAST(:node AS uuid), 'r-orphan', 'mk-orphan', true)"
            ),
            {"uid": orphan, "node": world["visible"]},
        )
        for uid in (orphan, dangling):
            session.execute(
                text(
                    "INSERT INTO global_catalog_entity_genres (entity_type, "
                    "global_entity_uid, global_genre_uid, direct_score, "
                    "aggregate_score, supporting_source_count, supporting_node_count) "
                    "VALUES ('artist', CAST(:uid AS uuid), CAST(:g AS uuid), 1, 1, 9, 9)"
                ),
                {"uid": uid, "g": genre},
            )
    return {**world, "orphan": orphan, "dangling": dangling, "slug": genre_slug}


@pg
def test_entities_without_live_sources_follow_the_hidden_predicate(pg_db):
    """Pins FED4b's semantics: while any peer is hidden, an entity needs a local
    copy or a live visible source, and a membership needs its canonical row."""
    from crate.db.queries.federation_visibility import clear_hidden_peer_cache
    from crate.db.queries.global_catalog import (
        get_global_genre_detail,
        list_global_catalog_genres,
    )

    world = _orphan_world()

    def _summary():
        return next(
            g
            for g in list_global_catalog_genres()
            if g["canonical_slug"] == world["slug"]
        )

    hidden_summary = _summary()
    hidden_detail = get_global_genre_detail(world["slug"])
    assert "Orphan" not in hidden_summary["top_artists"]
    assert world["orphan"] not in {
        a["global_artist_uid"] for a in hidden_detail["artists"]
    }

    _cursor(
        world["hidden"],
        "lease_revoked_at = NULL, lease_expires_at = NOW() + INTERVAL '1 hour'",
    )
    clear_hidden_peer_cache()
    open_summary = _summary()
    open_detail = get_global_genre_detail(world["slug"])
    # Unfiltered: the orphan is listed and the dangling membership is counted.
    assert open_summary["top_artists"][0] == "Orphan"
    assert world["orphan"] in {a["global_artist_uid"] for a in open_detail["artists"]}
    assert open_summary["artist_count"] >= hidden_summary["artist_count"] + 2


# --- Plan shape (B1) -------------------------------------------------------


def _plan_nodes(node: dict, rescanned: bool = False):
    """Yield (node, rescanned): whether the node can run more than once.

    A node runs more than once when it sits on the inner side of a nested
    loop, under a Memoize, or inside a correlated (non-hashed) SubPlan.
    """
    yield node, rescanned
    for child in node.get("Plans", []) or []:
        child_rescanned = rescanned
        if (
            node.get("Node Type") == "Nested Loop"
            and child.get("Parent Relationship") == "Inner"
        ):
            child_rescanned = True
        if node.get("Node Type") == "Memoize":
            child_rescanned = True
        if child.get("Parent Relationship") == "SubPlan" and not str(
            child.get("Subplan Name") or ""
        ).startswith("hashed"):
            child_rescanned = True
        yield from _plan_nodes(child, child_rescanned)


# CTEs holding at most one row per genre may be probed per genre; every CTE
# holding memberships must be read exactly once.
_PER_GENRE_CTES = frozenset(
    {
        "genre_counts",
        "top_artists",
        "related_genres",
        "related_counts",
        "related_top_artist",
    }
)


def _rescanned_ctes(statement, params: dict) -> list[str]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        plan = session.execute(
            text("EXPLAIN (FORMAT JSON) " + str(statement)), params
        ).scalar_one()
    root = plan[0]["Plan"]
    return sorted(
        {
            str(node.get("CTE Name"))
            for node, rescanned in _plan_nodes(root)
            if rescanned and node.get("Node Type") == "CTE Scan"
        }
    )


def _genre_statements(hidden: frozenset[str]):
    from crate.db.queries import global_catalog as gc

    return {
        "list": gc._global_genres_sql(hidden),
        "artists": gc._global_genre_artists_sql(hidden),
        "albums": gc._global_genre_albums_sql(hidden),
        "related": gc._global_genre_related_sql(hidden),
    }


@pg
@pytest.mark.parametrize("hide", [True, False], ids=["peer-hidden", "nothing-hidden"])
@pytest.mark.parametrize("statement", ["list", "artists", "albums", "related"])
def test_genre_statements_scan_each_cte_once(pg_db, hide, statement):
    from crate.db.queries.federation_visibility import visibility_params
    from crate.db.tx import read_scope

    world = _seed_world()
    hidden = frozenset({world["hidden"]}) if hide else frozenset()
    with read_scope() as session:
        genre = session.execute(
            text(
                "SELECT global_genre_uid::text FROM genre_taxonomy_nodes "
                "WHERE taxonomy_id = 'crate-core' AND slug = 'rock'"
            )
        ).scalar_one()
    params = {"global_genre_uid": genre, **visibility_params(hidden)}
    sql = _genre_statements(hidden)[statement]
    rescanned = set(_rescanned_ctes(sql, params))
    assert rescanned <= _PER_GENRE_CTES, sorted(rescanned - _PER_GENRE_CTES)
