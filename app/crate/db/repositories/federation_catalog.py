"""Federated catalog sync — local index of remote catalog rows.

Phase 4: upsert, delete, tombstone, manifest, delta, stale markers.
Integrates with the existing hybrid search for local + federated results.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from crate.db.repositories.federation_catalog_fence import (
    CatalogSyncFenced,
    checkpoint_moves_forward,
    declare_catalog_maintenance_write,
    fence_catalog_sync_write,
)
from crate.db.repositories.global_content_cache import invalidate_source_cache
from crate.db.tx import optional_scope, read_scope, transaction_scope
from crate.federation.events import emit_global_catalog_source_changed
from crate.federation.leases import (
    LEASE_VALID_SQL,  # noqa: F401  (re-exported for the read paths)
    METADATA_LEASE_TTL,
    REVOKED_BACKOFF_BASE_S,
    REVOKED_BACKOFF_MAX_S,
    lease_needs_renewal,
)

log = logging.getLogger(__name__)

STALE_THRESHOLD_HOURS = 24


# ── Catalog item CRUD ─────────────────────────────────────────────────────


def upsert_catalog_item(
    node_uid: str,
    remote_entity_uid: str,
    entity_type: str,
    title: str,
    artist: str | None = None,
    album: str | None = None,
    year: str | None = None,
    duration_seconds: int | None = None,
    track_number: int | None = None,
    disc_number: int | None = None,
    remote_revision: str | None = None,
    raw_json: dict | None = None,
    sync_session_uid: str | None = None,
) -> dict:
    now = datetime.now(UTC)
    search_text = " ".join(filter(None, [title, artist or "", album or ""]))

    with transaction_scope() as s:
        declare_catalog_maintenance_write(s)
        s.execute(
            text(
                """
                INSERT INTO federation_catalog_items
                    (node_uid, remote_entity_uid, entity_type, title, artist,
                     album, year, duration_seconds, track_number, disc_number,
                     remote_revision, raw_json, search_vector,
                     last_seen_sync_session_uid)
                VALUES
                    (:node_uid, :reuid, :etype, :title, :artist,
                     :album, :year, :dur, :tn, :dn,
                     :rev, :raw, to_tsvector('simple', :search_text),
                     CAST(:sync_session_uid AS uuid))
                ON CONFLICT (node_uid, entity_type, remote_entity_uid) DO UPDATE SET
                    title = :title2, artist = :artist2, album = :album2,
                    year = :year2, duration_seconds = :dur2,
                    track_number = :tn2, disc_number = :dn2,
                    remote_revision = :rev2, raw_json = :raw2,
                    search_vector = to_tsvector('simple', :search_text2),
                    deleted_at = NULL, tombstone_json = '{}'::jsonb,
                    indexed_at = :now2,
                    last_seen_sync_session_uid = CAST(:sync_session_uid2 AS uuid)
                """
            ),
            {
                "node_uid": node_uid,
                "reuid": remote_entity_uid,
                "etype": entity_type,
                "title": title,
                "artist": artist,
                "album": album,
                "year": year,
                "dur": duration_seconds,
                "tn": track_number,
                "dn": disc_number,
                "rev": remote_revision,
                "raw": json.dumps(raw_json or {}),
                "search_text": search_text,
                "title2": title,
                "artist2": artist,
                "album2": album,
                "year2": year,
                "dur2": duration_seconds,
                "tn2": track_number,
                "dn2": disc_number,
                "rev2": remote_revision,
                "raw2": json.dumps(raw_json or {}),
                "search_text2": search_text,
                "now2": now,
                "sync_session_uid": sync_session_uid,
                "sync_session_uid2": sync_session_uid,
            },
        )
        from crate.db.repositories.global_catalog_dirty_sources import (
            enqueue_federated_dirty_source,
        )

        enqueue_federated_dirty_source(
            entity_type,  # type: ignore[arg-type]
            node_uid,
            remote_entity_uid,
            "upsert",
            source_revision=remote_revision,
            session=s,
        )

        row = (
            s.execute(
                text(
                    "SELECT * FROM federation_catalog_items "
                    "WHERE node_uid = :uid AND entity_type = :etype AND remote_entity_uid = :reuid"
                ),
                {"uid": node_uid, "etype": entity_type, "reuid": remote_entity_uid},
            )
            .mappings()
            .one()
        )
        return dict(row)


def tombstone_catalog_item(
    node_uid: str,
    remote_entity_uid: str,
    entity_type: str,
    reason: str = "deleted",
) -> None:
    now = datetime.now(UTC)
    with transaction_scope() as s:
        declare_catalog_maintenance_write(s)
        s.execute(
            text(
                "UPDATE federation_catalog_items SET "
                "deleted_at = :now, "
                "tombstone_json = :tombstone "
                "WHERE node_uid = :uid AND entity_type = :etype AND remote_entity_uid = :reuid"
            ),
            {
                "uid": node_uid,
                "etype": entity_type,
                "reuid": remote_entity_uid,
                "now": now,
                "tombstone": json.dumps(
                    {"deleted_at": now.isoformat(), "reason": reason}
                ),
            },
        )
        from crate.db.repositories.global_catalog_dirty_sources import (
            enqueue_federated_dirty_source,
        )

        enqueue_federated_dirty_source(
            entity_type,  # type: ignore[arg-type]
            node_uid,
            remote_entity_uid,
            "delete",
            session=s,
        )
    invalidate_source_cache(node_uid, remote_entity_uid)
    emit_global_catalog_source_changed(
        node_uid=node_uid,
        reason="manifest_tombstone",
        entity_type=entity_type,
        remote_entity_uid=remote_entity_uid,
    )


def tombstone_catalog_items_missing_from_revision(
    node_uid: str, remote_revision: str, *, sync_generation: int
) -> int:
    """Tombstone peer rows absent from a successfully completed full manifest.

    Raises ``CatalogSyncFenced`` without writing when the session is stale.
    """
    if not remote_revision:
        raise ValueError("A completed manifest requires a non-empty revision")

    now = datetime.now(UTC)
    with transaction_scope() as session:
        fence_catalog_sync_write(session, node_uid, sync_generation)
        rows = (
            session.execute(
                text(
                    """
                    UPDATE federation_catalog_items
                    SET
                        deleted_at = :deleted_at,
                        tombstone_json = CAST(:tombstone AS jsonb)
                    WHERE node_uid = CAST(:node_uid AS uuid)
                      AND deleted_at IS NULL
                      AND remote_revision IS DISTINCT FROM :remote_revision
                    RETURNING entity_type, remote_entity_uid
                    """
                ),
                {
                    "node_uid": node_uid,
                    "remote_revision": remote_revision,
                    "deleted_at": now,
                    "tombstone": json.dumps(
                        {
                            "deleted_at": now.isoformat(),
                            "reason": "missing_from_manifest",
                        }
                    ),
                },
            )
            .mappings()
            .all()
        )

        from crate.db.repositories.global_catalog_dirty_sources import (
            enqueue_federated_dirty_source,
        )

        for row in rows:
            enqueue_federated_dirty_source(
                row["entity_type"],
                node_uid,
                str(row["remote_entity_uid"]),
                "delete",
                source_revision=remote_revision,
                session=session,
            )

    for row in rows:
        remote_entity_uid = str(row["remote_entity_uid"])
        invalidate_source_cache(node_uid, remote_entity_uid)
        emit_global_catalog_source_changed(
            node_uid=node_uid,
            reason="manifest_tombstone",
            entity_type=str(row["entity_type"]),
            remote_entity_uid=remote_entity_uid,
        )
    return len(rows)


def tombstone_catalog_items_missing_from_session(
    node_uid: str,
    sync_session_uid: str,
    *,
    sync_generation: int,
    session: Session | None = None,
) -> int:
    """Tombstone unseen rows only after a full snapshot session completes.

    Raises ``CatalogSyncFenced`` without writing when the session is stale.
    With ``session`` it joins the caller's transaction.
    """
    now = datetime.now(UTC)
    with optional_scope(session) as current:
        fence_catalog_sync_write(current, node_uid, sync_generation)
        rows = (
            current.execute(
                text(
                    """
                    UPDATE federation_catalog_items
                    SET deleted_at = :deleted_at,
                        tombstone_json = CAST(:tombstone AS jsonb)
                    WHERE node_uid = CAST(:node_uid AS uuid)
                      AND deleted_at IS NULL
                      AND last_seen_sync_session_uid IS DISTINCT FROM
                          CAST(:sync_session_uid AS uuid)
                    RETURNING entity_type, remote_entity_uid
                    """
                ),
                {
                    "node_uid": node_uid,
                    "sync_session_uid": sync_session_uid,
                    "deleted_at": now,
                    "tombstone": json.dumps(
                        {
                            "deleted_at": now.isoformat(),
                            "reason": "missing_from_snapshot",
                        }
                    ),
                },
            )
            .mappings()
            .all()
        )
        from crate.db.repositories.global_catalog_dirty_sources import (
            enqueue_federated_dirty_source,
        )

        for row in rows:
            enqueue_federated_dirty_source(
                row["entity_type"],
                node_uid,
                str(row["remote_entity_uid"]),
                "delete",
                session=current,
            )
    return len(rows)


def count_catalog_items(node_uid: str) -> dict[str, int]:
    with read_scope() as s:
        rows = (
            s.execute(
                text(
                    "SELECT entity_type, COUNT(*) as cnt "
                    "FROM federation_catalog_items "
                    "WHERE node_uid = :uid AND deleted_at IS NULL "
                    "GROUP BY entity_type"
                ),
                {"uid": node_uid},
            )
            .mappings()
            .all()
        )
        return {r["entity_type"]: r["cnt"] for r in rows}


def cleanup_peer_catalog(node_uid: str) -> int:
    with transaction_scope() as s:
        result = s.execute(
            text("DELETE FROM federation_catalog_items WHERE node_uid = :uid"),
            {"uid": node_uid},
        )
        deleted = int(getattr(result, "rowcount", 0) or 0)
    if deleted:
        invalidate_source_cache(node_uid)
        emit_global_catalog_source_changed(
            node_uid=node_uid,
            reason="peer_catalog_cleared",
        )
    return deleted


def cleanup_old_tombstones(retention_days: int = 90) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    with transaction_scope() as s:
        result = s.execute(
            text(
                "DELETE FROM federation_catalog_items "
                "WHERE deleted_at IS NOT NULL AND deleted_at < :cutoff"
            ),
            {"cutoff": cutoff},
        )
        return int(getattr(result, "rowcount", 0) or 0)


# ── Cursors ───────────────────────────────────────────────────────────────


def upsert_cursor(
    node_uid: str,
    cursor: str | None = None,
    *,
    last_applied_cursor: int | None = None,
    snapshot_cursor: int | None = None,
    sync_session_uid: str | None = None,
    full_verified: bool = False,
    sync_generation: int,
    session: Session | None = None,
) -> dict:
    """Mark a full sync session complete. Fenced like every session write.

    With ``session`` it joins the caller's transaction.
    """
    now = datetime.now(UTC)
    with optional_scope(session) as s:
        fence_catalog_sync_write(s, node_uid, sync_generation)
        s.execute(
            text(
                "INSERT INTO federation_catalog_cursors "
                "(node_uid, cursor, full_sync_completed_at, last_delta_at, "
                "last_applied_cursor, snapshot_cursor, sync_session_uid, "
                "last_full_verified_at, consecutive_failures, retry_after, "
                "last_error, updated_at) "
                "VALUES (:uid, :cursor, :now, :now, :last_applied_cursor, "
                ":snapshot_cursor, CAST(:sync_session_uid AS uuid), "
                "CASE WHEN :full_verified THEN :now ELSE NULL END, "
                "0, NULL, NULL, :now) "
                "ON CONFLICT (node_uid) DO UPDATE SET "
                "cursor = :cursor2, full_sync_completed_at = :now2, "
                "last_delta_at = :now2, "
                "last_applied_cursor = COALESCE(:last_applied_cursor2, "
                "federation_catalog_cursors.last_applied_cursor), "
                "snapshot_cursor = COALESCE(:snapshot_cursor2, "
                "federation_catalog_cursors.snapshot_cursor), "
                "sync_session_uid = CAST(:sync_session_uid2 AS uuid), "
                "last_full_verified_at = CASE WHEN :full_verified2 THEN :now2 "
                "ELSE federation_catalog_cursors.last_full_verified_at END, "
                "consecutive_failures = 0, retry_after = NULL, "
                "last_error = NULL, updated_at = :now2"
            ),
            {
                "uid": node_uid,
                "cursor": cursor,
                "now": now,
                "cursor2": cursor,
                "now2": now,
                "last_applied_cursor": last_applied_cursor,
                "snapshot_cursor": snapshot_cursor,
                "sync_session_uid": sync_session_uid,
                "full_verified": full_verified,
                "last_applied_cursor2": last_applied_cursor,
                "snapshot_cursor2": snapshot_cursor,
                "sync_session_uid2": sync_session_uid,
                "full_verified2": full_verified,
            },
        )
        row = (
            s.execute(
                text("SELECT * FROM federation_catalog_cursors WHERE node_uid = :uid"),
                {"uid": node_uid},
            )
            .mappings()
            .one()
        )
        return dict(row)


LeaseRenewal = Literal["renewed", "restored"]


def renew_catalog_lease(
    node_uid: str,
    *,
    sync_generation: int,
    now: datetime | None = None,
    session: Session | None = None,
) -> LeaseRenewal | None:
    """Renew the peer's metadata lease after a successful, authorised exchange.

    Fenced like every session write. It writes only when the lease is missing,
    past half-life or revoked, so a no-change poll adds no lease write.
    Returns ``"restored"`` when the peer was hidden before this write: it
    cleared a revocation (and its backoff) or replaced an expired lease (G5).
    ``"renewed"`` is any other write (a half-life renewal), ``None`` means
    nothing was due. ``now`` only sets the expiry; ``updated_at`` is the
    database's.
    """
    now = now or datetime.now(UTC)
    with optional_scope(session) as s:
        locked = fence_catalog_sync_write(s, node_uid, sync_generation)
        previous_expiry = locked.get("lease_expires_at")
        restoring = locked.get("lease_revoked_at") is not None
        expired = previous_expiry is not None and previous_expiry <= now
        if not (restoring or lease_needs_renewal(previous_expiry, now=now)):
            return None
        s.execute(
            text(
                "UPDATE federation_catalog_cursors SET "
                "lease_expires_at = :expires_at, lease_revoked_at = NULL, "
                "retry_after = CASE WHEN :restoring THEN NULL ELSE retry_after END, "
                "updated_at = NOW() WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {
                "expires_at": now + METADATA_LEASE_TTL,
                "restoring": restoring,
                "uid": node_uid,
            },
        )
        return "restored" if restoring or expired else "renewed"


def revoke_catalog_lease(
    node_uid: str,
    *,
    sync_generation: int,
    session: Session | None = None,
) -> bool:
    """Hide the peer's rows: the owner answered 401 or 403. Rows are kept.

    Fenced like every session write. An already revoked lease keeps its
    first revocation time. Every refusal, new or repeated, sets
    ``retry_after`` so the scheduler does not ask the owner every tick (F8):
    the delay is the time the peer has been revoked, at least 30 s and at
    most 1 h. As the next poll only comes after that delay, it doubles per
    refusal, the same curve as a sync failure, but it is not one:
    ``consecutive_failures`` and ``last_error`` are left alone. Manual
    "sync now" (``ignore_backoff``) still bypasses it. Returns whether this
    call revoked the lease (False when it was already revoked).
    """
    with optional_scope(session) as s:
        locked = fence_catalog_sync_write(s, node_uid, sync_generation)
        s.execute(
            text(
                "UPDATE federation_catalog_cursors SET "
                "lease_revoked_at = COALESCE(lease_revoked_at, NOW()), "
                "retry_after = NOW() + make_interval(secs => LEAST(:max_s, "
                "GREATEST(:base_s, EXTRACT(EPOCH FROM "
                "NOW() - COALESCE(lease_revoked_at, NOW()))))), "
                "updated_at = NOW() "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {
                "uid": node_uid,
                "base_s": REVOKED_BACKOFF_BASE_S,
                "max_s": REVOKED_BACKOFF_MAX_S,
            },
        )
        return locked.get("lease_revoked_at") is None


def claim_expired_lease_announcements(
    *, session: Session | None = None
) -> list[tuple[str, datetime]]:
    """Claim each lease expiry that has not been announced yet (FED4b).

    One conditional ``UPDATE ... RETURNING`` marks every peer whose lease is
    not revoked, is past ``lease_expires_at`` and whose marker differs from
    that expiry. Only the rows it returns are the caller's to announce, so two
    concurrent sync runs never announce the same crossing twice. A renewal
    writes a later ``lease_expires_at``, which makes the marker differ again.
    Returns ``(node_uid, claimed lease_expires_at)`` pairs; the expiry lets a
    failed announcement be released by compare-and-clear.
    """
    with optional_scope(session) as s:
        rows = s.execute(
            text(
                "UPDATE federation_catalog_cursors SET "
                "lease_expiry_announced_at = lease_expires_at "
                "WHERE lease_revoked_at IS NULL "
                "AND lease_expires_at IS NOT NULL AND lease_expires_at <= NOW() "
                "AND lease_expiry_announced_at IS DISTINCT FROM lease_expires_at "
                "RETURNING node_uid, lease_expires_at"
            )
        ).all()
        return [(str(row[0]), row[1]) for row in rows]


def release_lease_expiry_announcement(
    node_uid: str, claimed_expires_at: datetime, *, session: Session | None = None
) -> bool:
    """Forget the marker of a claim whose announcement failed, so the next run retries.

    Compare-and-clear: only a marker still equal to the claimed expiry is
    cleared, so a newer crossing claimed meanwhile is never clobbered.
    """
    with optional_scope(session) as s:
        result = s.execute(
            text(
                "UPDATE federation_catalog_cursors SET "
                "lease_expiry_announced_at = NULL "
                "WHERE node_uid = CAST(:uid AS uuid) "
                "AND lease_expiry_announced_at = :claimed"
            ),
            {"uid": node_uid, "claimed": claimed_expires_at},
        )
        return bool(cast(CursorResult, result).rowcount)


def save_catalog_sync_checkpoint(
    node_uid: str,
    *,
    revision: str,
    next_page: int,
    page_size: int,
    synced: int,
    next_cursor: str | None = None,
    snapshot_cursor: str | None = None,
    sync_session_uid: str | None = None,
    sync_generation: int,
) -> dict:
    """Persist a resumable full-manifest cursor without marking it complete.

    Fenced like every session write; within one sync session the checkpoint
    only moves forward.
    """
    now = datetime.now(UTC)
    cursor = json.dumps(
        {
            "status": "partial",
            "revision": revision,
            "next_page": max(0, int(next_page)),
            "page_size": max(1, int(page_size)),
            "synced": max(0, int(synced)),
            "next_cursor": next_cursor,
            "snapshot_cursor": snapshot_cursor,
            "sync_session_uid": sync_session_uid,
        },
        sort_keys=True,
    )
    with transaction_scope() as session:
        locked = fence_catalog_sync_write(session, node_uid, sync_generation)
        if checkpoint_moves_forward(locked, sync_session_uid, int(next_page)):
            session.execute(
                text(
                    """
                    UPDATE federation_catalog_cursors
                    SET cursor = :cursor, last_error = NULL, updated_at = :updated_at
                    WHERE node_uid = CAST(:node_uid AS uuid)
                    """
                ),
                {"node_uid": node_uid, "cursor": cursor, "updated_at": now},
            )
        row = (
            session.execute(
                text(
                    "SELECT * FROM federation_catalog_cursors "
                    "WHERE node_uid = CAST(:node_uid AS uuid)"
                ),
                {"node_uid": node_uid},
            )
            .mappings()
            .one()
        )
    return dict(row)


def record_catalog_sync_error(
    node_uid: str, error: str, *, sync_generation: int | None = None
) -> bool:
    """Record a sync failure and its backoff.

    With ``sync_generation``, a superseded session records nothing (and this
    returns ``False``): its failure must not put the newer session in backoff.
    """
    now = datetime.now(UTC)
    with transaction_scope() as session:
        if sync_generation is not None:
            try:
                fence_catalog_sync_write(session, node_uid, sync_generation)
            except CatalogSyncFenced:
                return False
        session.execute(
            text(
                """
                INSERT INTO federation_catalog_cursors
                    (node_uid, last_error, consecutive_failures, retry_after,
                     failure_metadata, updated_at)
                VALUES
                    (CAST(:node_uid AS uuid), :last_error, 1,
                     :updated_at + make_interval(secs => 30),
                     jsonb_build_object('last_error_at', :updated_at), :updated_at)
                ON CONFLICT (node_uid) DO UPDATE SET
                    last_error = EXCLUDED.last_error,
                    consecutive_failures =
                        federation_catalog_cursors.consecutive_failures + 1,
                    retry_after = :updated_at + make_interval(secs => LEAST(
                        3600,
                        (30 * power(
                            2,
                            LEAST(
                                federation_catalog_cursors.consecutive_failures,
                                7
                            )
                        ))::integer
                    )),
                    failure_metadata = jsonb_build_object(
                        'last_error_at', :updated_at,
                        'error', :last_error
                    ),
                    updated_at = EXCLUDED.updated_at
                """
            ),
            {
                "node_uid": node_uid,
                "last_error": error[:4000],
                "updated_at": now,
            },
        )
    return True


def get_cursor(node_uid: str) -> dict | None:
    with read_scope() as s:
        row = (
            s.execute(
                text("SELECT * FROM federation_catalog_cursors WHERE node_uid = :uid"),
                {"uid": node_uid},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None


def is_catalog_stale(node_uid: str) -> bool:
    cursor = get_cursor(node_uid)
    if not cursor:
        return True
    # Empty successful delta pages are peer heartbeats too. Unchanged rows do
    # not need rewriting merely to keep the peer's catalogue fresh.
    last = cursor.get("last_delta_at") or cursor.get("full_sync_completed_at")
    if not last:
        return True
    return datetime.now(UTC) - last > timedelta(hours=STALE_THRESHOLD_HOURS)


def stale_replica_node_uids(node_uids: list[str]) -> set[str]:
    """Peers whose replica exists but has not synced within the freshness budget.

    A peer that never completed a sync has no replica to be stale; remote search
    reaches it under the k rule (FED-D14). One query for every peer.
    """
    if not node_uids:
        return set()
    with read_scope() as s:
        rows = s.execute(
            text(
                """
                SELECT node_uid::text
                FROM federation_catalog_cursors
                WHERE node_uid = ANY(CAST(:uids AS uuid[]))
                  AND full_sync_completed_at IS NOT NULL
                  AND GREATEST(last_delta_at, full_sync_completed_at)
                      < NOW() - make_interval(hours => :hours)
                """
            ),
            {"uids": list(node_uids), "hours": STALE_THRESHOLD_HOURS},
        ).scalars()
        return set(rows)


# ── Search ────────────────────────────────────────────────────────────────


_FED_SEARCH_SQL = """
SELECT
    node_uid, remote_entity_uid, entity_type, title, artist, album,
    year, duration_seconds, track_number, disc_number,
    ts_rank(search_vector, to_tsquery('simple', :fts_query)) AS score
FROM federation_catalog_items
WHERE deleted_at IS NULL
  AND search_vector @@ to_tsquery('simple', :fts_query)
  AND entity_type = :entity_type
  AND (:node_uid IS NULL OR node_uid = :node_uid)
ORDER BY score DESC
LIMIT :limit
"""


def search_federated_catalog(
    query: str,
    entity_type: str,
    limit: int = 20,
    node_uid: str | None = None,
) -> list[dict]:
    from crate.db.queries.browse_media_search import build_fts_query

    fts_query = build_fts_query(query)
    if not fts_query:
        return []

    with read_scope() as s:
        rows = (
            s.execute(
                text(_FED_SEARCH_SQL),
                {
                    "fts_query": fts_query,
                    "entity_type": entity_type,
                    "limit": limit,
                    "node_uid": node_uid,
                },
            )
            .mappings()
            .all()
        )

        results = []
        for row in rows:
            item = dict(row)
            item["origin"] = "remote"
            item["availability"] = {"catalog": True, "stream": False, "import": False}
            if is_catalog_stale(row["node_uid"]):
                item["stale"] = True
            results.append(item)

        return results
