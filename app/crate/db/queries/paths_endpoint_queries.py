"""Endpoint and label queries for music paths."""

from __future__ import annotations

from sqlalchemy import text

from crate.db.queries.paths_shared import _canonical_reference_params
from crate.db.tx import optional_scope
from crate.genre_facets import ARTIST_FACET_DIMENSIONS


def _facet_reference(value: str) -> tuple[str, str] | None:
    dimension, separator, slug = str(value).partition(":")
    if not separator or dimension not in ARTIST_FACET_DIMENSIONS or not slug:
        return None
    return dimension, slug


def fetch_bliss_vectors_for_endpoint(
    endpoint_type: str, value: str, *, session=None
) -> list[list[float]]:
    with optional_scope(session) as s:
        if endpoint_type == "track":
            row = (
                s.execute(
                    text(
                        """
                    SELECT bliss_vector
                    FROM library_tracks
                    WHERE bliss_vector IS NOT NULL
                      AND (
                        id = CAST(:reference_id AS bigint)
                        OR entity_uid = CAST(:reference_uid AS uuid)
                      )
                    ORDER BY
                      CASE
                        WHEN id = CAST(:reference_id AS bigint) THEN 0
                        ELSE 1
                      END
                    LIMIT 1
                    """
                    ),
                    _canonical_reference_params(value),
                )
                .mappings()
                .first()
            )
            return [list(row["bliss_vector"])] if row else []

        if endpoint_type == "album":
            rows = (
                s.execute(
                    text(
                        """
                    SELECT bliss_vector FROM library_tracks
                    WHERE bliss_vector IS NOT NULL
                      AND album_id IN (
                        SELECT id
                        FROM library_albums
                        WHERE CAST(id AS text) = :value
                           OR (entity_uid IS NOT NULL AND CAST(entity_uid AS text) = :value)
                      )
                    """
                    ),
                    {"value": value},
                )
                .mappings()
                .all()
            )
            return [list(r["bliss_vector"]) for r in rows]

        if endpoint_type == "artist":
            rows = (
                s.execute(
                    text(
                        """
                    SELECT t.bliss_vector
                    FROM library_tracks t
                    JOIN library_albums a ON a.id = t.album_id
                    WHERE a.artist = (
                        SELECT name
                        FROM library_artists
                        WHERE CAST(id AS text) = :value
                           OR (entity_uid IS NOT NULL AND CAST(entity_uid AS text) = :value)
                        ORDER BY
                          CASE
                            WHEN CAST(id AS text) = :value THEN 0
                            ELSE 1
                          END
                        LIMIT 1
                    )
                    AND t.bliss_vector IS NOT NULL
                    LIMIT 20
                    """
                    ),
                    {"value": value},
                )
                .mappings()
                .all()
            )
            return [list(r["bliss_vector"]) for r in rows]

        if endpoint_type == "genre":
            rows = (
                s.execute(
                    text(
                        """
                    SELECT t.bliss_vector
                    FROM library_tracks t
                    JOIN library_albums a ON a.id = t.album_id
                    JOIN artist_genres ag ON ag.artist_name = a.artist
                    JOIN genres g ON g.id = ag.genre_id
                    WHERE g.slug = :slug AND t.bliss_vector IS NOT NULL
                    ORDER BY ag.weight DESC
                    LIMIT 30
                    """
                    ),
                    {"slug": value},
                )
                .mappings()
                .all()
            )
            return [list(r["bliss_vector"]) for r in rows]

        if endpoint_type == "facet":
            reference = _facet_reference(value)
            if not reference:
                return []
            dimension, slug = reference
            rows = (
                s.execute(
                    text("""
                    WITH artist_vectors AS (
                        SELECT artist.id AS artist_id, t.bliss_vector,
                               ROW_NUMBER() OVER (
                                   PARTITION BY artist.id
                                   ORDER BY COALESCE(t.lastfm_playcount, 0) DESC, t.id
                               ) AS artist_track_rank
                        FROM artist_facet_assignments f
                        JOIN library_artists artist ON artist.id = f.artist_id
                        JOIN library_albums album ON album.artist = artist.name
                        JOIN library_tracks t ON t.album_id = album.id
                        WHERE f.dimension = :dimension
                          AND f.slug = COALESCE((
                              SELECT canonical.slug
                              FROM genre_taxonomy_facet_aliases alias
                              JOIN genre_taxonomy_facet_values canonical
                                ON canonical.id = alias.facet_id
                              WHERE alias.dimension = :dimension
                                AND alias.alias_slug = :slug
                              LIMIT 1
                          ), :slug)
                          AND t.bliss_vector IS NOT NULL
                    )
                    SELECT bliss_vector FROM artist_vectors
                    WHERE artist_track_rank <= 3
                    ORDER BY artist_id
                    LIMIT 200
                """),
                    {"dimension": dimension, "slug": slug},
                )
                .mappings()
                .all()
            )
            return [list(row["bliss_vector"]) for row in rows]

    return []


def resolve_endpoint_label(endpoint_type: str, value: str, *, session=None) -> str:
    with optional_scope(session) as s:
        if endpoint_type == "track":
            row = (
                s.execute(
                    text(
                        """
                    SELECT title, artist
                    FROM library_tracks
                    WHERE id = CAST(:reference_id AS bigint)
                       OR entity_uid = CAST(:reference_uid AS uuid)
                    ORDER BY
                      CASE
                        WHEN id = CAST(:reference_id AS bigint) THEN 0
                        ELSE 1
                      END
                    LIMIT 1
                    """
                    ),
                    _canonical_reference_params(value),
                )
                .mappings()
                .first()
            )
            return f"{row['title']} — {row['artist']}" if row else value

        if endpoint_type == "album":
            row = (
                s.execute(
                    text(
                        """
                    SELECT name, artist
                    FROM library_albums
                    WHERE CAST(id AS text) = :value
                       OR (entity_uid IS NOT NULL AND CAST(entity_uid AS text) = :value)
                    ORDER BY
                      CASE
                        WHEN CAST(id AS text) = :value THEN 0
                        ELSE 1
                      END
                    LIMIT 1
                    """
                    ),
                    {"value": value},
                )
                .mappings()
                .first()
            )
            return f"{row['name']} — {row['artist']}" if row else value

        if endpoint_type == "artist":
            row = (
                s.execute(
                    text(
                        """
                    SELECT name
                    FROM library_artists
                    WHERE CAST(id AS text) = :value
                       OR (entity_uid IS NOT NULL AND CAST(entity_uid AS text) = :value)
                    ORDER BY
                      CASE
                        WHEN CAST(id AS text) = :value THEN 0
                        ELSE 1
                      END
                    LIMIT 1
                    """
                    ),
                    {"value": value},
                )
                .mappings()
                .first()
            )
            return row["name"] if row else value

        if endpoint_type == "genre":
            row = (
                s.execute(
                    text("SELECT name FROM genres WHERE slug = :slug"),
                    {"slug": value},
                )
                .mappings()
                .first()
            )
            return row["name"] if row else value

        if endpoint_type == "facet":
            reference = _facet_reference(value)
            if not reference:
                return value
            dimension, slug = reference
            row = (
                s.execute(
                    text("""
                    SELECT name FROM artist_facet_assignments
                    WHERE dimension = :dimension
                      AND slug = COALESCE((
                          SELECT canonical.slug
                          FROM genre_taxonomy_facet_aliases alias
                          JOIN genre_taxonomy_facet_values canonical
                            ON canonical.id = alias.facet_id
                          WHERE alias.dimension = :dimension
                            AND alias.alias_slug = :slug
                          LIMIT 1
                      ), :slug)
                    ORDER BY name LIMIT 1
                """),
                    {"dimension": dimension, "slug": slug},
                )
                .mappings()
                .first()
            )
            return f"{dimension}: {row['name']}" if row else f"{dimension}: {slug}"

    return value


__all__ = ["fetch_bliss_vectors_for_endpoint", "resolve_endpoint_label"]
