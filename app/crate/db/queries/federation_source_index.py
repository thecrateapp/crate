"""Search the source index (``federation_catalog_items``) of replicated peers.

A peer with a fresh full replica answers federated search from here instead of
being asked live (FED3). Both reads are one statement over every peer, and
both re-check the peer itself, so a peer that is revoked, disabled or switched
to ``on_demand`` disappears from search at once, whoever calls them.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.queries.browse_media_search import build_fts_query
from crate.db.tx import read_scope
from crate.federation.leases import lease_valid_sql

# The peer is approved, enabled and keeps a full replica (FED-D2, FED-D8).
# ``federation_nodes`` has no ``deleted_at``: removing a peer deletes its row.
_SERVABLE_PEER = """
    peer.trust_state = 'approved'
    AND peer.disabled_at IS NULL
    AND (peer.policy_json ->> 'replication') IS DISTINCT FROM 'on_demand'
"""

# The peer's metadata lease (FED-D7): revoked or expired hides, never deletes.
# A peer without a cursor row has no replica to hide, so NULL columns read valid.
_LEASE_VALID = lease_valid_sql("lease")

_REPLICA_READY_SQL = f"""
SELECT peer.node_uid::text
FROM federation_nodes AS peer
LEFT JOIN federation_catalog_cursors AS cursors ON cursors.node_uid = peer.node_uid
LEFT JOIN federation_catalog_cursors AS lease ON lease.node_uid = peer.node_uid
WHERE peer.node_uid = ANY(CAST(:uids AS uuid[]))
  AND {_SERVABLE_PEER}
  AND {_LEASE_VALID}
  AND (
      cursors.full_sync_completed_at IS NOT NULL
      OR EXISTS (
          SELECT 1
          FROM federation_snapshot_imports AS imports
          WHERE imports.node_uid = peer.node_uid
            AND imports.status = 'published'
      )
  )
"""

_SEARCH_SQL = f"""
WITH matches AS (
    SELECT
        item.id, item.node_uid, item.remote_entity_uid, item.entity_type,
        item.title, item.artist, item.album, item.year, item.duration_seconds,
        item.track_number, item.disc_number,
        ts_rank(item.search_vector, to_tsquery('simple', :fts)) AS rank
    FROM federation_catalog_items AS item
    JOIN federation_nodes AS peer ON peer.node_uid = item.node_uid
    LEFT JOIN federation_catalog_cursors AS lease ON lease.node_uid = item.node_uid
    WHERE item.node_uid = ANY(CAST(:uids AS uuid[]))
      AND item.deleted_at IS NULL
      AND (item.expires_at IS NULL OR item.expires_at > NOW())
      AND item.search_vector @@ to_tsquery('simple', :fts)
      AND {_SERVABLE_PEER}
      AND {_LEASE_VALID}
),
ranked AS (
    SELECT
        matches.*,
        ROW_NUMBER() OVER (
            PARTITION BY entity_type ORDER BY rank DESC, id
        ) AS position
    FROM matches
)
SELECT
    node_uid::text AS node_uid, remote_entity_uid, entity_type, title, artist,
    album, year, duration_seconds, track_number, disc_number
FROM ranked
WHERE position <= :limit_per_type
ORDER BY entity_type, position
"""


def replica_ready_node_uids(
    node_uids: list[str], *, session: Session | None = None
) -> set[str]:
    """Peers whose replica can answer search: servable, and synced or imported.

    A replica is ready once a full sync completed or a snapshot import was
    published. Freshness is the caller's concern (``stale_replica_node_uids``).
    """
    if not node_uids:
        return set()

    def _impl(current: Session) -> set[str]:
        rows = current.execute(text(_REPLICA_READY_SQL), {"uids": list(node_uids)})
        return set(rows.scalars())

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def search_source_index(
    query: str,
    *,
    node_uids: list[str],
    limit_per_type: int,
    session: Session | None = None,
) -> list[dict]:
    """The best ``limit_per_type`` source-index rows per entity type.

    Rows come from the given peers only, never deleted or past their lease
    (FED-D7), and only while the peer stays servable.
    """
    fts = build_fts_query(query)
    if not fts or not node_uids or limit_per_type <= 0:
        return []
    params = {"fts": fts, "uids": list(node_uids), "limit_per_type": limit_per_type}

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(text(_SEARCH_SQL), params).mappings().all()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = ["replica_ready_node_uids", "search_source_index"]
