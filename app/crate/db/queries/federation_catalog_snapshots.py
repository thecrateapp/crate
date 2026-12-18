"""Owner-side federation catalog snapshot reads."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

_COLUMNS = """
    generation_uid::text AS generation_uid, scope_digest, contract,
    schema_version, watermark, total_items, block_items,
    blocks_json AS blocks, storage_dir, status, created_at
"""


def _fetch(sql: str, params: dict, session: Session | None) -> list[dict]:
    def _impl(current: Session) -> list[dict]:
        return [dict(r) for r in current.execute(text(sql), params).mappings()]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def get_ready_catalog_snapshot(
    scope_digest: str, *, session: Session | None = None
) -> dict | None:
    """Return the newest ready generation of a scope, or None."""
    rows = _fetch(
        f"""
        SELECT {_COLUMNS} FROM federation_catalog_snapshots
        WHERE scope_digest = :scope_digest AND status = 'ready'
        ORDER BY watermark DESC, created_at DESC, generation_uid DESC
        LIMIT 1
        """,
        {"scope_digest": scope_digest},
        session,
    )
    return rows[0] if rows else None


def get_catalog_snapshot(
    generation_uid: str, *, session: Session | None = None
) -> dict | None:
    """Return one generation by id, in any status, or None."""
    rows = _fetch(
        f"""
        SELECT {_COLUMNS} FROM federation_catalog_snapshots
        WHERE generation_uid = CAST(:generation_uid AS uuid)
        """,
        {"generation_uid": generation_uid},
        session,
    )
    return rows[0] if rows else None


def list_ready_catalog_snapshots(*, session: Session | None = None) -> list[dict]:
    """Return every ready generation, newest first within each scope."""
    return _fetch(
        f"""
        SELECT {_COLUMNS} FROM federation_catalog_snapshots
        WHERE status = 'ready'
        ORDER BY scope_digest, watermark DESC, created_at DESC, generation_uid DESC
        """,
        {},
        session,
    )


__all__ = [
    "get_catalog_snapshot",
    "get_ready_catalog_snapshot",
    "list_ready_catalog_snapshots",
]
