"""Per-peer metadata leases for replicated federation catalogs (FED-D7).

The receiver holds one lease per peer on ``federation_catalog_cursors``. An
expired or revoked lease hides the peer's rows from reads; it never deletes
them, and playback always revalidates with the owner.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

METADATA_LEASE_TTL = timedelta(hours=24)
LEASE_RENEW_REMAINING = timedelta(hours=12)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# The owner answers these when it no longer authorises our catalogue reads.
REVOKING_STATUSES = frozenset({401, 403})
# A refused poll backs off like a sync failure (30 s, doubling, capped at 1 h)
# without counting as one; see ``revoke_catalog_lease``.
REVOKED_BACKOFF_BASE_S = 30
REVOKED_BACKOFF_MAX_S = 3600


class CatalogAccessRevoked(RuntimeError):
    """The owner refused a catalogue exchange with 401 or 403 (FED-D7).

    Carries the status only, never the response body.
    """

    def __init__(self, http_status: int) -> None:
        self.http_status = int(http_status)
        super().__init__(f"owner refused catalog access (HTTP {self.http_status})")


def lease_needs_renewal(expires_at: datetime | None, *, now: datetime) -> bool:
    """True when there is no lease or less than half of it is left."""
    return expires_at is None or (expires_at - now) < LEASE_RENEW_REMAINING


def lease_valid_sql(alias: str = "c") -> str:
    """SQL predicate for a valid lease on the cursor table aliased ``alias``.

    A NULL expiry is valid (legacy rows); revocation always hides.
    """
    if not isinstance(alias, str) or not _IDENTIFIER.fullmatch(alias):
        raise ValueError(f"lease alias must be a plain SQL identifier: {alias!r}")
    return (
        f"({alias}.lease_revoked_at IS NULL AND "
        f"({alias}.lease_expires_at IS NULL OR {alias}.lease_expires_at > NOW()))"
    )


LEASE_VALID_SQL = lease_valid_sql()

__all__ = [
    "LEASE_RENEW_REMAINING",
    "LEASE_VALID_SQL",
    "METADATA_LEASE_TTL",
    "REVOKED_BACKOFF_BASE_S",
    "REVOKED_BACKOFF_MAX_S",
    "REVOKING_STATUSES",
    "CatalogAccessRevoked",
    "lease_needs_renewal",
    "lease_valid_sql",
]
