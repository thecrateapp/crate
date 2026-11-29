"""Owner-side builder of per-scope catalogue digest sets (maintenance worker)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone

from crate.db.jobs.federation_catalog_changes import catalog_high_water_mark
from crate.db.jobs.federation_catalog_digests import (
    delete_digest_sets_except,
    digest_refresh_lock,
    record_digest_set,
    scopes_needing_digest_build,
)
from crate.db.jobs.federation_catalog_snapshots import snapshot_read_session
from crate.federation.catalog_scope import catalog_scope_digest
from crate.federation.integrity import DigestCollector
from crate.federation.snapshot_builder import _live_scopes, iter_scope_manifest_items

log = logging.getLogger(__name__)


def build_catalog_digest_set(
    policy: dict,
    include_genres: bool,
    *,
    on_page: Callable[[], None] | None = None,
) -> dict:
    """Digest the scope's catalogue at one repeatable-read snapshot and record it.

    The manifest keyset order (entity type, then uid) is the collector's strict
    order. ``on_page`` is a test hook called after each keyset page.
    """
    started = datetime.now(timezone.utc)
    collector = DigestCollector()
    with snapshot_read_session() as session:
        watermark = catalog_high_water_mark(session=session)
        for item in iter_scope_manifest_items(
            policy, include_genres, session=session, on_page=on_page
        ):
            collector.add(
                str(item["entity_type"]),
                str(item["remote_entity_uid"]),
                title=item.get("title"),
                artist=item.get("artist"),
                album=item.get("album"),
                year=item.get("year"),
                track_number=item.get("track_number"),
                disc_number=item.get("disc_number"),
            )
    prefix_lens, buckets = collector.finish()
    row = {
        "scope_digest": catalog_scope_digest(policy),
        "watermark": watermark,
        "built_at": started,
        "total_items": sum(collector.counts().values()),
        "prefix_json": prefix_lens,
        "buckets_json": buckets,
    }
    record_digest_set(row)
    return row


def refresh_catalog_digest_sets(
    *, should_stop: Callable[[], bool] = lambda: False
) -> dict:
    """Build the requested sets of live scopes and drop the sets of dead ones.

    Returns ``{"skipped": "locked"}`` while another refresh holds the lock.
    A scope whose build fails is listed under ``failed`` and stays requested.
    """
    with digest_refresh_lock() as acquired:
        if not acquired:
            return {"skipped": "locked"}
        scopes = _live_scopes()
        built: list[str] = []
        failed: list[str] = []
        stopped = False
        for digest in scopes_needing_digest_build():
            scope = scopes.get(digest)
            if scope is None:
                continue
            if should_stop():
                stopped = True
                break
            try:
                build_catalog_digest_set(*scope)
                built.append(digest)
            except Exception as exc:
                log.warning(
                    "Catalog digest build for scope %s failed (%s)",
                    digest,
                    type(exc).__name__,
                )
                failed.append(digest)
        removed = 0 if stopped else delete_digest_sets_except(list(scopes))
        result: dict = {"built": built, "removed": removed}
        if failed:
            result["failed"] = failed
        if stopped:
            result["stopped"] = True
        return result


__all__ = ["build_catalog_digest_set", "refresh_catalog_digest_sets"]
