"""Artist facet provenance and canonical value aliases (177)."""


def create_artist_facet_provenance_v177_schema(cur) -> None:
    cur.execute("""
        ALTER TABLE library_artist_facets
        ADD COLUMN IF NOT EXISTS provenance TEXT NOT NULL DEFAULT 'legacy'
    """)
    cur.execute("""
        ALTER TABLE library_artist_facets
        ADD COLUMN IF NOT EXISTS provenance_model TEXT
    """)
    cur.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'library_artist_facets_provenance_check'
            ) THEN
                ALTER TABLE library_artist_facets
                ADD CONSTRAINT library_artist_facets_provenance_check
                CHECK (provenance IN ('legacy', 'manual', 'ai_inference'));
            END IF;
        END $$
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS genre_taxonomy_facet_aliases (
            dimension TEXT NOT NULL,
            alias_slug TEXT NOT NULL,
            alias_name TEXT NOT NULL,
            facet_id INTEGER NOT NULL
                REFERENCES genre_taxonomy_facet_values(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (dimension, alias_slug),
            CHECK (dimension IN (
                'era', 'instrumentation', 'label', 'language', 'mood',
                'origin', 'rhythm', 'scene', 'sound', 'vocals'
            )),
            CHECK (alias_slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$')
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_genre_taxonomy_facet_aliases_target
        ON genre_taxonomy_facet_aliases(facet_id, dimension)
    """)


def drop_artist_facet_provenance_v177_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS genre_taxonomy_facet_aliases")
    cur.execute("""
        ALTER TABLE library_artist_facets
        DROP CONSTRAINT IF EXISTS library_artist_facets_provenance_check
    """)
    cur.execute("""
        ALTER TABLE library_artist_facets
        DROP COLUMN IF EXISTS provenance_model,
        DROP COLUMN IF EXISTS provenance
    """)


__all__ = [
    "create_artist_facet_provenance_v177_schema",
    "drop_artist_facet_provenance_v177_schema",
]
