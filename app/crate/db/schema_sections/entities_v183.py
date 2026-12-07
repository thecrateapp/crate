"""Scene and label entities and their memberships (183)."""

from crate.db.schema_sections.artist_facet_assignments_v180 import (
    create_artist_facet_assignments_v180_schema,
)

_CATALOG_TABLES = (
    "library_artist_catalog_facets",
    "library_artist_catalog_rejections",
    "catalog_facet_batch_changes",
    "catalog_facet_suppressions",
)
_TAXONOMY_DIMENSIONS = (
    "'era','instrumentation','language','mood','origin','rhythm','sound','vocals'"
)


def create_entities_v183_schema(cur) -> None:
    create_entity_tables_v183(cur)
    create_entity_assignment_views_v183(cur)
    _set_dimension_checks(cur, legacy=False)


def create_entity_tables_v183(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS scenes (
            id SERIAL PRIMARY KEY,
            entity_uid UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            slug TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            name TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('city','region','national','collective','translocal')),
            place TEXT,
            country TEXT,
            genre_slug TEXT REFERENCES genre_taxonomy_nodes(slug) ON DELETE SET NULL,
            first_year INTEGER,
            last_year INTEGER,
            broader_id INTEGER REFERENCES scenes(id) ON DELETE SET NULL,
            description TEXT NOT NULL DEFAULT '',
            description_source TEXT NOT NULL DEFAULT ''
                CHECK (description_source IN ('','seed','manual','ai')),
            description_model TEXT,
            description_updated_at TIMESTAMPTZ,
            source TEXT NOT NULL CHECK (source IN ('seed','manual','ai','migrated')),
            reviewed BOOLEAN NOT NULL DEFAULT FALSE,
            CHECK (last_year >= first_year),
            CHECK (broader_id <> id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS labels (
            id SERIAL PRIMARY KEY,
            entity_uid UUID NOT NULL UNIQUE DEFAULT gen_random_uuid(),
            slug TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            name TEXT NOT NULL UNIQUE,
            country TEXT,
            musicbrainz_mbid TEXT,
            discogs_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            description TEXT NOT NULL DEFAULT '',
            description_source TEXT NOT NULL DEFAULT ''
                CHECK (description_source IN ('','seed','manual','ai')),
            description_model TEXT,
            description_updated_at TIMESTAMPTZ,
            source TEXT NOT NULL CHECK (source IN ('seed','manual','ai','migrated')),
            reviewed BOOLEAN NOT NULL DEFAULT FALSE
        )
    """)
    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS labels_musicbrainz_mbid
        ON labels (musicbrainz_mbid) WHERE musicbrainz_mbid IS NOT NULL
    """)
    for kind in ("scene", "label"):
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {kind}_aliases (
                alias_slug TEXT PRIMARY KEY CHECK (alias_slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
                alias_name TEXT NOT NULL UNIQUE,
                {kind}_id INTEGER NOT NULL REFERENCES {kind}s(id) ON DELETE CASCADE
            )
        """)
        role = "role TEXT," if kind == "label" else ""
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS artist_{kind}s (
                artist_id BIGINT NOT NULL REFERENCES library_artists(id) ON DELETE CASCADE,
                {kind}_id INTEGER NOT NULL REFERENCES {kind}s(id) ON DELETE CASCADE,
                {role}
                source TEXT NOT NULL CHECK (source IN ('seed','manual','ai')),
                model TEXT,
                evidence TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (artist_id, {kind}_id)
            )
        """)
        cur.execute(f"""
            CREATE INDEX IF NOT EXISTS idx_artist_{kind}s_entity
            ON artist_{kind}s ({kind}_id, artist_id)
        """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS scene_labels (
            scene_id INTEGER NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
            label_id INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE,
            PRIMARY KEY (scene_id, label_id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS genre_raw_tag_entities (
            genre_id INTEGER NOT NULL REFERENCES genres(id) ON DELETE CASCADE,
            scene_id INTEGER REFERENCES scenes(id) ON DELETE CASCADE,
            label_id INTEGER REFERENCES labels(id) ON DELETE CASCADE,
            CHECK ((scene_id IS NULL) <> (label_id IS NULL))
        )
    """)
    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS genre_raw_tag_entities_unique
        ON genre_raw_tag_entities (genre_id, scene_id, label_id) NULLS NOT DISTINCT
    """)


def _set_dimension_checks(cur, *, legacy: bool) -> None:
    artist = "'era','origin'"
    catalog = f"{artist},'label'"
    taxonomy = _TAXONOMY_DIMENSIONS
    if legacy:
        artist += ",'scene','label'"
        catalog += ",'scene'"
        taxonomy += ",'scene','label'"
    specifications = {
        "library_artist_facets": artist,
        **dict.fromkeys(_CATALOG_TABLES, catalog),
        "genre_taxonomy_facet_values": taxonomy,
    }
    # The next data step removes the legacy rows before validating the checks.
    validation = "" if legacy else " NOT VALID"
    for table, dimensions in specifications.items():
        constraint = f"{table}_dimension_check"
        cur.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {constraint}")
        cur.execute(f"""
            ALTER TABLE {table} ADD CONSTRAINT {constraint}
            CHECK (dimension IN ({dimensions})){validation}
        """)


def create_entity_assignment_views_v183(cur) -> None:
    cur.execute("""
        CREATE OR REPLACE VIEW artist_raw_tag_assignments_v183 AS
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
    """)
    for kind in ("scene", "label"):
        role = ", assignment.role" if kind == "label" else ""
        tag_role = ", NULL::text" if kind == "label" else ""
        catalog_rows = (
            """
            UNION ALL
            SELECT catalog.artist_id, entity.id, 'catalog', NULL::text, ''::text, catalog.role
            FROM library_artist_catalog_facets catalog
            JOIN labels entity ON entity.musicbrainz_mbid = catalog.label_mbid
            WHERE catalog.dimension = 'label' AND catalog.active
        """
            if kind == "label"
            else ""
        )
        cur.execute(f"""
            CREATE OR REPLACE VIEW artist_{kind}_assignments AS
            SELECT assignment.artist_id, assignment.{kind}_id,
                   assignment.source, assignment.model, assignment.evidence{role}
            FROM artist_{kind}s assignment
            UNION ALL
            SELECT DISTINCT artist_tag.artist_id, assignment.{kind}_id,
                   'tag', NULL::text, ''::text{tag_role}
            FROM artist_raw_tag_assignments_v183 artist_tag
            JOIN genre_taxonomy_raw_tag_classifications classification
              ON classification.genre_id = artist_tag.genre_id
             AND classification.classification = 'hybrid'
            JOIN genre_raw_tag_entities assignment ON assignment.genre_id = artist_tag.genre_id
            WHERE assignment.{kind}_id IS NOT NULL
            {catalog_rows}
        """)
    cur.execute("""
        CREATE OR REPLACE VIEW artist_facet_assignments AS
        SELECT artist_id, dimension, slug, name
        FROM library_artist_facets
        WHERE dimension IN ('era','origin')
        UNION
        SELECT catalog.artist_id, catalog.dimension, catalog.slug, catalog.name
        FROM library_artist_catalog_facets catalog
        WHERE catalog.active AND (
            catalog.dimension IN ('era','origin')
            OR (catalog.dimension = 'label' AND NOT EXISTS (
                SELECT 1 FROM labels WHERE musicbrainz_mbid = catalog.label_mbid
            ))
        )
        UNION
        SELECT artist_tag.artist_id, facet.dimension, facet.slug, facet.name
        FROM artist_raw_tag_assignments_v183 artist_tag
        JOIN genre_taxonomy_raw_tag_classifications classification
          ON classification.genre_id = artist_tag.genre_id
         AND classification.classification = 'hybrid'
        JOIN genre_taxonomy_raw_tag_facets assignment
          ON assignment.genre_id = artist_tag.genre_id
        JOIN genre_taxonomy_facet_values facet ON facet.id = assignment.facet_id
        WHERE facet.dimension IN ('era','origin')
        UNION
        SELECT assignment.artist_id, 'scene', entity.slug, entity.name
        FROM artist_scene_assignments assignment
        JOIN scenes entity ON entity.id = assignment.scene_id
        UNION
        SELECT assignment.artist_id, 'label', entity.slug, entity.name
        FROM artist_label_assignments assignment
        JOIN labels entity ON entity.id = assignment.label_id
    """)


def drop_entities_v183_schema(cur) -> None:
    _set_dimension_checks(cur, legacy=True)
    create_artist_facet_assignments_v180_schema(cur)
    for view in (
        "artist_label_assignments",
        "artist_scene_assignments",
        "artist_raw_tag_assignments_v183",
    ):
        cur.execute(f"DROP VIEW IF EXISTS {view}")
    for table in (
        "genre_raw_tag_entities",
        "scene_labels",
        "artist_labels",
        "artist_scenes",
        "label_aliases",
        "scene_aliases",
        "labels",
        "scenes",
    ):
        cur.execute(f"DROP TABLE IF EXISTS {table}")


__all__ = ["create_entities_v183_schema", "drop_entities_v183_schema"]
