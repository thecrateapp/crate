"""Scene and label entities and their memberships (183)."""

from crate.db.schema_sections.ai_action_artist_facets_v174 import V174_ACTIONS_SQL
from crate.db.schema_sections.ai_action_error_inbox_v145 import _action_checks
from crate.db.schema_sections.artist_facet_assignments_v180 import (
    create_artist_facet_assignments_v180_schema,
)

V183_NEW_ACTIONS = ("scenes.description.generate", "labels.description.generate")
V183_ACTIONS_SQL = V174_ACTIONS_SQL + "".join(
    f",'{action}'" for action in V183_NEW_ACTIONS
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
    migrate_entity_facets_v183(cur)
    create_entity_assignment_views_v183(cur)
    _create_facet_read_adapter(cur)
    _set_dimension_checks(cur, legacy=False)
    _action_checks(cur, V183_ACTIONS_SQL, keep_history=False)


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
    cur.execute("""
        CREATE TABLE IF NOT EXISTS label_mbid_aliases (
            musicbrainz_mbid TEXT PRIMARY KEY,
            label_id INTEGER NOT NULL REFERENCES labels(id) ON DELETE CASCADE
        )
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

    cur.execute("""
        CREATE TABLE IF NOT EXISTS entity_migration_report (
            kind TEXT NOT NULL,
            detail JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (kind, detail)
        )
    """)


def _entity_match(kind: str, column: str) -> str:
    return f"""
        SELECT entity.id, entity.slug
        FROM {kind}s entity
        LEFT JOIN {kind}_aliases entity_alias
          ON entity_alias.{kind}_id = entity.id AND entity_alias.alias_slug = {column}
        WHERE entity.slug = {column} OR entity_alias.alias_slug IS NOT NULL
        ORDER BY (entity.slug = {column}) DESC, entity.id
        LIMIT 1
    """


def _migrate_approved_facets(cur, kind: str) -> None:
    kind_col = ", kind" if kind == "scene" else ""
    kind_value = ", 'translocal'" if kind == "scene" else ""
    cur.execute(f"""
        WITH approved AS (
            SELECT DISTINCT ON (slug) slug, name
            FROM library_artist_facets
            WHERE dimension = '{kind}'
            ORDER BY slug, updated_at DESC, artist_id
        ), missing AS (
            SELECT approved.*, row_number() OVER (PARTITION BY approved.name ORDER BY approved.slug) AS name_rank
            FROM approved
            LEFT JOIN LATERAL ({_entity_match(kind, "approved.slug")}) entity ON TRUE
            WHERE entity.id IS NULL
        ), stubs AS (
            INSERT INTO {kind}s (slug, name, source{kind_col})
            SELECT missing.slug,
                   CASE WHEN missing.name_rank > 1 OR EXISTS (
                        SELECT 1 FROM {kind}s entity WHERE entity.name = missing.name
                   ) THEN missing.name || ' (' || missing.slug || ')' ELSE missing.name END,
                   'migrated'{kind_value}
            FROM missing ORDER BY missing.slug
            ON CONFLICT DO NOTHING
            RETURNING slug, name
        )
        INSERT INTO entity_migration_report (kind, detail)
        SELECT 'stub', jsonb_build_object('dimension', '{kind}', 'slug', slug, 'name', name)
        FROM stubs
        ON CONFLICT DO NOTHING
    """)
    cur.execute(f"""
        WITH approved AS (
            SELECT facet.*, entity.id AS entity_id, entity.slug AS entity_slug,
                   row_number() OVER (
                       PARTITION BY facet.artist_id, entity.id
                       ORDER BY (facet.slug = entity.slug) DESC, facet.updated_at DESC, facet.slug
                   ) AS rank
            FROM library_artist_facets facet
            JOIN LATERAL ({_entity_match(kind, "facet.slug")}) entity ON TRUE
            WHERE facet.dimension = '{kind}'
        ), inserted AS (
            INSERT INTO artist_{kind}s (artist_id, {kind}_id, source, evidence, created_at)
            SELECT artist_id, entity_id, 'manual', rationale, updated_at
            FROM approved WHERE rank = 1
            ON CONFLICT DO NOTHING
        )
        INSERT INTO entity_migration_report (kind, detail)
        SELECT 'assignment_collision', jsonb_build_object(
            'dimension', '{kind}', 'artist_id', artist_id, 'slug', slug, 'name', name,
            'entity_slug', entity_slug, 'rationale', rationale
        )
        FROM approved WHERE rank > 1
        ON CONFLICT DO NOTHING
    """)
    cur.execute(f"""
        INSERT INTO entity_migration_report (kind, detail)
        SELECT 'unresolved_facet', jsonb_build_object(
            'dimension', '{kind}', 'artist_id', facet.artist_id, 'slug', facet.slug,
            'name', facet.name, 'rationale', facet.rationale
        )
        FROM library_artist_facets facet
        LEFT JOIN LATERAL ({_entity_match(kind, "facet.slug")}) entity ON TRUE
        WHERE facet.dimension = '{kind}' AND entity.id IS NULL
        ON CONFLICT DO NOTHING
    """)


def _migrate_tag_links(cur, kind: str) -> None:
    # Resolve each legacy taxonomy value before importing its aliases, so a
    # newly imported alias cannot change another value's migration target.
    cur.execute(f"""
        CREATE TEMP TABLE entity_v183_{kind}_facets ON COMMIT DROP AS
        SELECT facet.id AS facet_id, facet.slug, facet.name, entity.id AS entity_id
        FROM genre_taxonomy_facet_values facet
        LEFT JOIN LATERAL ({_entity_match(kind, "facet.slug")}) entity ON TRUE
        WHERE facet.dimension = '{kind}'
    """)
    # Values with no entity are deleted below with their aliases and tag
    # links; record what is lost so the operator can recreate them.
    cur.execute(f"""
        INSERT INTO entity_migration_report (kind, detail)
        SELECT 'unmigrated_taxonomy_value', jsonb_build_object(
            'dimension', '{kind}', 'slug', mapping.slug, 'name', mapping.name,
            'alias_count', (
                SELECT count(*) FROM genre_taxonomy_facet_aliases alias
                WHERE alias.facet_id = mapping.facet_id
            ),
            'tag_count', (
                SELECT count(*) FROM genre_taxonomy_raw_tag_facets assignment
                WHERE assignment.facet_id = mapping.facet_id
            )
        )
        FROM entity_v183_{kind}_facets mapping
        WHERE mapping.entity_id IS NULL
        ON CONFLICT DO NOTHING
    """)
    cur.execute(f"""
        INSERT INTO {kind}_aliases (alias_slug, alias_name, {kind}_id)
        SELECT alias.alias_slug, alias.alias_name, mapping.entity_id
        FROM genre_taxonomy_facet_aliases alias
        JOIN entity_v183_{kind}_facets mapping ON mapping.facet_id = alias.facet_id
        WHERE mapping.entity_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM {kind}s entity WHERE entity.slug = alias.alias_slug
        )
        ORDER BY alias.alias_slug
        ON CONFLICT DO NOTHING
    """)
    cur.execute(f"""
        INSERT INTO entity_migration_report (kind, detail)
        SELECT 'alias_conflict', jsonb_build_object(
            'dimension', '{kind}', 'slug', mapping.slug,
            'alias_slug', alias.alias_slug, 'alias_name', alias.alias_name
        )
        FROM genre_taxonomy_facet_aliases alias
        JOIN entity_v183_{kind}_facets mapping ON mapping.facet_id = alias.facet_id
        LEFT JOIN LATERAL ({_entity_match(kind, "alias.alias_slug")}) owner ON TRUE
        WHERE mapping.entity_id IS NOT NULL AND owner.id IS DISTINCT FROM mapping.entity_id
        ON CONFLICT DO NOTHING
    """)
    cur.execute(f"""
        INSERT INTO genre_raw_tag_entities (genre_id, {kind}_id)
        SELECT assignment.genre_id, mapping.entity_id
        FROM genre_taxonomy_raw_tag_facets assignment
        JOIN entity_v183_{kind}_facets mapping ON mapping.facet_id = assignment.facet_id
        WHERE mapping.entity_id IS NOT NULL
        ON CONFLICT DO NOTHING
    """)
    cur.execute(f"DROP TABLE entity_v183_{kind}_facets")


def _migrate_catalog_label_entities(cur) -> None:
    cur.execute("""
        CREATE TEMP TABLE entity_v183_catalog_labels ON COMMIT DROP AS
        SELECT DISTINCT ON (canonical_mbid) canonical_mbid AS label_mbid, slug, name
        FROM (
            SELECT lower(btrim(label_mbid)) AS canonical_mbid, slug, name, active, artist_id
            FROM library_artist_catalog_facets WHERE dimension = 'label'
        ) catalog
        WHERE canonical_mbid <> ''
        ORDER BY canonical_mbid, active DESC, slug, artist_id
    """)
    cur.execute(f"""
        WITH matches AS (
            SELECT label.label_mbid, entity.id, count(*) OVER (PARTITION BY entity.id) AS claims
            FROM entity_v183_catalog_labels label
            JOIN LATERAL ({_entity_match("label", "label.slug")}) entity ON TRUE
            WHERE NOT EXISTS (SELECT 1 FROM labels WHERE musicbrainz_mbid = label.label_mbid
            UNION ALL SELECT 1 FROM label_mbid_aliases WHERE musicbrainz_mbid = label.label_mbid)
        )
        UPDATE labels entity SET musicbrainz_mbid = matches.label_mbid
        FROM matches
        WHERE matches.id = entity.id AND matches.claims = 1 AND entity.musicbrainz_mbid IS NULL
    """)
    for slug, name in (
        ("catalog.slug", "catalog.name"),
        (
            "catalog.slug || '-' || md5(catalog.label_mbid)",
            "catalog.name || ' (' || catalog.label_mbid || ')'",
        ),
    ):
        cur.execute(f"""
            INSERT INTO labels (slug, name, musicbrainz_mbid, source)
            SELECT {slug}, {name}, label_mbid, 'migrated'
            FROM entity_v183_catalog_labels catalog
            WHERE NOT EXISTS (SELECT 1 FROM labels WHERE musicbrainz_mbid = catalog.label_mbid
                UNION ALL SELECT 1 FROM label_mbid_aliases WHERE musicbrainz_mbid = catalog.label_mbid)
              AND NOT EXISTS (SELECT 1 FROM label_aliases WHERE alias_slug = {slug})
            ORDER BY label_mbid
            ON CONFLICT DO NOTHING
        """)
    cur.execute("""
        INSERT INTO entity_migration_report (kind, detail)
        SELECT 'unresolved_catalog_label', to_jsonb(catalog)
        FROM entity_v183_catalog_labels catalog
        WHERE NOT EXISTS (SELECT 1 FROM labels WHERE musicbrainz_mbid = catalog.label_mbid
                UNION ALL SELECT 1 FROM label_mbid_aliases WHERE musicbrainz_mbid = catalog.label_mbid)
        ON CONFLICT DO NOTHING
    """)
    cur.execute("DROP TABLE entity_v183_catalog_labels")


def migrate_entity_facets_v183(cur) -> None:
    for kind in ("scene", "label"):
        _migrate_approved_facets(cur, kind)
    _migrate_catalog_label_entities(cur)
    for kind in ("scene", "label"):
        _migrate_tag_links(cur, kind)

    for table in _CATALOG_TABLES:
        cur.execute(f"DELETE FROM {table} WHERE dimension = 'scene'")
    cur.execute(
        "DELETE FROM library_artist_facets WHERE dimension IN ('scene','label')"
    )
    cur.execute(
        "DELETE FROM genre_taxonomy_facet_values WHERE dimension IN ('scene','label')"
    )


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
    for table, dimensions in specifications.items():
        constraint = f"{table}_dimension_check"
        cur.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {constraint}")
        cur.execute(f"""
            ALTER TABLE {table} ADD CONSTRAINT {constraint}
            CHECK (dimension IN ({dimensions}))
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
    cur.execute("""
        CREATE OR REPLACE VIEW entity_label_mbids AS
        SELECT musicbrainz_mbid, id AS label_id FROM labels WHERE musicbrainz_mbid IS NOT NULL
        UNION
        SELECT musicbrainz_mbid, label_id FROM label_mbid_aliases
    """)
    for kind in ("scene", "label"):
        role = ", assignment.role" if kind == "label" else ""
        tag_role = ", NULL::text" if kind == "label" else ""
        catalog_rows = (
            """
            UNION ALL
            SELECT catalog.artist_id, entity.label_id, 'catalog', NULL::text, ''::text, catalog.role
            FROM library_artist_catalog_facets catalog
            JOIN entity_label_mbids entity ON entity.musicbrainz_mbid = lower(btrim(catalog.label_mbid))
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


def _create_facet_read_adapter(cur) -> None:
    cur.execute("""
        CREATE OR REPLACE VIEW artist_facet_aliases AS
        SELECT alias.dimension, alias.alias_slug, alias.alias_name, entity.slug, entity.name
        FROM genre_taxonomy_facet_aliases alias
        JOIN genre_taxonomy_facet_values entity ON entity.id = alias.facet_id
        UNION ALL
        SELECT 'scene', alias.alias_slug, alias.alias_name, entity.slug, entity.name
        FROM scene_aliases alias JOIN scenes entity ON entity.id = alias.scene_id
        UNION ALL
        SELECT 'label', alias.alias_slug, alias.alias_name, entity.slug, entity.name
        FROM label_aliases alias JOIN labels entity ON entity.id = alias.label_id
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
                SELECT 1 FROM entity_label_mbids WHERE musicbrainz_mbid = lower(btrim(catalog.label_mbid))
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
    cur.execute("""
        DELETE FROM ai_action_bindings
        WHERE action_id IN ('scenes.description.generate', 'labels.description.generate')
    """)
    _action_checks(cur, V174_ACTIONS_SQL, keep_history=True)
    _set_dimension_checks(cur, legacy=True)
    create_artist_facet_assignments_v180_schema(cur)
    for view in (
        "artist_facet_aliases",
        "artist_label_assignments",
        "artist_scene_assignments",
        "entity_label_mbids",
        "artist_raw_tag_assignments_v183",
    ):
        cur.execute(f"DROP VIEW IF EXISTS {view}")
    for table in (
        "entity_migration_report",
        "genre_raw_tag_entities",
        "scene_labels",
        "artist_labels",
        "artist_scenes",
        "label_mbid_aliases",
        "label_aliases",
        "scene_aliases",
        "labels",
        "scenes",
    ):
        cur.execute(f"DROP TABLE IF EXISTS {table}")


__all__ = ["create_entities_v183_schema", "drop_entities_v183_schema"]
