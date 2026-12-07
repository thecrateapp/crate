"""Catalog facet suppressions and ``label`` as a canonical facet dimension (182).

A suppression hides a catalog value in Crate (``active = false``) without asking
the catalog to stop publishing it and without touching what a person approved.
``label`` joins the dimensions of ``genre_taxonomy_facet_values`` so a label
value can carry aliases and be merged like a scene or an origin.
"""

_ALL_DIMENSIONS = """
    'era', 'instrumentation', 'label', 'language', 'mood',
    'origin', 'rhythm', 'scene', 'sound', 'vocals'
"""
_V136_DIMENSIONS = """
    'era', 'instrumentation', 'language', 'mood', 'origin',
    'rhythm', 'scene', 'sound', 'vocals'
"""


def create_catalog_suppressions_v182_schema(cur) -> None:
    cur.execute("""
        ALTER TABLE genre_taxonomy_facet_values
        DROP CONSTRAINT IF EXISTS genre_taxonomy_facet_values_dimension_check
    """)
    cur.execute(f"""
        ALTER TABLE genre_taxonomy_facet_values
        ADD CONSTRAINT genre_taxonomy_facet_values_dimension_check
        CHECK (dimension IN ({_ALL_DIMENSIONS}))
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS catalog_facet_suppressions (
            dimension TEXT NOT NULL
                CHECK (dimension IN ('scene', 'era', 'origin', 'label')),
            slug TEXT NOT NULL CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            mode TEXT NOT NULL CHECK (mode IN ('hidden', 'min_confidence')),
            min_confidence TEXT CHECK (min_confidence IN ('medium', 'high')),
            reason TEXT NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 500),
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            batch_id BIGINT REFERENCES catalog_facet_batches(id) ON DELETE SET NULL,
            PRIMARY KEY (dimension, slug),
            CHECK ((mode = 'hidden') = (min_confidence IS NULL))
        )
    """)


def drop_catalog_suppressions_v182_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS catalog_facet_suppressions")
    # Label values (and, by cascade, their aliases, node links and assignments)
    # cannot exist under the v136 check.
    cur.execute("DELETE FROM genre_taxonomy_facet_values WHERE dimension = 'label'")
    cur.execute("""
        ALTER TABLE genre_taxonomy_facet_values
        DROP CONSTRAINT IF EXISTS genre_taxonomy_facet_values_dimension_check
    """)
    cur.execute(f"""
        ALTER TABLE genre_taxonomy_facet_values
        ADD CONSTRAINT genre_taxonomy_facet_values_dimension_check
        CHECK (dimension IN ({_V136_DIMENSIONS}))
    """)


__all__ = [
    "create_catalog_suppressions_v182_schema",
    "drop_catalog_suppressions_v182_schema",
]
