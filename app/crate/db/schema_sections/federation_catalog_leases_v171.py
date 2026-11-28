"""Federation FED4 per-peer metadata leases on the catalog cursor.

``lease_expires_at`` is how long the receiver keeps showing a peer's replicated
metadata without hearing from it; ``lease_revoked_at`` is set when the owner
answered 401 or 403. Expiry and revocation hide rows, they never delete them.
Existing replicas get a fresh 24 h lease, and reads treat NULL as valid.
"""

FEDERATION_CATALOG_LEASES_STATEMENTS = (
    """
    ALTER TABLE federation_catalog_cursors
        ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ,
        ADD COLUMN IF NOT EXISTS lease_revoked_at TIMESTAMPTZ
    """,
    """
    UPDATE federation_catalog_cursors
    SET lease_expires_at = NOW() + INTERVAL '24 hours'
    WHERE full_sync_completed_at IS NOT NULL AND lease_expires_at IS NULL
    """,
)


def create_federation_catalog_leases_v171_schema(cur) -> None:
    for statement in FEDERATION_CATALOG_LEASES_STATEMENTS:
        cur.execute(statement)


def drop_federation_catalog_leases_v171_schema(cur) -> None:
    cur.execute(
        "ALTER TABLE federation_catalog_cursors "
        "DROP COLUMN IF EXISTS lease_revoked_at, "
        "DROP COLUMN IF EXISTS lease_expires_at"
    )


__all__ = [
    "FEDERATION_CATALOG_LEASES_STATEMENTS",
    "create_federation_catalog_leases_v171_schema",
    "drop_federation_catalog_leases_v171_schema",
]
