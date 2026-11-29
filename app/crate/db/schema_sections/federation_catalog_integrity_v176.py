"""FED7: per-scope digest sets and the receiver's integrity check state.

``federation_catalog_digest_sets`` holds the owner's bucket digests per
permission scope, built on demand by the maintenance worker, and whether the
catalogue change outbox held unpublished intents in the build's snapshot.
``federation_catalog_cursors.integrity_next_at`` and ``integrity_json`` hold
when the receiver checks a peer next and what the last check found.
"""

FEDERATION_CATALOG_INTEGRITY_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS federation_catalog_digest_sets (
        scope_digest TEXT PRIMARY KEY,
        watermark BIGINT,
        built_at TIMESTAMPTZ,
        requested_at TIMESTAMPTZ,
        total_items INTEGER NOT NULL DEFAULT 0,
        prefix_json JSONB NOT NULL DEFAULT '{}'::jsonb,
        buckets_json JSONB NOT NULL DEFAULT '{}'::jsonb,
        outbox_pending BOOLEAN NOT NULL DEFAULT FALSE
    )
    """,
    """
    ALTER TABLE federation_catalog_cursors
        ADD COLUMN IF NOT EXISTS integrity_next_at TIMESTAMPTZ
    """,
    """
    ALTER TABLE federation_catalog_cursors
        ADD COLUMN IF NOT EXISTS integrity_json JSONB NOT NULL DEFAULT '{}'::jsonb
    """,
)


def create_federation_catalog_integrity_v176_schema(cur) -> None:
    for statement in FEDERATION_CATALOG_INTEGRITY_STATEMENTS:
        cur.execute(statement)


def drop_federation_catalog_integrity_v176_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS federation_catalog_digest_sets")
    cur.execute(
        "ALTER TABLE federation_catalog_cursors DROP COLUMN IF EXISTS integrity_next_at"
    )
    cur.execute(
        "ALTER TABLE federation_catalog_cursors DROP COLUMN IF EXISTS integrity_json"
    )


__all__ = [
    "FEDERATION_CATALOG_INTEGRITY_STATEMENTS",
    "create_federation_catalog_integrity_v176_schema",
    "drop_federation_catalog_integrity_v176_schema",
]
