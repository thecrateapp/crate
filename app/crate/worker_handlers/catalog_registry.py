"""Catalog registry task: mirror the featured labels and scenes in Postgres.

`sync_catalog_registry` reads what crate-brain publishes (never from a request:
only this background task asks the catalog) and swaps the rows of that catalog
version in one transaction. A failed or cancelled run leaves the mirror as it
was, and records why, so the Scenes and Labels tabs can say it.
"""

from __future__ import annotations

import logging

from crate.catalog_brain.client import BrainError
from crate.catalog_brain.registry_sync import build_entries
from crate.db.repositories.catalog_registry import record_sync, replace_version
from crate.task_progress import TaskProgress, emit_progress
from crate.worker_handlers import TaskHandler, is_cancelled
from crate.worker_handlers.catalog_facets import _usable_client

log = logging.getLogger(__name__)

SYNC_TASK = "sync_catalog_registry"


def _handle_sync_catalog_registry(task_id: str, params: dict, config: dict) -> dict:
    del params, config
    if is_cancelled(task_id):
        return {"status": "cancelled"}
    client = _usable_client()
    if client is None:
        record_sync("unconfigured", catalog_version=None, registry_hash=None)
        return {"status": "skipped", "reason": "not_configured"}
    progress = TaskProgress(phase="registry", item="Featured labels and scenes")
    emit_progress(task_id, progress, force=True)

    def should_stop() -> bool:
        progress.done += 1
        emit_progress(task_id, progress)
        return is_cancelled(task_id)

    with client:
        try:
            result = build_entries(client, should_stop=should_stop)
        except BrainError as error:
            log.warning("Catalog registry sync failed (%s)", error.code)
            record_sync(
                "error", catalog_version=None, registry_hash=None, error_code=error.code
            )
            return {"status": "error", "reason": error.code}

    if result.status != "ok":
        record_sync(
            result.status,
            catalog_version=result.catalog_version,
            registry_hash=result.registry_hash,
        )
        return {"status": result.status, "catalog_version": result.catalog_version}
    counts = {
        "labels": sum(1 for entry in result.entries if entry["kind"] == "label"),
        "scenes": sum(1 for entry in result.entries if entry["kind"] == "scene"),
    }
    replace_version(result.catalog_version, result.entries)
    record_sync(
        "ok",
        catalog_version=result.catalog_version,
        registry_hash=result.registry_hash,
        counts=counts,
    )
    progress.done = progress.total = counts["labels"] + counts["scenes"]
    emit_progress(task_id, progress, force=True)
    return {
        "status": "completed",
        "catalog_version": result.catalog_version,
        "counts": counts,
    }


CATALOG_REGISTRY_TASK_HANDLERS: dict[str, TaskHandler] = {
    SYNC_TASK: _handle_sync_catalog_registry,
}

__all__ = ["CATALOG_REGISTRY_TASK_HANDLERS", "SYNC_TASK"]
