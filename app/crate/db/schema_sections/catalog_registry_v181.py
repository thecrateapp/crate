"""Mirror of the featured labels and scenes the music catalog publishes (181).

``catalog_registry_entries`` is filled by a background task (never by a request)
so the admin Scenes and Labels tabs read Postgres, not the catalog service. Rows
are keyed by catalog version, so a sync replaces one version and a failed sync
leaves the previous one in place.
"""


def create_catalog_registry_v181_schema(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS catalog_registry_entries (
            kind TEXT NOT NULL CHECK (kind IN ('label', 'scene')),
            entry_key TEXT NOT NULL,
            catalog_version TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('published', 'candidate')),
            slug TEXT CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            name TEXT NOT NULL,
            mark TEXT CHECK (
                mark IN ('reviewed', 'draft', 'fixed', 'fixed_unreviewed', 'tag_only')
            ),
            record JSONB NOT NULL,
            evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
            synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (kind, entry_key, catalog_version)
        )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_catalog_registry_entries_version "
        "ON catalog_registry_entries(kind, catalog_version, state)"
    )


def drop_catalog_registry_v181_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS catalog_registry_entries")


__all__ = [
    "create_catalog_registry_v181_schema",
    "drop_catalog_registry_v181_schema",
]
