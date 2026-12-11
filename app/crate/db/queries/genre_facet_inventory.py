"""Read the curated facet inventory without loading the genre graph.

Four sources feed it: curated artist facets, hybrid tags on an artist, hybrid
tag mappings and the active rows of the catalog-derived artist facets. Catalog
rows keep the spelling the catalog wrote, so an old spelling that a curator has
merged resolves to its canonical value here (merges only rewrite curated rows).
"""

from sqlalchemy import text

from crate.db.tx import read_scope

_ARTIST_RAW_TAGS = """
    SELECT DISTINCT artist.id AS artist_id, raw.id AS genre_id
    FROM library_artists artist
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(artist.tags_json) = 'array'
             THEN artist.tags_json ELSE '[]'::jsonb END
    ) tag(value)
    JOIN genres raw
      ON raw.slug = trim(both '-' FROM regexp_replace(lower(tag.value), '[^a-z0-9]+', '-', 'g'))
    UNION
    SELECT artist.id, assignment.genre_id
    FROM artist_genres assignment
    JOIN library_artists artist ON artist.name = assignment.artist_name
"""

_SOURCES = """
    SELECT 'artist' AS kind, artist.id, artist.slug, artist.name,
           NULL::text AS canonical_slug, NULL::text AS canonical_name,
           artist.id AS artist_id, artist.slug AS artist_slug,
           artist_facet.dimension, artist_facet.slug AS facet_slug,
           artist_facet.name AS facet_name, artist_facet.provenance,
           artist_facet.provenance_model, artist_facet.confidence,
           artist_facet.rationale, NULL::text AS source_reference
    FROM library_artist_facets artist_facet
    JOIN library_artists artist ON artist.id = artist_facet.artist_id
    UNION ALL
    SELECT 'artist', artist.id, artist.slug, artist.name,
           NULL::text, NULL::text, artist.id, artist.slug,
           facet.dimension, facet.slug, facet.name, 'hybrid_tag', NULL::text,
           NULL::text, NULL::text, raw.slug
    FROM artist_raw_tags artist_tag
    JOIN genres raw ON raw.id = artist_tag.genre_id
    JOIN library_artists artist ON artist.id = artist_tag.artist_id
    JOIN genre_taxonomy_raw_tag_classifications classification
      ON classification.genre_id = artist_tag.genre_id
     AND classification.classification = 'hybrid'
    JOIN genre_taxonomy_raw_tag_facets assignment
      ON assignment.genre_id = artist_tag.genre_id
    JOIN genre_taxonomy_facet_values facet ON facet.id = assignment.facet_id
    UNION ALL
    SELECT 'hybrid', raw.id, raw.slug, raw.name, node.slug, node.name,
           NULL::integer, NULL::text, facet.dimension, facet.slug, facet.name,
           'hybrid_mapping', NULL::text, NULL::text, NULL::text, raw.slug
    FROM genre_taxonomy_raw_tag_classifications classification
    JOIN genres raw ON raw.id = classification.genre_id
    JOIN genre_taxonomy_aliases alias ON alias.alias_slug = raw.slug
    JOIN genre_taxonomy_nodes node ON node.id = alias.genre_id
    JOIN genre_taxonomy_raw_tag_facets assignment ON assignment.genre_id = raw.id
    JOIN genre_taxonomy_facet_values facet ON facet.id = assignment.facet_id
    WHERE classification.classification = 'hybrid'
    UNION ALL
    SELECT 'artist', artist.id, artist.slug, artist.name,
           NULL::text, NULL::text, artist.id, artist.slug,
           catalog.dimension, COALESCE(canonical.slug, catalog.slug),
           COALESCE(canonical.name, catalog.name), 'catalog', NULL::text,
           catalog.confidence, 'catalog:' || catalog.catalog_version, NULL::text
    FROM library_artist_catalog_facets catalog
    JOIN library_artists artist ON artist.id = catalog.artist_id
    LEFT JOIN genre_taxonomy_facet_aliases alias
      ON alias.dimension = catalog.dimension AND alias.alias_slug = catalog.slug
    LEFT JOIN genre_taxonomy_facet_values canonical ON canonical.id = alias.facet_id
    WHERE catalog.active
"""

# Provenance filter groups: everything that is neither hybrid nor catalog is a
# curated row of ``library_artist_facets`` (legacy, manual or AI approved).
_PROVENANCE_GROUP = """
    CASE source.provenance
        WHEN 'catalog' THEN 'catalog'
        WHEN 'hybrid_tag' THEN 'hybrid'
        WHEN 'hybrid_mapping' THEN 'hybrid'
        ELSE 'curated'
    END
"""
_PROVENANCE_FILTERS = ("curated", "hybrid", "catalog")


def list_facet_inventory(
    *,
    query: str,
    dimension: str | None,
    limit: int,
    offset: int,
    provenance: str | None = None,
    include_catalog: bool = True,
    include_entities: bool = True,
    session=None,
) -> list[dict]:
    """List facet values with distinct artist and hybrid-tag counts.

    ``provenance`` (curated, hybrid or catalog) keeps only the sources of that
    group, so the counts follow the filter. ``include_catalog=False`` leaves
    catalog rows out entirely (duplicate review merges curated values only).
    """
    if provenance is not None and provenance not in _PROVENANCE_FILTERS:
        raise ValueError(f"Unknown facet provenance filter: {provenance}")
    if session is None:
        with read_scope() as current:
            return list_facet_inventory(
                query=query,
                dimension=dimension,
                limit=limit,
                offset=offset,
                provenance=provenance,
                include_catalog=include_catalog,
                include_entities=include_entities,
                session=current,
            )

    return [
        dict(row)
        for row in session.execute(
            text(f"""
                WITH artist_raw_tags AS ({_ARTIST_RAW_TAGS}), sources AS ({_SOURCES})
                SELECT COUNT(*) OVER()::INTEGER AS total_count,
                       source.dimension, source.facet_slug AS slug,
                       MIN(source.facet_name) AS name,
                       COUNT(DISTINCT source.id) FILTER (WHERE source.kind = 'artist') AS artist_count,
                       COUNT(DISTINCT source.id) FILTER (WHERE source.kind = 'hybrid') AS hybrid_count,
                       COALESCE((
                           SELECT jsonb_agg(
                               jsonb_build_object('slug', alias.alias_slug,
                                                  'name', alias.alias_name)
                               ORDER BY lower(alias.alias_name)
                           )
                           FROM genre_taxonomy_facet_aliases alias
                           JOIN genre_taxonomy_facet_values canonical
                             ON canonical.id = alias.facet_id
                           WHERE alias.dimension = source.dimension
                             AND canonical.slug = source.facet_slug
                       ), '[]'::jsonb) AS aliases
                FROM sources source
                WHERE (CAST(:dimension AS text) IS NULL OR source.dimension = :dimension)
                  AND (CAST(:provenance AS text) IS NULL
                       OR {_PROVENANCE_GROUP} = :provenance)
                  AND (:include_catalog OR source.provenance <> 'catalog')
                  AND (:include_entities OR source.dimension NOT IN ('scene', 'label'))
                  AND (strpos(lower(source.facet_name), :query) > 0
                       OR strpos(source.dimension || ':' || source.facet_slug, :query) > 0
                       OR EXISTS (
                           SELECT 1
                           FROM genre_taxonomy_facet_aliases alias
                           JOIN genre_taxonomy_facet_values canonical
                             ON canonical.id = alias.facet_id
                           WHERE alias.dimension = source.dimension
                             AND canonical.slug = source.facet_slug
                             AND strpos(lower(alias.alias_name), :query) > 0
                       )
                       OR :query = '')
                GROUP BY source.dimension, source.facet_slug
                ORDER BY source.dimension, lower(MIN(source.facet_name)), source.facet_slug
                LIMIT :limit OFFSET :offset
            """),
            {
                "query": query.casefold().strip(),
                "dimension": dimension,
                "provenance": provenance,
                "include_catalog": include_catalog,
                "include_entities": include_entities,
                "limit": limit,
                "offset": offset,
            },
        ).mappings()
    ]


def list_facet_sources(
    *,
    query: str = "",
    kind: str | None = None,
    slug: str | None = None,
    dimension: str | None = None,
    facet_slug: str | None = None,
    limit: int,
    offset: int = 0,
    session=None,
) -> list[dict]:
    if session is None:
        with read_scope() as current:
            return list_facet_sources(
                query=query,
                kind=kind,
                slug=slug,
                dimension=dimension,
                facet_slug=facet_slug,
                limit=limit,
                offset=offset,
                session=current,
            )

    return [
        dict(row)
        for row in session.execute(
            text(f"""
                WITH artist_raw_tags AS ({_ARTIST_RAW_TAGS}),
                sources AS ({_SOURCES}),
                deduplicated_sources AS (SELECT DISTINCT * FROM sources),
                grouped_sources AS (
                    SELECT source.kind, source.id, source.slug, source.name,
                           source.canonical_slug, source.canonical_name,
                           source.artist_id, source.artist_slug,
                           jsonb_agg(
                               jsonb_build_object('dimension', source.dimension,
                                                  'slug', source.facet_slug,
                                              'name', source.facet_name,
                                              'provenance', source.provenance,
                                              'provenance_model', source.provenance_model,
                                              'confidence', source.confidence,
                                              'rationale', source.rationale,
                                              'source_reference', source.source_reference)
                               ORDER BY source.dimension, source.facet_slug
                           ) AS facets
                    FROM deduplicated_sources source
                    GROUP BY source.kind, source.id, source.slug, source.name,
                             source.canonical_slug, source.canonical_name,
                             source.artist_id, source.artist_slug
                ), matching AS (
                    SELECT source.*
                    FROM grouped_sources source
                    WHERE (CAST(:kind AS text) IS NULL OR source.kind = :kind)
                      AND (CAST(:slug AS text) IS NULL OR source.slug = :slug)
                      AND (strpos(lower(source.name), :query) > 0
                           OR strpos(source.slug, :query) > 0 OR :query = '')
                      AND (CAST(:facet_slug AS text) IS NULL OR EXISTS (
                        SELECT 1 FROM deduplicated_sources match_source
                        WHERE match_source.kind = source.kind AND match_source.id = source.id
                          AND match_source.dimension = :dimension
                          AND match_source.facet_slug = :facet_slug
                      ))
                    ORDER BY source.kind, lower(source.name), source.slug
                    LIMIT :limit OFFSET :offset
                )
                SELECT * FROM matching
            """),
            {
                "query": query.casefold().strip(),
                "kind": kind,
                "slug": slug,
                "dimension": dimension,
                "facet_slug": facet_slug,
                "limit": limit,
                "offset": offset,
            },
        ).mappings()
    ]


__all__ = ["list_facet_inventory", "list_facet_sources"]
