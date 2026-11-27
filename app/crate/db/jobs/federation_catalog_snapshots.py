"""Owner-side federation catalog snapshot writes (maintenance worker only)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from crate.db.engine import get_session_factory
from crate.db.tx import optional_scope

_INSERT_SQL = text(
    """
    INSERT INTO federation_catalog_snapshots
        (generation_uid, scope_digest, contract, schema_version, watermark,
         total_items, block_items, blocks_json, storage_dir, status)
    VALUES
        (CAST(:generation_uid AS uuid), :scope_digest, :contract, :schema_version,
         :watermark, :total_items, :block_items, :blocks_json, :storage_dir, 'ready')
    """
).bindparams(bindparam("blocks_json", type_=JSONB))

_RETURNING = "generation_uid::text AS generation_uid, scope_digest, storage_dir"


@contextmanager
def snapshot_read_session() -> Iterator[Session]:
    """Open a session pinned to one repeatable-read, read-only snapshot.

    Every read through it sees the catalogue as of its first statement, so a
    snapshot generation equals the catalogue at its watermark.
    """
    session = get_session_factory()()
    try:
        session.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        )
        yield session
    finally:
        session.rollback()
        session.close()


def record_catalog_snapshot(row: dict, *, session: Session | None = None) -> None:
    """Register a fully written generation as `ready`."""
    values = {
        "generation_uid": str(row["generation_uid"]),
        "scope_digest": row["scope_digest"],
        "contract": row["contract"],
        "schema_version": int(row["schema_version"]),
        "watermark": int(row["watermark"]),
        "total_items": int(row["total_items"]),
        "block_items": int(row["block_items"]),
        "blocks_json": list(row["blocks"]),
        "storage_dir": row["storage_dir"],
    }

    def _impl(current: Session) -> None:
        current.execute(_INSERT_SQL, values)

    with optional_scope(session) as current:
        _impl(current)


def retire_catalog_snapshots(
    scope_digest: str, *, keep: int = 2, session: Session | None = None
) -> list[dict]:
    """Retire every ready generation of a scope beyond the newest `keep`.

    Returns the retired rows, with `storage_dir`, so the caller deletes files.
    """

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text(
                f"""
                UPDATE federation_catalog_snapshots
                SET status = 'retired'
                WHERE generation_uid IN (
                    SELECT generation_uid FROM federation_catalog_snapshots
                    WHERE scope_digest = :scope_digest AND status = 'ready'
                    ORDER BY watermark DESC, created_at DESC, generation_uid DESC
                    OFFSET :keep
                )
                RETURNING {_RETURNING}
                """
            ),
            {"scope_digest": scope_digest, "keep": max(0, int(keep))},
        ).mappings()
        return [dict(r) for r in rows]

    with optional_scope(session) as current:
        return _impl(current)


def delete_catalog_snapshots_except(
    scope_digests: list[str], *, session: Session | None = None
) -> list[dict]:
    """Delete every snapshot row whose scope is not listed; return them."""

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text(
                f"""
                DELETE FROM federation_catalog_snapshots
                WHERE NOT (scope_digest = ANY(:digests))
                RETURNING {_RETURNING}
                """
            ),
            {"digests": list(scope_digests)},
        ).mappings()
        return [dict(r) for r in rows]

    with optional_scope(session) as current:
        return _impl(current)


__all__ = [
    "delete_catalog_snapshots_except",
    "record_catalog_snapshot",
    "retire_catalog_snapshots",
    "snapshot_read_session",
]
