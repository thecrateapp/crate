from __future__ import annotations

from sqlalchemy import text

from crate.db.queries.genres_shared import annotate_genre_mapping
from crate.db.tx import read_scope


def get_all_genres() -> list[dict]:
    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    """
                WITH artist_counts AS (
                    SELECT
                        genre_id,
                        COUNT(DISTINCT artist_name)::INTEGER AS artist_count
                    FROM artist_genres
                    GROUP BY genre_id
                ),
                album_counts AS (
                    SELECT
                        genre_id,
                        COUNT(DISTINCT album_id)::INTEGER AS album_count
                    FROM album_genres
                    GROUP BY genre_id
                )
                SELECT
                    g.id,
                    g.entity_uid::text AS entity_uid,
                    g.name,
                    g.slug,
                    COALESCE(ac.artist_count, 0) AS artist_count,
                    COALESCE(alc.album_count, 0) AS album_count,
                    tn.slug AS canonical_slug,
                    tn.name AS canonical_name,
                    tn.description AS canonical_description,
                    tn.external_description,
                    tn.external_description_source,
                    tn.cover_path AS canonical_cover_path,
                    tn.musicbrainz_mbid,
                    tn.wikidata_entity_id,
                    tn.wikidata_url
                FROM genres g
                LEFT JOIN artist_counts ac ON ac.genre_id = g.id
                LEFT JOIN album_counts alc ON alc.genre_id = g.id
                LEFT JOIN genre_taxonomy_aliases gta ON gta.alias_slug = g.slug
                LEFT JOIN genre_taxonomy_nodes tn ON tn.id = gta.genre_id
                LEFT JOIN genre_taxonomy_raw_tag_classifications classification
                  ON classification.genre_id = g.id
                WHERE (
                    COALESCE(ac.artist_count, 0) > 0
                    OR COALESCE(alc.album_count, 0) > 0
                )
                AND COALESCE(classification.classification, 'genre')
                    NOT IN ('facet', 'ignore')
                ORDER BY COALESCE(ac.artist_count, 0) DESC
                """
                )
            )
            .mappings()
            .all()
        )
        return annotate_genre_mapping([dict(r) for r in rows])


def get_unmapped_genres(limit: int = 24) -> list[dict]:
    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    """
                SELECT
                    g.id,
                    g.entity_uid::text AS entity_uid,
                    g.name,
                    g.slug,
                    COUNT(DISTINCT ag.artist_name)::INTEGER AS artist_count,
                    COUNT(DISTINCT alg.album_id)::INTEGER AS album_count
                FROM genres g
                LEFT JOIN artist_genres ag ON g.id = ag.genre_id
                LEFT JOIN album_genres alg ON g.id = alg.genre_id
                LEFT JOIN genre_taxonomy_aliases gta ON gta.alias_slug = g.slug
                LEFT JOIN genre_taxonomy_raw_tag_classifications classification
                  ON classification.genre_id = g.id
                WHERE gta.alias_slug IS NULL
                  AND COALESCE(classification.classification, 'genre')
                      NOT IN ('facet', 'ignore')
                  AND NOT EXISTS (
                      SELECT 1
                      FROM genre_taxonomy_aliases gta_name
                      WHERE LOWER(TRIM(gta_name.alias_name)) = LOWER(TRIM(g.name))
                  )
                GROUP BY g.id, g.entity_uid, g.name, g.slug
                HAVING COUNT(DISTINCT ag.artist_name) > 0 OR COUNT(DISTINCT alg.album_id) > 0
                ORDER BY COUNT(DISTINCT ag.artist_name) DESC, COUNT(DISTINCT alg.album_id) DESC, g.name ASC
                LIMIT :lim
                """
                ),
                {"lim": limit},
            )
            .mappings()
            .all()
        )
    items = [dict(row) for row in rows]
    for item in items:
        item["mapped"] = False
        item["canonical_slug"] = None
        item["canonical_name"] = None
        item["canonical_description"] = None
        item["top_level_slug"] = None
        item["top_level_name"] = None
        item["top_level_description"] = None
        item["description"] = None
        item["cover_url"] = None
        item["external_description"] = None
        item["external_description_source"] = None
        item["musicbrainz_mbid"] = None
        item["wikidata_entity_id"] = None
        item["wikidata_url"] = None
    return items


def list_genre_raw_tags(
    *, query: str = "", status: str | None = None, limit: int = 50, offset: int = 0
) -> list[dict]:
    """List assigned library genre tags with their taxonomy classification."""
    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    """
                    WITH artist_counts AS (
                        SELECT genre_id, COUNT(DISTINCT artist_name)::INTEGER AS artist_count
                        FROM artist_genres
                        GROUP BY genre_id
                    ), album_counts AS (
                        SELECT genre_id, COUNT(DISTINCT album_id)::INTEGER AS album_count
                        FROM album_genres
                        GROUP BY genre_id
                    )
                    SELECT
                        g.id,
                        g.name,
                        g.slug,
                        COALESCE(ac.artist_count, 0) AS artist_count,
                        COALESCE(alc.album_count, 0) AS album_count,
                        COALESCE(classification.classification, 'genre') AS classification,
                        CASE
                            WHEN classification.classification = 'hybrid' THEN 'hybrid'
                            WHEN classification.classification = 'facet' THEN 'facet'
                            WHEN classification.classification = 'ignore' THEN 'ignored'
                            WHEN taxonomy.alias_slug IS NOT NULL THEN 'mapped'
                            ELSE 'unmapped'
                        END AS status,
                        taxonomy.canonical_slug,
                        taxonomy.canonical_name,
                        COALESCE(facets.items, '[]'::jsonb) AS facets
                    FROM genres g
                    LEFT JOIN artist_counts ac ON ac.genre_id = g.id
                    LEFT JOIN album_counts alc ON alc.genre_id = g.id
                    LEFT JOIN genre_taxonomy_raw_tag_classifications classification
                      ON classification.genre_id = g.id
                    LEFT JOIN LATERAL (
                        SELECT alias.alias_slug, node.slug AS canonical_slug,
                               node.name AS canonical_name
                        FROM genre_taxonomy_aliases alias
                        JOIN genre_taxonomy_nodes node ON node.id = alias.genre_id
                        WHERE alias.alias_slug = g.slug
                           OR LOWER(TRIM(alias.alias_name)) = LOWER(TRIM(g.name))
                        ORDER BY (alias.alias_slug = g.slug) DESC
                        LIMIT 1
                    ) taxonomy ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'dimension', value.dimension,
                                'slug', value.slug,
                                'name', value.name
                            ) ORDER BY value.dimension, value.name
                        ) AS items
                        FROM genre_taxonomy_raw_tag_facets assignment
                        JOIN genre_taxonomy_facet_values value ON value.id = assignment.facet_id
                        WHERE assignment.genre_id = g.id
                    ) facets ON TRUE
                    WHERE (COALESCE(ac.artist_count, 0) > 0 OR COALESCE(alc.album_count, 0) > 0)
                      AND (:query = '' OR g.name ILIKE :pattern OR g.slug ILIKE :pattern)
                      AND (:status IS NULL OR
                           CASE
                               WHEN classification.classification = 'hybrid' THEN 'hybrid'
                               WHEN classification.classification = 'facet' THEN 'facet'
                               WHEN classification.classification = 'ignore' THEN 'ignored'
                               WHEN taxonomy.alias_slug IS NOT NULL THEN 'mapped'
                               ELSE 'unmapped'
                           END = :status)
                    ORDER BY COALESCE(ac.artist_count, 0) DESC,
                             COALESCE(alc.album_count, 0) DESC, g.name ASC
                    LIMIT :limit OFFSET :offset
                    """
                ),
                {
                    "query": query.strip(),
                    "pattern": f"%{query.strip()}%",
                    "status": status,
                    "limit": limit,
                    "offset": offset,
                },
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def get_total_genre_count() -> int:
    with read_scope() as session:
        row = (
            session.execute(text("SELECT COUNT(*) as cnt FROM genres"))
            .mappings()
            .first()
        )
    return int(row["cnt"]) if row else 0


def list_unmapped_genres_for_inference(
    limit: int, focus_slug: str | None = None
) -> list[dict]:
    with read_scope() as session:
        items: list[dict] = []
        if focus_slug:
            row = (
                session.execute(
                    text(
                        """
                    SELECT
                        g.id,
                        g.entity_uid::text AS entity_uid,
                        g.name,
                        g.slug,
                        COUNT(DISTINCT ag.artist_name)::INTEGER AS artist_count,
                        COUNT(DISTINCT alg.album_id)::INTEGER AS album_count
                    FROM genres g
                    LEFT JOIN artist_genres ag ON g.id = ag.genre_id
                    LEFT JOIN album_genres alg ON g.id = alg.genre_id
                    LEFT JOIN genre_taxonomy_raw_tag_classifications classification
                      ON classification.genre_id = g.id
                    WHERE g.slug = :focus_slug
                      AND COALESCE(classification.classification, 'genre')
                          NOT IN ('facet', 'ignore')
                    GROUP BY g.id, g.entity_uid, g.name, g.slug
                    """
                    ),
                    {"focus_slug": focus_slug},
                )
                .mappings()
                .first()
            )
            if row:
                items.append(dict(row))

        remaining_limit = max(limit - len(items), 0)
        if remaining_limit > 0:
            rows = (
                session.execute(
                    text(
                        """
                    SELECT
                        g.id,
                        g.entity_uid::text AS entity_uid,
                        g.name,
                        g.slug,
                        COUNT(DISTINCT ag.artist_name)::INTEGER AS artist_count,
                        COUNT(DISTINCT alg.album_id)::INTEGER AS album_count
                    FROM genres g
                    LEFT JOIN artist_genres ag ON g.id = ag.genre_id
                    LEFT JOIN album_genres alg ON g.id = alg.genre_id
                    LEFT JOIN genre_taxonomy_aliases gta ON gta.alias_slug = g.slug
                    LEFT JOIN genre_taxonomy_raw_tag_classifications classification
                      ON classification.genre_id = g.id
                    WHERE gta.alias_slug IS NULL
                      AND COALESCE(classification.classification, 'genre')
                          NOT IN ('facet', 'ignore')
                      AND NOT EXISTS (
                          SELECT 1
                          FROM genre_taxonomy_aliases gta_name
                          WHERE LOWER(TRIM(gta_name.alias_name)) = LOWER(TRIM(g.name))
                      )
                      AND (:focus_slug IS NULL OR g.slug <> :focus_slug)
                    GROUP BY g.id, g.entity_uid, g.name, g.slug
                    HAVING COUNT(DISTINCT ag.artist_name) > 0 OR COUNT(DISTINCT alg.album_id) > 0
                    ORDER BY COUNT(DISTINCT ag.artist_name) DESC, COUNT(DISTINCT alg.album_id) DESC, g.name ASC
                    LIMIT :remaining_limit
                    """
                    ),
                    {"focus_slug": focus_slug, "remaining_limit": remaining_limit},
                )
                .mappings()
                .all()
            )
            items.extend(dict(row) for row in rows)
    return items


def get_unmapped_genre_count() -> int:
    with read_scope() as session:
        row = (
            session.execute(
                text(
                    """
                SELECT COUNT(*)::INTEGER AS cnt
                FROM genres g
                LEFT JOIN genre_taxonomy_aliases gta ON gta.alias_slug = g.slug
                LEFT JOIN genre_taxonomy_raw_tag_classifications classification
                  ON classification.genre_id = g.id
                WHERE gta.alias_slug IS NULL
                  AND COALESCE(classification.classification, 'genre')
                      NOT IN ('facet', 'ignore')
                  AND NOT EXISTS (
                      SELECT 1
                      FROM genre_taxonomy_aliases gta_name
                      WHERE LOWER(TRIM(gta_name.alias_name)) = LOWER(TRIM(g.name))
                  )
                """
                )
            )
            .mappings()
            .first()
        )
    return int(row["cnt"] or 0) if row else 0


__all__ = [
    "get_all_genres",
    "get_total_genre_count",
    "get_unmapped_genre_count",
    "get_unmapped_genres",
    "list_genre_raw_tags",
    "list_unmapped_genres_for_inference",
]
