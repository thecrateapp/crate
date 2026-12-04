"""Allow aliases for every registered genre facet dimension (178)."""


def create_artist_facet_value_alias_dimensions_v178_schema(cur) -> None:
    cur.execute("""
        ALTER TABLE genre_taxonomy_facet_aliases
        DROP CONSTRAINT IF EXISTS genre_taxonomy_facet_aliases_dimension_check
    """)
    cur.execute("""
        ALTER TABLE genre_taxonomy_facet_aliases
        ADD CONSTRAINT genre_taxonomy_facet_aliases_dimension_check
        CHECK (dimension IN (
            'era', 'instrumentation', 'label', 'language', 'mood',
            'origin', 'rhythm', 'scene', 'sound', 'vocals'
        ))
    """)


def drop_artist_facet_value_alias_dimensions_v178_schema(cur) -> None:
    cur.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM genre_taxonomy_facet_aliases
                WHERE dimension NOT IN ('scene', 'era', 'origin', 'label')
            ) THEN
                RAISE EXCEPTION
                    'Cannot downgrade facet aliases while non-artist dimensions are in use';
            END IF;
        END $$
    """)
    cur.execute("""
        ALTER TABLE genre_taxonomy_facet_aliases
        DROP CONSTRAINT IF EXISTS genre_taxonomy_facet_aliases_dimension_check
    """)
    cur.execute("""
        ALTER TABLE genre_taxonomy_facet_aliases
        ADD CONSTRAINT genre_taxonomy_facet_aliases_dimension_check
        CHECK (dimension IN ('scene', 'era', 'origin', 'label'))
    """)


__all__ = [
    "create_artist_facet_value_alias_dimensions_v178_schema",
    "drop_artist_facet_value_alias_dimensions_v178_schema",
]
