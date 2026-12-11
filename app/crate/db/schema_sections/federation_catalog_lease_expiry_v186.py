"""FED4b: marker for the once-per-crossing lease expiry announcement.

``lease_expiry_announced_at`` holds the ``lease_expires_at`` value whose
crossing was already announced. A renewal writes a later expiry, so the marker
differs again and the next crossing is announced once more.
"""

FEDERATION_CATALOG_LEASE_EXPIRY_STATEMENTS = (
    """
    ALTER TABLE federation_catalog_cursors
        ADD COLUMN IF NOT EXISTS lease_expiry_announced_at TIMESTAMPTZ
    """,
)


def create_federation_catalog_lease_expiry_v186_schema(cur) -> None:
    for statement in FEDERATION_CATALOG_LEASE_EXPIRY_STATEMENTS:
        cur.execute(statement)


def drop_federation_catalog_lease_expiry_v186_schema(cur) -> None:
    cur.execute(
        "ALTER TABLE federation_catalog_cursors "
        "DROP COLUMN IF EXISTS lease_expiry_announced_at"
    )


__all__ = [
    "FEDERATION_CATALOG_LEASE_EXPIRY_STATEMENTS",
    "create_federation_catalog_lease_expiry_v186_schema",
    "drop_federation_catalog_lease_expiry_v186_schema",
]
