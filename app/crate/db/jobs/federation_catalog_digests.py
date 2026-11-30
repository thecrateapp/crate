"""Owner-side federation catalog digest sets (maintenance worker writes)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from crate.db.advisory_locks import try_session_lock
from crate.db.tx import optional_scope

# Session advisory lock held for a whole digest refresh run (hashed with
# ``hashtext`` by ``try_session_lock``).
CATALOG_DIGEST_REFRESH_LOCK_KEY = "federation:catalog-digests:refresh"

_COLUMNS = (
    "scope_digest, watermark, built_at, requested_at, total_items, "
    "prefix_json, buckets_json, outbox_pending"
)

_RECORD_SQL = text(
    """
    INSERT INTO federation_catalog_digest_sets
        (scope_digest, watermark, built_at, total_items, prefix_json, buckets_json,
         outbox_pending)
    VALUES
        (:scope_digest, :watermark, COALESCE(CAST(:built_at AS timestamptz), NOW()), :total_items,
         :prefix_json, :buckets_json, :outbox_pending)
    ON CONFLICT (scope_digest) DO UPDATE SET
        watermark = EXCLUDED.watermark,
        built_at = EXCLUDED.built_at,
        total_items = EXCLUDED.total_items,
        prefix_json = EXCLUDED.prefix_json,
        buckets_json = EXCLUDED.buckets_json,
        outbox_pending = EXCLUDED.outbox_pending
    """
).bindparams(
    bindparam("prefix_json", type_=JSONB),
    bindparam("buckets_json", type_=JSONB),
)


@contextmanager
def digest_refresh_lock() -> Iterator[bool]:
    """Try to hold the digest refresh lock for the block; yield whether it is held."""
    with try_session_lock(CATALOG_DIGEST_REFRESH_LOCK_KEY) as acquired:
        yield acquired


def get_digest_set(scope_digest: str, *, session: Session | None = None) -> dict | None:
    """Return the scope's digest set row, or None."""
    with optional_scope(session) as current:
        row = (
            current.execute(
                text(
                    f"SELECT {_COLUMNS} FROM federation_catalog_digest_sets "
                    "WHERE scope_digest = :scope_digest"
                ),
                {"scope_digest": scope_digest},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None


def request_digest_set(scope_digest: str, *, session: Session | None = None) -> None:
    """Stamp ``requested_at`` so the next refresh builds the scope's set."""
    with optional_scope(session) as current:
        current.execute(
            text(
                """
                INSERT INTO federation_catalog_digest_sets
                    (scope_digest, requested_at)
                VALUES (:scope_digest, NOW())
                ON CONFLICT (scope_digest) DO UPDATE SET requested_at = NOW()
                """
            ),
            {"scope_digest": scope_digest},
        )


def record_digest_set(row: dict, *, session: Session | None = None) -> None:
    """Store a built set; ``requested_at`` is left untouched.

    ``row["outbox_pending"]`` (default False) says whether unpublished change
    intents existed in the build's snapshot.

    ``row["built_at"]`` should be the time the build started, so a request that
    arrives while it runs still counts as newer than the set.
    """
    built_at = row.get("built_at")
    values = {
        "scope_digest": row["scope_digest"],
        "watermark": int(row["watermark"]),
        "built_at": built_at if isinstance(built_at, datetime) else None,
        "total_items": int(row["total_items"]),
        "prefix_json": dict(row["prefix_json"]),
        "buckets_json": dict(row["buckets_json"]),
        "outbox_pending": bool(row.get("outbox_pending", False)),
    }
    with optional_scope(session) as current:
        current.execute(_RECORD_SQL, values)


def scopes_needing_digest_build(*, session: Session | None = None) -> list[str]:
    """Scopes requested since their set was last built (or never built)."""
    with optional_scope(session) as current:
        rows = current.execute(
            text(
                """
                SELECT scope_digest FROM federation_catalog_digest_sets
                WHERE requested_at IS NOT NULL
                  AND (built_at IS NULL OR built_at < requested_at)
                ORDER BY requested_at, scope_digest
                """
            )
        ).scalars()
        return [str(r) for r in rows]


def delete_digest_sets_except(
    scope_digests: list[str], *, session: Session | None = None
) -> int:
    """Delete every set whose scope is not listed; return how many."""
    with optional_scope(session) as current:
        result = current.execute(
            text(
                "DELETE FROM federation_catalog_digest_sets "
                "WHERE NOT (scope_digest = ANY(:digests))"
            ),
            {"digests": list(scope_digests)},
        )
        return int(getattr(result, "rowcount", 0) or 0)


__all__ = [
    "CATALOG_DIGEST_REFRESH_LOCK_KEY",
    "delete_digest_sets_except",
    "digest_refresh_lock",
    "get_digest_set",
    "record_digest_set",
    "request_digest_set",
    "scopes_needing_digest_build",
]
