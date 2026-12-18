"""Receiver-side federation snapshot import reads."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

_COLUMNS = """
    node_uid::text AS node_uid, generation_uid::text AS generation_uid,
    scope_digest, watermark, total_items, block_count, manifest_json,
    next_block, items_applied, sync_session_uid::text AS sync_session_uid,
    sync_generation, status, error, started_at, published_at
"""


def _first(sql: str, params: dict, session: Session | None) -> dict | None:
    def _impl(current: Session) -> dict | None:
        row = current.execute(text(sql), params).mappings().first()
        return dict(row) if row is not None else None

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def get_snapshot_import(
    node_uid: str, generation_uid: str, *, session: Session | None = None
) -> dict | None:
    """Return one peer's import of one generation, or None."""
    return _first(
        f"""
        SELECT {_COLUMNS} FROM federation_snapshot_imports
        WHERE node_uid = CAST(:node_uid AS uuid)
          AND generation_uid = CAST(:generation_uid AS uuid)
        """,
        {"node_uid": node_uid, "generation_uid": generation_uid},
        session,
    )


def get_published_snapshot_import(
    node_uid: str, *, session: Session | None = None
) -> dict | None:
    """Return the peer's published import, or None."""
    return _first(
        f"""
        SELECT {_COLUMNS} FROM federation_snapshot_imports
        WHERE node_uid = CAST(:node_uid AS uuid) AND status = 'published'
        """,
        {"node_uid": node_uid},
        session,
    )


__all__ = ["get_published_snapshot_import", "get_snapshot_import"]
