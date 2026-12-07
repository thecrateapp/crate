"""Artist facet assignments widened with active catalog facets (180).

Same view as v176 plus the rows of ``library_artist_catalog_facets`` that are
``active``. Inactive (low confidence) catalog rows stay out of every reader.
The v176 section is shipped and immutable, so this one redefines the view.
"""

from crate.db.schema_sections.artist_facet_assignments_v176 import (
    create_artist_facet_assignments_v176_schema,
)


def create_artist_facet_assignments_v180_schema(cur) -> None:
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
        SELECT artist_id, dimension, slug, name
        FROM library_artist_catalog_facets
        WHERE active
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


def drop_artist_facet_assignments_v180_schema(cur) -> None:
    # Restore the shipped v176 definition instead of dropping the view: other
    # readers keep working after a downgrade to 179.
    create_artist_facet_assignments_v176_schema(cur)


__all__ = [
    "create_artist_facet_assignments_v180_schema",
    "drop_artist_facet_assignments_v180_schema",
]
