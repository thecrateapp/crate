"""Scene and label entities and their memberships (183)."""


def create_entities_v183_schema(cur) -> None:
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


def drop_entities_v183_schema(cur) -> None:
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
