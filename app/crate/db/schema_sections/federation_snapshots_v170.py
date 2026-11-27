"""Federation FED3 catalog snapshots.

`federation_catalog_snapshots` is the owner side: one row per generated
snapshot generation of a permission scope. Block files live on disk under
`storage_dir` (relative to the snapshot root); the row holds only metadata.

`federation_snapshot_imports` is the receiver side: the progress of one
snapshot import per peer and generation. Removing the peer removes its imports,
and at most one import per peer is `published` at a time.
"""

FEDERATION_SNAPSHOTS_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS federation_catalog_snapshots (
        generation_uid UUID PRIMARY KEY,
        scope_digest TEXT NOT NULL,
        contract TEXT NOT NULL,
        schema_version INTEGER NOT NULL,
        watermark BIGINT NOT NULL,
        total_items INTEGER NOT NULL,
        block_items INTEGER NOT NULL,
        blocks_json JSONB NOT NULL DEFAULT '[]',
        storage_dir TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ready', 'retired')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_federation_catalog_snapshots_scope
    ON federation_catalog_snapshots (scope_digest, status, watermark DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS federation_snapshot_imports (
        node_uid UUID NOT NULL REFERENCES federation_nodes(node_uid) ON DELETE CASCADE,
        generation_uid UUID NOT NULL,
        scope_digest TEXT NOT NULL,
        watermark BIGINT NOT NULL,
        total_items INTEGER NOT NULL,
        block_count INTEGER NOT NULL,
        manifest_json JSONB NOT NULL,
        next_block INTEGER NOT NULL DEFAULT 0,
        items_applied INTEGER NOT NULL DEFAULT 0,
        sync_session_uid UUID NOT NULL,
        sync_generation BIGINT NOT NULL,
        status TEXT NOT NULL
            CHECK (status IN ('importing', 'published', 'superseded', 'failed')),
        error TEXT,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        published_at TIMESTAMPTZ,
        PRIMARY KEY (node_uid, generation_uid)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_federation_snapshot_imports_published
    ON federation_snapshot_imports (node_uid) WHERE status = 'published'
    """,
)


def create_federation_snapshots_v170_schema(cur) -> None:
    for statement in FEDERATION_SNAPSHOTS_STATEMENTS:
        cur.execute(statement)


def drop_federation_snapshots_v170_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS federation_snapshot_imports")
    cur.execute("DROP TABLE IF EXISTS federation_catalog_snapshots")


__all__ = [
    "FEDERATION_SNAPSHOTS_STATEMENTS",
    "create_federation_snapshots_v170_schema",
    "drop_federation_snapshots_v170_schema",
]
