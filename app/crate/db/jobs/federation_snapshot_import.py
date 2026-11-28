"""Receiver-side snapshot imports into the federation source index (FED3).

A snapshot generation arrives as checksummed blocks. Each verified block is
COPYed into a transaction-local staging table and upserted into
``federation_catalog_items`` (the source index) under the FED0 sync fence, and
``federation_snapshot_imports`` records how far the import got so a restarted
worker resumes at ``next_block``.

The previous generation stays readable by construction: blocks only upsert,
and rows absent from the new generation are tombstoned only by
``publish_snapshot_import``, after every completeness check passed, in the same
transaction that moves the cursor and queues projection work.

Every write here calls ``fence_catalog_sync_write`` first, in its own
transaction, so a superseded sync session raises ``CatalogSyncFenced`` without
writing.

An import never runs behind the cursor: once the peer's
``last_applied_cursor`` has passed a generation's watermark (deltas, or a
newer bootstrap, already applied later changes), begin, apply and publish mark
the import ``superseded`` and raise ``SnapshotSuperseded`` before any other
write. Blocks therefore never regress or resurrect rows the cursor already
covers, and publish never moves the cursor back.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.repositories.federation_catalog import (
    tombstone_catalog_items_missing_from_session,
    upsert_cursor,
)
from crate.db.repositories.federation_catalog_fence import fence_catalog_sync_write
from crate.db.repositories.federation_manifest_import import (
    normalize_manifest_items,
)
from crate.db.repositories.tasks import create_task_dedup
from crate.db.tx import optional_scope


class SnapshotSuperseded(RuntimeError):
    """A newer generation is published, or this import is no longer importing."""


class SnapshotOutOfOrder(RuntimeError):
    """A block arrived before the blocks preceding it were applied."""


class SnapshotIncomplete(RuntimeError):
    """Publish was asked for an import whose blocks or items are missing."""


_RETURNING = """
    node_uid::text AS node_uid, generation_uid::text AS generation_uid,
    scope_digest, watermark, total_items, block_count, manifest_json,
    next_block, items_applied, sync_session_uid::text AS sync_session_uid,
    sync_generation, status, error, started_at, published_at
"""

_STAGING_COLUMNS = (
    "remote_entity_uid, entity_type, title, artist, album, year, "
    "duration_seconds, track_number, disc_number, raw_json"
)


class _Supersede:
    """Returned from a transaction that marked an import superseded.

    The caller raises ``SnapshotSuperseded`` once the transaction ends, so the
    status change is not rolled back with the exception.
    """

    def __init__(self, message: str) -> None:
        self.message = message


def _cursor_passed(locked_cursor: dict[str, Any], watermark: int) -> bool:
    """Whether the fenced cursor already applied changes beyond ``watermark``."""
    return int(locked_cursor.get("last_applied_cursor") or 0) > int(watermark)


def _cursor_passed_message(
    node_uid: str, generation_uid: str, locked_cursor: dict[str, Any], watermark: int
) -> str:
    return (
        f"peer {node_uid} cursor already applied sequence "
        f"{locked_cursor.get('last_applied_cursor')}, past watermark {watermark} "
        f"of snapshot generation {generation_uid}"
    )


def _lock_peer_imports(current: Session, node_uid: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in current.execute(
            text(
                """
                SELECT generation_uid::text AS generation_uid, status, watermark,
                       scope_digest, total_items, block_count, next_block,
                       items_applied, sync_session_uid::text AS sync_session_uid,
                       manifest_json
                FROM federation_snapshot_imports
                WHERE node_uid = CAST(:node_uid AS uuid)
                ORDER BY generation_uid
                FOR UPDATE
                """
            ),
            {"node_uid": node_uid},
        ).mappings()
    ]


def _import_row(current: Session, node_uid: str, generation_uid: str) -> dict:
    return dict(
        current.execute(
            text(
                f"""
                SELECT {_RETURNING} FROM federation_snapshot_imports
                WHERE node_uid = CAST(:node_uid AS uuid)
                  AND generation_uid = CAST(:generation_uid AS uuid)
                """
            ),
            {"node_uid": node_uid, "generation_uid": generation_uid},
        )
        .mappings()
        .one()
    )


def _mark_superseded(current: Session, node_uid: str, generation_uid: str) -> None:
    current.execute(
        text(
            """
            UPDATE federation_snapshot_imports SET status = 'superseded'
            WHERE node_uid = CAST(:node_uid AS uuid)
              AND generation_uid = CAST(:generation_uid AS uuid)
              AND status = 'importing'
            """
        ),
        {"node_uid": node_uid, "generation_uid": generation_uid},
    )


def _manifest_without_tokens(manifest: dict) -> dict:
    """The manifest as stored: block tokens are per-run and never read back."""
    blocks = manifest.get("blocks")
    if not isinstance(blocks, list):
        return dict(manifest)
    return {
        **manifest,
        "blocks": [
            {key: value for key, value in block.items() if key != "token"}
            if isinstance(block, dict)
            else block
            for block in blocks
        ],
    }


def begin_snapshot_import(
    node_uid: str,
    manifest: dict,
    *,
    sync_generation: int,
    session: Session | None = None,
) -> dict:
    """Start or resume the import of one snapshot generation and return its row.

    * A new generation gets a fresh ``sync_session_uid`` at block 0; any other
      generation still ``importing`` for the peer is marked ``superseded``.
    * The same generation while ``importing`` keeps ``next_block`` and
      ``sync_session_uid``; it stores the new ``sync_generation`` and the new
      manifest. Block tokens are never stored: each run downloads with the
      tokens of the manifest it fetched.
    * A ``failed`` or ``superseded`` import of the same generation restarts at
      block 0 under a fresh ``sync_session_uid``.
    * The already published generation is returned unchanged while the cursor
      has not passed its watermark.

    The cursor check runs first, before any other write: no import starts or
    resumes behind the cursor.

    Raises ``SnapshotSuperseded`` when the peer's cursor already passed the
    manifest's watermark (an existing import of the generation is marked
    ``superseded`` first, and committed) or the published import has a higher
    watermark, and ``CatalogSyncFenced`` when the session is stale.
    """
    generation_uid = str(manifest["generation_uid"])
    watermark = int(manifest["watermark"])
    total_items = int(manifest["total_items"])
    block_count = len(manifest["blocks"])
    scope_digest = str(manifest["scope_digest"])
    params = {
        "node_uid": node_uid,
        "generation_uid": generation_uid,
        "scope_digest": scope_digest,
        "watermark": watermark,
        "total_items": total_items,
        "block_count": block_count,
        "manifest": json.dumps(
            _manifest_without_tokens(manifest), sort_keys=True, default=str
        ),
        "sync_session_uid": str(uuid.uuid4()),
        "sync_generation": int(sync_generation),
    }

    def _impl(current: Session) -> dict | _Supersede:
        locked_cursor = fence_catalog_sync_write(current, node_uid, sync_generation)
        rows = _lock_peer_imports(current, node_uid)
        if _cursor_passed(locked_cursor, watermark):
            _mark_superseded(current, node_uid, generation_uid)
            return _Supersede(
                _cursor_passed_message(
                    node_uid, generation_uid, locked_cursor, watermark
                )
            )
        published = next((r for r in rows if r["status"] == "published"), None)
        if published is not None and published["generation_uid"] == generation_uid:
            return _import_row(current, node_uid, generation_uid)
        if published is not None and int(published["watermark"]) > watermark:
            raise SnapshotSuperseded(
                f"peer {node_uid} already published watermark "
                f"{published['watermark']}; generation {generation_uid} has {watermark}"
            )
        existing = next(
            (r for r in rows if r["generation_uid"] == generation_uid), None
        )
        if existing is not None and (
            str(existing["scope_digest"]),
            int(existing["watermark"]),
            int(existing["total_items"]),
            int(existing["block_count"]),
        ) != (scope_digest, watermark, total_items, block_count):
            raise ValueError(
                f"snapshot generation {generation_uid} changed its scope, watermark "
                "or block layout between manifests"
            )
        current.execute(
            text(
                """
                UPDATE federation_snapshot_imports SET status = 'superseded'
                WHERE node_uid = CAST(:node_uid AS uuid)
                  AND status = 'importing'
                  AND generation_uid <> CAST(:generation_uid AS uuid)
                """
            ),
            params,
        )
        if existing is not None and existing["status"] == "importing":
            sql = f"""
                UPDATE federation_snapshot_imports
                SET sync_generation = :sync_generation,
                    manifest_json = CAST(:manifest AS jsonb), error = NULL
                WHERE node_uid = CAST(:node_uid AS uuid)
                  AND generation_uid = CAST(:generation_uid AS uuid)
                RETURNING {_RETURNING}
            """
        elif existing is not None:
            sql = f"""
                UPDATE federation_snapshot_imports
                SET status = 'importing', next_block = 0, items_applied = 0,
                    sync_session_uid = CAST(:sync_session_uid AS uuid),
                    sync_generation = :sync_generation,
                    manifest_json = CAST(:manifest AS jsonb), error = NULL,
                    started_at = NOW(), published_at = NULL
                WHERE node_uid = CAST(:node_uid AS uuid)
                  AND generation_uid = CAST(:generation_uid AS uuid)
                RETURNING {_RETURNING}
            """
        else:
            sql = f"""
                INSERT INTO federation_snapshot_imports (
                    node_uid, generation_uid, scope_digest, watermark, total_items,
                    block_count, manifest_json, sync_session_uid, sync_generation,
                    status
                ) VALUES (
                    CAST(:node_uid AS uuid), CAST(:generation_uid AS uuid),
                    :scope_digest, :watermark, :total_items, :block_count,
                    CAST(:manifest AS jsonb), CAST(:sync_session_uid AS uuid),
                    :sync_generation, 'importing'
                )
                RETURNING {_RETURNING}
            """
        return dict(current.execute(text(sql), params).mappings().one())

    with optional_scope(session) as current:
        result = _impl(current)
    if isinstance(result, _Supersede):
        raise SnapshotSuperseded(result.message)
    return result


def _copy_text(value: Any) -> str | None:
    """Render a staged scalar as ``jsonb_to_recordset`` renders it to text."""
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value)


def _staging_csv(rows: list[dict]) -> io.StringIO:
    # QUOTE_NOTNULL quotes every value except None, which COPY's CSV format
    # reads back as NULL (an unquoted empty field); '' stays an empty string.
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_NOTNULL, lineterminator="\n")
    for row in rows:
        writer.writerow(
            [
                row["remote_entity_uid"],
                row["entity_type"],
                row["title"],
                _copy_text(row["artist"]),
                _copy_text(row["album"]),
                row["year"],
                _copy_text(row["duration_seconds"]),
                _copy_text(row["track_number"]),
                _copy_text(row["disc_number"]),
                json.dumps(row["raw_json"]),
            ]
        )
    buffer.seek(0)
    return buffer


def _stage_and_upsert(
    current: Session,
    rows: list[dict],
    *,
    node_uid: str,
    revision: str,
    sync_session_uid: str,
) -> None:
    # Dropped first so a second block in the same transaction gets a clean table.
    current.execute(text("DROP TABLE IF EXISTS pg_temp.federation_snapshot_staging"))
    current.execute(
        text(
            """
            CREATE TEMP TABLE federation_snapshot_staging (
                remote_entity_uid text, entity_type text, title text, artist text,
                album text, year text, duration_seconds integer,
                track_number integer, disc_number integer, raw_json jsonb
            ) ON COMMIT DROP
            """
        )
    )
    cursor = current.connection().connection.cursor()
    try:
        cursor.copy_expert(
            f"COPY federation_snapshot_staging ({_STAGING_COLUMNS}) "
            "FROM STDIN WITH (FORMAT csv)",
            _staging_csv(rows),
        )
    finally:
        cursor.close()
    # Column list, search_vector and conflict clause match
    # apply_federation_manifest_page exactly.
    current.execute(
        text(
            """
            INSERT INTO federation_catalog_items (
                node_uid, remote_entity_uid, entity_type, title, artist,
                album, year, duration_seconds, track_number, disc_number,
                remote_revision, raw_json, search_vector,
                last_seen_sync_session_uid
            )
            SELECT
                CAST(:node_uid AS uuid), item.remote_entity_uid,
                item.entity_type, item.title, item.artist, item.album,
                item.year, item.duration_seconds, item.track_number,
                item.disc_number, :revision, item.raw_json,
                to_tsvector('simple', concat_ws(' ', item.title, item.artist, item.album)),
                CAST(:sync_uid AS uuid)
            FROM federation_snapshot_staging AS item
            ON CONFLICT (node_uid, entity_type, remote_entity_uid) DO UPDATE SET
                title = EXCLUDED.title, artist = EXCLUDED.artist,
                album = EXCLUDED.album, year = EXCLUDED.year,
                duration_seconds = EXCLUDED.duration_seconds,
                track_number = EXCLUDED.track_number, disc_number = EXCLUDED.disc_number,
                remote_revision = EXCLUDED.remote_revision, raw_json = EXCLUDED.raw_json,
                search_vector = EXCLUDED.search_vector,
                deleted_at = NULL, tombstone_json = '{}'::jsonb,
                indexed_at = NOW(),
                last_seen_sync_session_uid = EXCLUDED.last_seen_sync_session_uid
            """
        ),
        {"node_uid": node_uid, "revision": revision, "sync_uid": sync_session_uid},
    )


def apply_snapshot_block(
    *,
    node_uid: str,
    generation_uid: str,
    block_index: int,
    items: list[dict],
    sync_generation: int,
    session: Session | None = None,
) -> int:
    """Upsert one verified, decoded block and advance ``next_block``; return n.

    Callers verify the block's size and digest and decode it before calling.
    A block below ``next_block`` was already applied and returns 0 without
    writing; one above it raises ``SnapshotOutOfOrder``. A block whose item
    count differs from the manifest raises ``SnapshotBlockRejected``. When the
    peer's cursor already passed the import's watermark, or a higher watermark
    is published, the import is marked ``superseded`` (committed) and
    ``SnapshotSuperseded`` is raised. All of these checks run before any item
    write. No dirty source is written here: projection work is queued once,
    at publish.
    """
    rows, applied = normalize_manifest_items(items)

    def _impl(current: Session) -> int | _Supersede:
        locked_cursor = fence_catalog_sync_write(current, node_uid, sync_generation)
        row = (
            current.execute(
                text(
                    """
                    SELECT status, next_block, block_count, watermark,
                           sync_session_uid::text AS sync_session_uid,
                           manifest_json -> 'blocks' AS blocks
                    FROM federation_snapshot_imports
                    WHERE node_uid = CAST(:node_uid AS uuid)
                      AND generation_uid = CAST(:generation_uid AS uuid)
                    FOR UPDATE
                    """
                ),
                {"node_uid": node_uid, "generation_uid": generation_uid},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise LookupError(
                f"no snapshot import of generation {generation_uid} for peer {node_uid}"
            )
        if _cursor_passed(locked_cursor, int(row["watermark"])):
            _mark_superseded(current, node_uid, generation_uid)
            return _Supersede(
                _cursor_passed_message(
                    node_uid, generation_uid, locked_cursor, int(row["watermark"])
                )
            )
        if int(row["next_block"]) > block_index:
            return 0
        if row["status"] != "importing":
            raise SnapshotSuperseded(
                f"snapshot import {generation_uid} for peer {node_uid} is {row['status']}"
            )
        if int(row["next_block"]) < block_index or block_index >= int(
            row["block_count"]
        ):
            raise SnapshotOutOfOrder(
                f"block {block_index} of generation {generation_uid} arrived while "
                f"next_block is {row['next_block']} of {row['block_count']}"
            )
        newer = current.execute(
            text(
                """
                SELECT 1 FROM federation_snapshot_imports
                WHERE node_uid = CAST(:node_uid AS uuid) AND status = 'published'
                  AND watermark > :watermark
                """
            ),
            {"node_uid": node_uid, "watermark": int(row["watermark"])},
        ).first()
        if newer is not None:
            _mark_superseded(current, node_uid, generation_uid)
            return _Supersede(
                f"peer {node_uid} published a newer generation than {generation_uid}"
            )
        declared = next(
            (
                int(block["items"])
                for block in row["blocks"] or []
                if int(block["index"]) == block_index
            ),
            None,
        )
        if declared != applied:
            from crate.federation.snapshot_format import SnapshotBlockRejected

            raise SnapshotBlockRejected(
                f"block {block_index} of generation {generation_uid} holds "
                f"{applied} items; the manifest declares {declared}"
            )
        if rows:
            _stage_and_upsert(
                current,
                rows,
                node_uid=node_uid,
                revision=generation_uid,
                sync_session_uid=str(row["sync_session_uid"]),
            )
        current.execute(
            text(
                """
                UPDATE federation_snapshot_imports
                SET next_block = :next_block, items_applied = items_applied + :applied
                WHERE node_uid = CAST(:node_uid AS uuid)
                  AND generation_uid = CAST(:generation_uid AS uuid)
                """
            ),
            {
                "node_uid": node_uid,
                "generation_uid": generation_uid,
                "next_block": block_index + 1,
                "applied": applied,
            },
        )
        return applied

    with optional_scope(session) as current:
        result = _impl(current)
    if isinstance(result, _Supersede):
        raise SnapshotSuperseded(result.message)
    return int(result)


def publish_snapshot_import(
    *,
    node_uid: str,
    generation_uid: str,
    sync_generation: int,
    session: Session | None = None,
) -> dict:
    """Atomically make a complete import the peer's published replica.

    In one transaction it tombstones rows the generation lacks, swaps the
    published import, moves the cursor to the snapshot watermark and queues
    one projection pass. The peer's cursor and import rows are locked, so two
    publishes for a peer serialise. Publishing the already published
    generation again is a no-op. The cursor only moves forward: an import
    whose watermark the cursor already passed is refused.

    Raises ``SnapshotIncomplete`` when blocks or items are missing, and
    ``SnapshotSuperseded`` when the cursor already passed the watermark or a
    higher watermark is published (the import is marked ``superseded``, and
    that is committed) or the import is no longer ``importing``.
    """

    def _impl(current: Session) -> dict | _Supersede:
        locked_cursor = fence_catalog_sync_write(current, node_uid, sync_generation)
        rows = _lock_peer_imports(current, node_uid)
        row = next((r for r in rows if r["generation_uid"] == generation_uid), None)
        if row is None:
            raise LookupError(
                f"no snapshot import of generation {generation_uid} for peer {node_uid}"
            )
        watermark = int(row["watermark"])
        if row["status"] == "published":
            return {
                "items": int(row["items_applied"]),
                "tombstoned": 0,
                "watermark": watermark,
            }
        if _cursor_passed(locked_cursor, watermark):
            _mark_superseded(current, node_uid, generation_uid)
            return _Supersede(
                _cursor_passed_message(
                    node_uid, generation_uid, locked_cursor, watermark
                )
            )
        if row["status"] != "importing":
            raise SnapshotSuperseded(
                f"snapshot import {generation_uid} for peer {node_uid} is {row['status']}"
            )
        if int(row["next_block"]) != int(row["block_count"]) or int(
            row["items_applied"]
        ) != int(row["total_items"]):
            raise SnapshotIncomplete(
                f"snapshot import {generation_uid} applied block {row['next_block']} "
                f"of {row['block_count']} and {row['items_applied']} of "
                f"{row['total_items']} items"
            )
        if any(
            r["status"] == "published" and int(r["watermark"]) > watermark for r in rows
        ):
            _mark_superseded(current, node_uid, generation_uid)
            return _Supersede(
                f"peer {node_uid} published a newer generation than {generation_uid}"
            )

        sync_session_uid = str(row["sync_session_uid"])
        tombstoned = tombstone_catalog_items_missing_from_session(
            node_uid, sync_session_uid, sync_generation=sync_generation, session=current
        )
        current.execute(
            text(
                """
                UPDATE federation_snapshot_imports SET status = 'superseded'
                WHERE node_uid = CAST(:node_uid AS uuid) AND status = 'published'
                """
            ),
            {"node_uid": node_uid},
        )
        current.execute(
            text(
                """
                UPDATE federation_snapshot_imports
                SET status = 'published', published_at = NOW(), error = NULL
                WHERE node_uid = CAST(:node_uid AS uuid)
                  AND generation_uid = CAST(:generation_uid AS uuid)
                """
            ),
            {"node_uid": node_uid, "generation_uid": generation_uid},
        )
        upsert_cursor(
            node_uid,
            cursor=row["manifest_json"]["delta_cursor"],
            last_applied_cursor=watermark,
            snapshot_cursor=watermark,
            sync_session_uid=sync_session_uid,
            full_verified=True,
            sync_generation=sync_generation,
            session=current,
        )
        # Same dedupe_key and conflict clause as apply_federation_manifest_page;
        # a session row tombstoned since it was applied is queued as a delete.
        current.execute(
            text(
                """
                INSERT INTO global_catalog_dirty_sources (
                    dedupe_key, entity_type, source_kind, node_uid,
                    remote_entity_uid, operation, source_revision
                )
                SELECT
                    'federated:' || :node_uid || ':' || item.entity_type || ':' || item.remote_entity_uid,
                    item.entity_type, 'federated', CAST(:node_uid AS uuid),
                    item.remote_entity_uid,
                    CASE WHEN item.deleted_at IS NULL THEN 'upsert' ELSE 'delete' END,
                    :revision
                FROM federation_catalog_items AS item
                WHERE item.node_uid = CAST(:node_uid AS uuid)
                  AND item.last_seen_sync_session_uid = CAST(:sync_uid AS uuid)
                ON CONFLICT (dedupe_key) DO UPDATE SET
                    operation = EXCLUDED.operation,
                    source_revision = EXCLUDED.source_revision,
                    requested_at = NOW(),
                    claimed_at = CASE
                        WHEN global_catalog_dirty_sources.completed_at IS NOT NULL THEN NULL
                        ELSE global_catalog_dirty_sources.claimed_at
                    END,
                    completed_at = CASE
                        WHEN global_catalog_dirty_sources.completed_at IS NOT NULL THEN NULL
                        ELSE global_catalog_dirty_sources.completed_at
                    END,
                    last_error = NULL, next_attempt_at = NULL
                """
            ),
            {
                "node_uid": node_uid,
                "revision": generation_uid,
                "sync_uid": sync_session_uid,
            },
        )
        # Inserted in this transaction; dispatched only after it commits.
        create_task_dedup(
            "global_catalog_reconcile_incremental",
            {"triggered_by": "dirty_source"},
            dedup_key="dirty:global-catalog",
            session=current,
        )
        return {
            "items": int(row["items_applied"]),
            "tombstoned": int(tombstoned),
            "watermark": watermark,
        }

    with optional_scope(session) as current:
        result = _impl(current)
    if isinstance(result, _Supersede):
        raise SnapshotSuperseded(result.message)
    return dict(result)


def fail_snapshot_import(
    node_uid: str,
    generation_uid: str,
    error: str,
    *,
    sync_generation: int,
    session: Session | None = None,
) -> None:
    """Mark an importing generation failed. Fenced; never demotes a publish."""
    with optional_scope(session) as current:
        fence_catalog_sync_write(current, node_uid, sync_generation)
        current.execute(
            text(
                """
                UPDATE federation_snapshot_imports
                SET status = 'failed', error = :error
                WHERE node_uid = CAST(:node_uid AS uuid)
                  AND generation_uid = CAST(:generation_uid AS uuid)
                  AND status = 'importing'
                """
            ),
            {
                "node_uid": node_uid,
                "generation_uid": generation_uid,
                "error": str(error)[:2000],
            },
        )


__all__ = [
    "SnapshotIncomplete",
    "SnapshotOutOfOrder",
    "SnapshotSuperseded",
    "apply_snapshot_block",
    "begin_snapshot_import",
    "fail_snapshot_import",
    "publish_snapshot_import",
]
