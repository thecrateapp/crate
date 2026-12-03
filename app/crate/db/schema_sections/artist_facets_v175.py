"""Approved artist-level facet assignments (175)."""


def create_artist_facets_v175_schema(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS library_artist_facets (
            artist_id BIGINT NOT NULL
                REFERENCES library_artists(id) ON DELETE CASCADE,
            dimension TEXT NOT NULL
                CHECK (dimension IN ('scene', 'era', 'origin', 'label')),
            slug TEXT NOT NULL CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            name TEXT NOT NULL,
            confidence TEXT NOT NULL
                CHECK (confidence IN ('high', 'medium', 'low')),
            rationale TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (artist_id, dimension, slug)
        )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_library_artist_facets_value "
        "ON library_artist_facets(dimension, slug, artist_id)"
    )


def drop_artist_facets_v175_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS library_artist_facets")


__all__ = ["create_artist_facets_v175_schema", "drop_artist_facets_v175_schema"]
