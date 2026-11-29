"""Owner-side writer of checksummed catalog snapshot blocks (maintenance worker)."""

from __future__ import annotations

import logging
import shutil
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from crate.db.jobs.federation_catalog_changes import (
    catalog_high_water_mark,
    catalog_retention_floor,
)
from crate.db.jobs.federation_catalog_snapshots import (
    catalog_snapshot_refresh_lock,
    delete_catalog_snapshots_except,
    record_catalog_snapshot,
    retire_catalog_snapshots,
    snapshot_read_session,
)
from crate.db.queries.federation_catalog_snapshots import (
    get_ready_catalog_snapshot,
    list_ready_catalog_snapshots,
)
from crate.db.repositories import federation as repo
from crate.db.queries.federation_manifest import list_federation_manifest_rows
from crate.federation.catalog_items import shape_manifest_item
from crate.federation.catalog_scope import (
    catalog_policy_params,
    catalog_scope_digest,
    peer_sync_policy,
)
from crate.federation.snapshot_format import (
    SNAPSHOT_BLOCK_ITEMS,
    SNAPSHOT_CONTRACT,
    SNAPSHOT_MAX_BLOCK_BYTES,
    SNAPSHOT_SCHEMA_VERSION,
    block_digest,
    encode_block,
)
from crate.streaming.paths import cache_root

log = logging.getLogger(__name__)

_PAGE_SIZE = 1000
SNAPSHOT_KEEP_GENERATIONS = 2
SNAPSHOT_REBUILD_AGE = timedelta(hours=24)
SNAPSHOT_TMP_MAX_AGE_SECONDS = 2 * 3600


def snapshot_root() -> Path:
    return cache_root() / "federation-snapshots"


def iter_scope_manifest_items(
    policy: dict,
    include_genres: bool,
    *,
    session: Session,
    page_size: int | None = None,
    on_page: Callable[[], None] | None = None,
) -> Iterator[dict]:
    """Yield the scope's shaped manifest items in keyset order.

    Pages through ``list_federation_manifest_rows`` on ``session`` (callers pass
    a repeatable-read session so every page sees one catalogue state) and skips
    rows the policy shapes to ``None``. ``on_page`` is a test hook called after
    each page has been yielded.
    """
    params = catalog_policy_params(policy)
    size = page_size or _PAGE_SIZE
    after_type, after_uid = "", ""
    while True:
        rows = list_federation_manifest_rows(
            after_entity_type=after_type,
            after_entity_uid=after_uid,
            limit=size,
            policy_params=params,
            session=session,
        )
        for row in rows:
            item = shape_manifest_item(
                row, policy=policy, include_genres=include_genres
            )
            if item is not None:
                yield item
        if on_page is not None:
            on_page()
        if len(rows) < size:
            return
        after_type = str(rows[-1]["entity_type"])
        after_uid = str(rows[-1]["remote_entity_uid"])


def build_catalog_snapshot(
    policy: dict,
    include_genres: bool,
    *,
    root: Path | None = None,
    block_items: int = SNAPSHOT_BLOCK_ITEMS,
    on_block: Callable[[int], None] | None = None,
) -> dict:
    """Write one generation of the scope's catalogue and record it `ready`.

    Every read goes through one repeatable-read session, so the blocks equal
    the catalogue at `watermark`; later changes carry a higher feed sequence.
    """
    root = root if root is not None else snapshot_root()
    block_items = max(1, int(block_items))
    generation_uid = str(uuid.uuid4())
    tmp_dir = root / f".tmp-{generation_uid}"
    final_dir = root / generation_uid
    blocks: list[dict] = []
    total = 0
    try:
        tmp_dir.mkdir(parents=True, exist_ok=False)

        def flush(items: list[dict]) -> None:
            index = len(blocks)
            data = encode_block(items)
            if len(data) > SNAPSHOT_MAX_BLOCK_BYTES:
                raise ValueError(
                    f"Snapshot block {len(blocks)} is {len(data)} bytes, over the limit"
                )
            name = f"block-{index:05d}.ndjson.gz"
            (tmp_dir / name).write_bytes(data)
            blocks.append(
                {
                    "index": index,
                    "file": name,
                    "sha256": block_digest(data),
                    "items": len(items),
                    "bytes": len(data),
                }
            )
            if on_block is not None:
                on_block(index)

        with snapshot_read_session() as session:
            watermark = catalog_high_water_mark(session=session)
            pending: list[dict] = []
            for item in iter_scope_manifest_items(
                policy, include_genres, session=session, page_size=_PAGE_SIZE
            ):
                pending.append(item)
                total += 1
                if len(pending) >= block_items:
                    flush(pending)
                    pending = []
            if pending or not blocks:
                flush(pending)

        tmp_dir.rename(final_dir)
        row = {
            "generation_uid": generation_uid,
            "scope_digest": catalog_scope_digest(policy),
            "contract": SNAPSHOT_CONTRACT,
            "schema_version": SNAPSHOT_SCHEMA_VERSION,
            "watermark": watermark,
            "total_items": total,
            "block_items": block_items,
            "blocks": blocks,
            "storage_dir": generation_uid,
            "status": "ready",
        }
        record_catalog_snapshot(row)
        return row
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        shutil.rmtree(final_dir, ignore_errors=True)
        raise


def _live_scopes() -> dict[str, tuple[dict, bool]]:
    """Scopes of every approved, enabled peer that holds a sync grant.

    A peer's ``policy_json.replication`` says how THIS node replicates THAT
    peer (receiver side), not what the owner serves, so it plays no part here.
    """
    scopes: dict[str, tuple[dict, bool]] = {}
    for peer in repo.list_peers(trust_state="approved"):
        if peer.get("disabled_at") or not peer.get("node_uid"):
            continue
        # A background check: denials record no auth_denial risk signal.
        resolved = peer_sync_policy(peer, observe=False)
        if resolved is None:
            continue
        policy, include_genres = resolved
        scopes.setdefault(catalog_scope_digest(policy), (policy, include_genres))
    return scopes


def _files_missing(root: Path, head: dict) -> bool:
    """True when the generation's directory or any of its block files is gone."""
    generation_dir = root / str(head.get("storage_dir") or "")
    if not head.get("storage_dir") or not generation_dir.is_dir():
        return True
    return any(
        not (generation_dir / str(block.get("file") or "")).is_file()
        for block in head.get("blocks") or []
    )


def _needs_build(head: dict | None, now: datetime, root: Path) -> bool:
    if head is None or _files_missing(root, head):
        return True
    watermark = int(head["watermark"])
    if watermark < catalog_retention_floor():
        return True
    created = head["created_at"]
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (
        now - created > SNAPSHOT_REBUILD_AGE and catalog_high_water_mark() > watermark
    )


def _remove_dirs(root: Path, rows: list[dict]) -> None:
    for row in rows:
        name = str(row.get("storage_dir") or "")
        if name and "/" not in name and name not in {".", ".."}:
            shutil.rmtree(root / name, ignore_errors=True)


def _sweep_orphans(root: Path, now: datetime) -> int:
    """Remove entries no snapshot row names, except fresh in-progress builds."""
    if not root.is_dir():
        return 0
    referenced = {str(r["storage_dir"]) for r in list_ready_catalog_snapshots()}
    cutoff = now.timestamp() - SNAPSHOT_TMP_MAX_AGE_SECONDS
    swept = 0
    for entry in root.iterdir():
        if entry.name in referenced:
            continue
        if entry.name.startswith(".tmp-"):
            try:
                if entry.stat().st_mtime >= cutoff:
                    continue
            except OSError:
                continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)
        swept += 1
    return swept


def refresh_catalog_snapshots(
    *,
    should_stop: Callable[[], bool] = lambda: False,
    now: datetime | None = None,
) -> dict:
    """Keep one fresh ready generation per live scope; retire and clean the rest.

    Only one refresh runs at a time: while another holds the refresh lock this
    returns ``{"skipped": "locked"}`` without building, retiring or sweeping.
    A ready generation whose files are missing is rebuilt. A scope whose build fails is listed under ``failed`` and skipped: the
    other scopes still build, and retirement, removal of unused scopes and the
    orphan sweep still run. A failed scope stays live, so its last ready
    generation (if any) keeps being served.
    """
    with catalog_snapshot_refresh_lock() as acquired:
        if not acquired:
            return {"skipped": "locked"}
        return _refresh_locked(should_stop=should_stop, now=now)


def _refresh_locked(*, should_stop: Callable[[], bool], now: datetime | None) -> dict:
    now = now or datetime.now(timezone.utc)
    root = snapshot_root()
    scopes = _live_scopes()
    built: list[str] = []
    kept: list[str] = []
    failed: list[str] = []
    retired = 0
    stopped = False
    for digest, (policy, include_genres) in scopes.items():
        if should_stop():
            stopped = True
            break
        try:
            if _needs_build(get_ready_catalog_snapshot(digest), now, root):
                build_catalog_snapshot(policy, include_genres, root=root)
                built.append(digest)
            else:
                kept.append(digest)
            old = retire_catalog_snapshots(digest, keep=SNAPSHOT_KEEP_GENERATIONS)
        except Exception as exc:
            log.warning(
                "Catalog snapshot build for scope %s failed (%s)",
                digest,
                type(exc).__name__,
            )
            failed.append(digest)
            continue
        _remove_dirs(root, old)
        retired += len(old)
    removed_scopes = swept = 0
    if not stopped:
        gone = delete_catalog_snapshots_except(list(scopes))
        _remove_dirs(root, gone)
        removed_scopes = len({r["scope_digest"] for r in gone})
        swept = _sweep_orphans(root, now)
    result = {
        "built": built,
        "kept": kept,
        "failed": failed,
        "retired": retired,
        "removed_scopes": removed_scopes,
        "swept": swept,
    }
    if stopped:
        result["stopped"] = True
    return result


__all__ = [
    "build_catalog_snapshot",
    "iter_scope_manifest_items",
    "refresh_catalog_snapshots",
    "snapshot_root",
]
