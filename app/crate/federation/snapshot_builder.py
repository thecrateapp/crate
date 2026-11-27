"""Owner-side writer of checksummed catalog snapshot blocks (maintenance worker)."""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Callable
from pathlib import Path

from crate.db.jobs.federation_catalog_changes import catalog_high_water_mark
from crate.db.jobs.federation_catalog_snapshots import (
    record_catalog_snapshot,
    snapshot_read_session,
)
from crate.db.queries.federation_manifest import list_federation_manifest_rows
from crate.federation.catalog_items import shape_manifest_item
from crate.federation.catalog_scope import catalog_policy_params, catalog_scope_digest
from crate.federation.snapshot_format import (
    SNAPSHOT_BLOCK_ITEMS,
    SNAPSHOT_CONTRACT,
    SNAPSHOT_MAX_BLOCK_BYTES,
    SNAPSHOT_SCHEMA_VERSION,
    block_digest,
    encode_block,
)
from crate.streaming.paths import cache_root

_PAGE_SIZE = 1000


def snapshot_root() -> Path:
    return cache_root() / "federation-snapshots"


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
    params = catalog_policy_params(policy)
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
            after_type, after_uid = "", ""
            while True:
                rows = list_federation_manifest_rows(
                    after_entity_type=after_type,
                    after_entity_uid=after_uid,
                    limit=_PAGE_SIZE,
                    policy_params=params,
                    session=session,
                )
                for row in rows:
                    item = shape_manifest_item(
                        row, policy=policy, include_genres=include_genres
                    )
                    if item is None:
                        continue
                    pending.append(item)
                    total += 1
                    if len(pending) >= block_items:
                        flush(pending)
                        pending = []
                if len(rows) < _PAGE_SIZE:
                    break
                after_type = str(rows[-1]["entity_type"])
                after_uid = str(rows[-1]["remote_entity_uid"])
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


__all__ = ["build_catalog_snapshot", "snapshot_root"]
