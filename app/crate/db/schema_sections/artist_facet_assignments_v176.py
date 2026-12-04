"""Unified direct and hybrid artist facet assignments (176).

Hybrid raw tags may carry facets of any genre-facet dimension (mood, sound, ...);
only the artist dimensions (``crate.genre_facets.ARTIST_FACET_DIMENSIONS``) become
artist facets, matching the CHECK on ``library_artist_facets.dimension``.
"""


def create_artist_facet_assignments_v176_schema(cur) -> None:
    cur.execute("""
        CREATE OR REPLACE VIEW artist_facet_assignments AS
        WITH artist_raw_tags AS (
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
        )
        SELECT artist_id, dimension, slug, name
        FROM library_artist_facets
        UNION
        SELECT artist_tag.artist_id, facet.dimension, facet.slug, facet.name
        FROM artist_raw_tags artist_tag
        JOIN genre_taxonomy_raw_tag_classifications classification
          ON classification.genre_id = artist_tag.genre_id
         AND classification.classification = 'hybrid'
        JOIN genre_taxonomy_raw_tag_facets assignment
          ON assignment.genre_id = artist_tag.genre_id
        JOIN genre_taxonomy_facet_values facet ON facet.id = assignment.facet_id
        WHERE facet.dimension IN ('scene', 'era', 'origin', 'label')
    """)


def drop_artist_facet_assignments_v176_schema(cur) -> None:
    cur.execute("DROP VIEW IF EXISTS artist_facet_assignments")


__all__ = [
    "create_artist_facet_assignments_v176_schema",
    "drop_artist_facet_assignments_v176_schema",
]
