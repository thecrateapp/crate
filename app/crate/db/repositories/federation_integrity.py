"""Receiver side of FED7 catalogue integrity: replica digests and bucket repair.

The receiver digests its live replica of a peer exactly as the owner digests
its catalogue, so equal states give equal bucket digests. Repair rewrites only
the buckets that differ, under the FED-D11 fence, and never moves the sync
cursor (H3): a chunk is refused when the receiver already applied changes
newer than the owner's bucket response.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.domain_events import append_domain_event
from crate.db.repositories.federation_catalog_fence import (
    fence_catalog_sync_write,
    looks_like_opaque_cursor,
)
from crate.db.repositories.federation_manifest_import import (
    apply_federation_manifest_page,
)
from crate.db.repositories.global_catalog_dirty_sources import (
    enqueue_federated_dirty_source,
)
from crate.db.tx import optional_scope, read_scope, transaction_scope
from crate.federation.integrity import DigestCollector, parse_bucket_id

_PAGE_SIZE = 5000
_UPSERT_CHUNK = 500

_LIVE_ROWS_SQL = """
    SELECT entity_type, remote_entity_uid, title, artist, album, year,
           track_number, disc_number
    FROM federation_catalog_items items
    WHERE items.node_uid = CAST(:node_uid AS uuid)
      AND items.deleted_at IS NULL
      AND (items.entity_type, items.remote_entity_uid COLLATE "C")
          > (:after_type, CAST(:after_uid AS text) COLLATE "C")
      {bucket_filter}
    ORDER BY items.entity_type, items.remote_entity_uid COLLATE "C"
    LIMIT :limit
"""

# A row belongs to a bucket when its uid starts with the bucket's prefix: the
# same rule as ``bucket_id`` (``uid[:prefix_len]``) on both sides.
_IN_BUCKETS_SQL = """
    EXISTS (
        SELECT 1
        FROM unnest(CAST(:bucket_types AS text[]), CAST(:bucket_prefixes AS text[]))
            AS bucket(entity_type, prefix)
        WHERE bucket.entity_type = items.entity_type
          AND starts_with(items.remote_entity_uid, bucket.prefix)
    )
"""


class IntegrityRepairStale(RuntimeError):
    """The repair cannot run now: the replica moved on or is mid-session.

    Raised when the receiver applied changes newer than the owner's bucket
    response, or when the locked cursor is not an opaque delta cursor (a
    manifest or snapshot session holds a partial checkpoint).
    """


def add_row_to_collector(collector: DigestCollector, row: Mapping[Any, Any]) -> None:
    """Feed one stored replica row to a collector.

    The one receiver-side field mapping, the counterpart of the owner's
    ``add_item_to_collector``: the fingerprint columns (H1) as stored.
    """
    collector.add(
        str(row["entity_type"]),
        str(row["remote_entity_uid"]),
        title=row["title"],
        artist=row["artist"],
        album=row["album"],
        year=row["year"],
        track_number=row["track_number"],
        disc_number=row["disc_number"],
    )


def _parse_ids(ids: list[str]) -> list[tuple[str, str, str]]:
    parsed = []
    for bucket in ids:
        entity_type, prefix = parse_bucket_id(bucket)
        parsed.append((bucket, entity_type, prefix))
    return parsed


def local_bucket_digests(
    node_uid: str,
    prefix_lens: dict[str, int],
    *,
    only: list[str] | None = None,
    session: Session | None = None,
) -> dict[str, str]:
    """Bucket digests of the live replica of ``node_uid``.

    Without ``only`` every live row is digested at ``prefix_lens``. With
    ``only``, just those bucket ids, each with its own collector at its own
    prefix length (absent ids hold no live row). Rows are read in keyset pages
    of ``_PAGE_SIZE`` in the collector's strict (type, uid) byte order.
    """
    wanted = _parse_ids(only) if only is not None else None
    if wanted is not None and not wanted:
        return {}
    by_type: dict[str, list[tuple[str, str]]] = {}
    for bucket, entity_type, prefix in wanted or []:
        by_type.setdefault(entity_type, []).append((bucket, prefix))
    full = DigestCollector() if wanted is None else None
    per_bucket = {bucket: DigestCollector() for bucket, _, _ in wanted or []}

    sql = text(
        _LIVE_ROWS_SQL.format(
            bucket_filter="" if wanted is None else f"AND {_IN_BUCKETS_SQL}"
        )
    )
    params: dict[str, Any] = {"node_uid": node_uid, "limit": _PAGE_SIZE}
    if wanted is not None:
        params["bucket_types"] = [entity_type for _, entity_type, _ in wanted]
        params["bucket_prefixes"] = [prefix for _, _, prefix in wanted]

    def _impl(current: Session) -> dict[str, str]:
        after_type, after_uid = "", ""
        while True:
            rows = (
                current.execute(
                    sql, {**params, "after_type": after_type, "after_uid": after_uid}
                )
                .mappings()
                .all()
            )
            for row in rows:
                if full is not None:
                    add_row_to_collector(full, row)
                    continue
                uid = str(row["remote_entity_uid"])
                for bucket, prefix in by_type.get(str(row["entity_type"]), ()):
                    if uid.startswith(prefix):
                        add_row_to_collector(per_bucket[bucket], row)
            if len(rows) < _PAGE_SIZE:
                break
            after_type = str(rows[-1]["entity_type"])
            after_uid = str(rows[-1]["remote_entity_uid"])
        if full is not None:
            return full.finish(prefix_lens)[1]
        digests: dict[str, str] = {}
        for bucket, entity_type, prefix in wanted or []:
            _, found = per_bucket[bucket].finish({entity_type: len(prefix)})
            if bucket in found:
                digests[bucket] = found[bucket]
        return digests

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def _bucket_items(
    buckets: dict[str, dict], parsed: list[tuple[str, str, str]]
) -> list[dict]:
    """Every item of the response, checked against the bucket it came in."""
    items: list[dict] = []
    for bucket, entity_type, prefix in parsed:
        entry = buckets.get(bucket) or {}
        for item in entry.get("items") or []:
            if not isinstance(item, dict):
                raise ValueError(f"bucket {bucket} holds a non-object item")
            uid = str(item.get("remote_entity_uid") or "")
            if str(item.get("entity_type") or "") != entity_type or not (
                uid and uid.startswith(prefix)
            ):
                raise ValueError(f"bucket {bucket} holds an item outside it")
            items.append(item)
    return items


def apply_integrity_bucket_repair(
    *,
    node_uid: str,
    buckets: dict[str, dict],
    owner_watermark: int,
    sync_generation: int,
) -> dict:
    """Make the replica's buckets equal to the owner's bucket response.

    One transaction: fence (FED-D11), refuse while the stored cursor is not
    an opaque delta cursor or when the response is older than the receiver's
    applied cursor (``IntegrityRepairStale``, nothing written), upsert every item as
    a manifest page does, tombstone the bucket's live rows the response does
    not hold, then re-digest the buckets and list the ones still differing.
    No cursor column is written.
    """
    parsed = _parse_ids(list(buckets))
    items = _bucket_items(buckets, parsed)
    now = datetime.now(UTC)
    with transaction_scope() as session:
        locked = fence_catalog_sync_write(session, node_uid, sync_generation)
        # Ruling P10: repair re-stamps rows with its own session uid, so it
        # must never write in the middle of a manifest or snapshot session.
        if not looks_like_opaque_cursor(locked.get("cursor")):
            raise IntegrityRepairStale(
                f"peer {node_uid} replica is mid-session (no delta cursor)"
            )
        applied_through = locked.get("last_applied_cursor")
        if applied_through is not None and int(applied_through) > int(owner_watermark):
            raise IntegrityRepairStale(
                f"peer {node_uid} replica applied sequence {int(applied_through)}, "
                f"newer than the bucket response at {int(owner_watermark)}"
            )
        repair_uid = str(uuid4())
        upserted = 0
        for start in range(0, len(items), _UPSERT_CHUNK):
            upserted += int(
                apply_federation_manifest_page(
                    node_uid=node_uid,
                    items=items[start : start + _UPSERT_CHUNK],
                    revision=f"integrity:{int(owner_watermark)}",
                    sync_session_uid=repair_uid,
                    sync_generation=sync_generation,
                    checkpoint=None,
                    session=session,
                )["applied"]
            )
        # Every row the response holds now carries ``repair_uid``; the bucket's
        # other live rows are ghosts the owner no longer has.
        tombstoned = (
            session.execute(
                text(
                    f"""
                    UPDATE federation_catalog_items AS items
                    SET deleted_at = :deleted_at,
                        tombstone_json = CAST(:tombstone AS jsonb)
                    WHERE items.node_uid = CAST(:node_uid AS uuid)
                      AND items.deleted_at IS NULL
                      AND items.last_seen_sync_session_uid IS DISTINCT FROM
                          CAST(:repair_uid AS uuid)
                      AND {_IN_BUCKETS_SQL}
                    RETURNING items.entity_type, items.remote_entity_uid
                    """
                ),
                {
                    "node_uid": node_uid,
                    "repair_uid": repair_uid,
                    "deleted_at": now,
                    "tombstone": json.dumps({"reason": "integrity"}),
                    "bucket_types": [entity_type for _, entity_type, _ in parsed],
                    "bucket_prefixes": [prefix for _, _, prefix in parsed],
                },
            )
            .mappings()
            .all()
        )
        for row in tombstoned:
            enqueue_federated_dirty_source(
                row["entity_type"],
                node_uid,
                str(row["remote_entity_uid"]),
                "delete",
                session=session,
            )
        if tombstoned:
            purged = session.execute(
                text(
                    "DELETE FROM global_content_cache "
                    "WHERE source_node_uid = CAST(:node_uid AS uuid) "
                    "AND remote_entity_uid = ANY(:remote_uids)"
                ),
                {
                    "node_uid": node_uid,
                    "remote_uids": [
                        str(row["remote_entity_uid"]) for row in tombstoned
                    ],
                },
            )
            if int(getattr(purged, "rowcount", 0) or 0):
                append_domain_event(
                    "global_catalog.source.changed",
                    {
                        "node_uid": node_uid,
                        "reason": "integrity_tombstone",
                        "changed_at": now.isoformat(),
                    },
                    scope="global_catalog",
                    subject_key=node_uid,
                    session=session,
                )
        local = local_bucket_digests(
            node_uid, {}, only=[bucket for bucket, _, _ in parsed], session=session
        )
        unrepaired = sorted(
            bucket
            for bucket, _, _ in parsed
            if local.get(bucket) != (buckets.get(bucket) or {}).get("digest")
        )
    return {
        "upserted": upserted,
        "tombstoned": len(tombstoned),
        "unrepaired": unrepaired,
    }


def record_integrity_result(
    node_uid: str,
    *,
    result: dict,
    next_at: datetime,
    sync_generation: int,
    session: Session | None = None,
) -> None:
    """Store the check's result and next due time; fenced, no other column."""
    with optional_scope(session) as current:
        fence_catalog_sync_write(current, node_uid, sync_generation)
        current.execute(
            text(
                """
                UPDATE federation_catalog_cursors
                SET integrity_json = CAST(:result AS jsonb),
                    integrity_next_at = :next_at
                WHERE node_uid = CAST(:node_uid AS uuid)
                """
            ),
            {
                "node_uid": node_uid,
                "result": json.dumps(result, sort_keys=True, default=str),
                "next_at": next_at,
            },
        )


__all__ = [
    "IntegrityRepairStale",
    "add_row_to_collector",
    "apply_integrity_bucket_repair",
    "local_bucket_digests",
    "record_integrity_result",
]
