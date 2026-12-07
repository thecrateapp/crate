"""Artist facets learned from the music catalog service (179).

``library_artist_catalog_facets`` is kept apart from ``library_artist_facets``
(manual and AI values) so a catalog refresh can replace its own rows without ever
touching what a person approved. ``active`` is computed when the values are
written (the minimum confidence per dimension); the assignments view only reads
active rows.
"""


def create_catalog_facets_v179_schema(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS library_artist_catalog_facets (
            artist_id BIGINT NOT NULL
                REFERENCES library_artists(id) ON DELETE CASCADE,
            dimension TEXT NOT NULL
                CHECK (dimension IN ('scene', 'era', 'origin', 'label')),
            slug TEXT NOT NULL CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            name TEXT NOT NULL,
            confidence TEXT NOT NULL
                CHECK (confidence IN ('high', 'medium', 'low')),
            sources JSONB NOT NULL DEFAULT '[]'::jsonb,
            role TEXT,
            label_mbid TEXT,
            active BOOLEAN NOT NULL,
            catalog_version TEXT NOT NULL,
            batch_id BIGINT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (artist_id, dimension, slug)
        )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_library_artist_catalog_facets_active "
        "ON library_artist_catalog_facets(dimension, slug, artist_id) WHERE active"
    )
    cur.execute("""
        CREATE TABLE IF NOT EXISTS library_artist_catalog_rejections (
            artist_id BIGINT NOT NULL
                REFERENCES library_artists(id) ON DELETE CASCADE,
            dimension TEXT NOT NULL
                CHECK (dimension IN ('scene', 'era', 'origin', 'label')),
            slug TEXT NOT NULL CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            rejected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (artist_id, dimension, slug)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS library_artist_catalog_state (
            artist_id BIGINT PRIMARY KEY
                REFERENCES library_artists(id) ON DELETE CASCADE,
            status TEXT NOT NULL
                CHECK (status IN ('found', 'not_found', 'mismatch', 'pending', 'error')),
            name_match BOOLEAN,
            catalog_version TEXT,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            error_code TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS catalog_facet_batches (
            id BIGSERIAL PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('sweep', 'refresh', 'enrichment', 'policy')),
            mode TEXT NOT NULL CHECK (mode IN ('auto', 'review')),
            status TEXT NOT NULL
                CHECK (status IN ('previewed', 'applied', 'undone', 'failed')),
            catalog_version TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            applied_at TIMESTAMPTZ,
            undone_at TIMESTAMPTZ,
            summary JSONB NOT NULL DEFAULT '{}'::jsonb
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS catalog_facet_batch_changes (
            batch_id BIGINT NOT NULL
                REFERENCES catalog_facet_batches(id) ON DELETE CASCADE,
            artist_id BIGINT NOT NULL,
            dimension TEXT NOT NULL
                CHECK (dimension IN ('scene', 'era', 'origin', 'label')),
            slug TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('add', 'update', 'remove')),
            before JSONB,
            after JSONB,
            PRIMARY KEY (batch_id, artist_id, dimension, slug)
        )
    """)


def drop_catalog_facets_v179_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS catalog_facet_batch_changes")
    cur.execute("DROP TABLE IF EXISTS catalog_facet_batches")
    cur.execute("DROP TABLE IF EXISTS library_artist_catalog_state")
    cur.execute("DROP TABLE IF EXISTS library_artist_catalog_rejections")
    cur.execute("DROP TABLE IF EXISTS library_artist_catalog_facets")


__all__ = ["create_catalog_facets_v179_schema", "drop_catalog_facets_v179_schema"]
