"""Genre tiles for Home: canonical taxonomy genres with artist count and cover."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import nullcontext

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.queries.browse_artist_filters import MIN_GENRE_MEMBERSHIP_SCORE
from crate.db.tx import read_scope
from crate.genre_taxonomy import get_genre_display_name

# Only core crate-core nodes: the Listen genre page (`GET /api/catalog/genres/{slug}`,
# `get_global_genre_detail`) opens nothing else, so any other node would be a dead tile.
# Nodes without a library artist are dropped too: the local-fallback page has no raw
# genre to open for them.
# Members and cover fallback mirror `get_browse_filter_genres`: raw genres reached through
# the node's aliases, artists at or above the membership bar, the strongest member's
# background when the node has no cover of its own.
# TEST_GAP: the EXPLAIN ANALYZE on production-shaped data (138K tracks, ~1K artists) is
# still pending; the pg_db tests only cover correctness on a tiny library.
_GENRE_TILES_SQL = text("""
    WITH node AS (
        SELECT tn.id, tn.slug, NULLIF(btrim(tn.name), '') AS name,
               NULLIF(tn.cover_path, '') AS cover_path
        FROM genre_taxonomy_nodes tn
        WHERE tn.slug = ANY(:slugs)
          AND tn.taxonomy_id = 'crate-core'
          AND tn.origin = 'core'
    ),
    member AS (
        SELECT DISTINCT ON (node.id, la.id)
            node.id AS node_id,
            la.id AS artist_id,
            la.name,
            COALESCE(ag.weight, 0) AS weight,
            COALESCE(la.listeners, 0) AS listeners,
            COALESCE(la.lastfm_playcount, 0) AS playcount,
            COALESCE(la.album_count, 0) AS album_count
        FROM node
        JOIN genre_taxonomy_aliases gta ON gta.genre_id = node.id
        JOIN genres g ON g.slug = gta.alias_slug
        JOIN artist_genres ag ON ag.genre_id = g.id
        JOIN library_artists la ON la.name = ag.artist_name
        WHERE COALESCE(ag.weight, 0) >= :min_membership_score
        ORDER BY node.id, la.id, COALESCE(ag.weight, 0) DESC
    )
    SELECT
        node.slug,
        node.name,
        node.cover_path,
        COUNT(member.artist_id) AS artist_count,
        (ARRAY_AGG(
            member.artist_id
            ORDER BY member.weight DESC, member.listeners DESC, member.playcount DESC,
                     member.album_count DESC, member.name ASC
        ) FILTER (WHERE member.artist_id IS NOT NULL))[1] AS top_artist_id
    FROM node
    LEFT JOIN member ON member.node_id = node.id
    GROUP BY node.slug, node.name, node.cover_path
    HAVING COUNT(member.artist_id) > 0
""")


def genre_tiles(
    slugs: Sequence[str], *, session: Session | None = None
) -> dict[str, dict]:
    """Tiles for the canonical genres among ``slugs`` that have library artists.

    Unknown slugs and genres without a member artist are omitted.

    Each tile is ``{kind: "genre", slug, name, artist_count, cover_url, top_artist_ids}``,
    the same shape as the scene and label tiles. One query for every slug.
    """
    wanted = [str(slug) for slug in dict.fromkeys(slugs) if slug]
    if not wanted:
        return {}
    scope = nullcontext(session) if session is not None else read_scope()
    with scope as current:
        rows = (
            current.execute(
                _GENRE_TILES_SQL,
                {"slugs": wanted, "min_membership_score": MIN_GENRE_MEMBERSHIP_SCORE},
            )
            .mappings()
            .all()
        )
    return {
        row["slug"]: {
            "kind": "genre",
            "slug": row["slug"],
            "name": row["name"] or get_genre_display_name(row["slug"]),
            "artist_count": int(row["artist_count"] or 0),
            "cover_url": _cover_url(row),
            "top_artist_ids": [],
        }
        for row in rows
    }


def _cover_url(row) -> str | None:
    if row["cover_path"]:
        return f"/api/genres/{row['slug']}/cover?size=640&format=webp"
    if row["top_artist_id"] is not None:
        return f"/api/artists/{row['top_artist_id']}/background?size=640&format=webp"
    return None


__all__ = ["genre_tiles"]
