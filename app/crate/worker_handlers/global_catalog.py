"""Worker handlers for global catalog reconciliation."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from crate.db.global_catalog_search_projection import (
    begin_global_catalog_search_rebuild,
    fail_global_catalog_search_rebuild,
    rebuild_global_catalog_search_documents_batch,
)
from crate.db.queries.federation_visibility import (
    clear_hidden_peer_cache,
    load_hidden_peer_uids,
)
from crate.db.queries.tasks import get_task
from crate.db.repositories.global_catalog_state import (
    get_catalog_state,
    transition_catalog_state,
)
from crate.db.repositories.global_user_library import (
    USER_LIBRARY_REFS_BACKFILL_VERSION,
    backfill_legacy_user_library_refs_batch,
    finalize_user_library_refs_backfill,
)
from crate.db.repositories.tasks import create_task
from crate.federation.global_genres import refresh_global_catalog_genre_snapshots
from crate.federation.global_reconciliation import (
    begin_global_catalog_reconciliation_run,
    complete_global_catalog_reconciliation_run,
    fail_global_catalog_reconciliation_run,
    prune_local_catalog_sources_batch,
    prune_remote_catalog_sources_batch,
    reconcile_dirty_catalog_sources,
    reconcile_local_catalog_batch,
    reconcile_remote_catalog_batch,
    record_global_catalog_reconciliation_batch,
)
from crate.task_dedup_keys import GLOBAL_CATALOG_FULL_DEDUP_KEY
from crate.task_progress import TaskProgress, emit_progress
from crate.worker_handlers import TaskHandler, is_cancelled, run_again_later

log = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 500
MAX_BATCH_SIZE = 5000
_FULL_PHASES = (
    "local",
    "local_prune",
    "remote",
    "remote_prune",
    "local_refresh",
    "remote_refresh",
    "user_refs",
    "search_documents",
    "snapshots",
)
_USER_REF_COUNTERS = (
    "artist_follows",
    "album_saves",
    "track_likes",
    "playlist_tracks",
    "playlist_track_exclusions",
    "play_events",
    "listening_stats_users",
)


def _hidden_peers_now() -> frozenset[str] | None:
    try:
        return load_hidden_peer_uids()
    except Exception as exc:
        log.warning("Unable to read the hidden peers (%s)", type(exc).__name__)
        return None


def _announce_hidden_peer_changes(before: frozenset[str] | None) -> None:
    """Announce a batch that changed the hidden set (FED4b).

    A lease-invalid peer joins the set with its first live source and leaves
    it with its last. A join must hide its content at once. A leave that
    empties the set switches listings back to their unfiltered SQL, which
    also lists entities without any live source. Either way every process's
    memo and the cached browse responses must follow, as on a lease
    transition. Never fails the batch.
    """
    if before is None:
        return
    after = _hidden_peers_now()
    if after is None or after == before:
        return
    clear_hidden_peer_cache()
    try:
        from crate.api.cache_events import broadcast_invalidation

        broadcast_invalidation("global_catalog")
    except Exception as exc:
        log.warning("Unable to broadcast a hidden-peer change (%s)", type(exc).__name__)


def _handle_reconcile_incremental(task_id: str, params: dict, config: dict) -> dict:
    if is_cancelled(task_id):
        return {"status": "cancelled", "mode": "incremental"}
    batch_size = _batch_size(params)
    saved = TaskProgress.from_json((get_task(task_id) or {}).get("progress"))
    progress = TaskProgress(phase="reconcile_dirty_sources", phase_count=2)
    if saved.phase in {"reconcile_dirty_sources", "refresh_genre_snapshots"}:
        progress.done = saved.done
        progress.errors = saved.errors
        progress.total = saved.total
    emit_progress(task_id, progress, force=True)
    hidden_before = _hidden_peers_now()
    result = reconcile_dirty_catalog_sources(limit=batch_size)
    _announce_hidden_peer_changes(hidden_before)
    progress.done += result["completed"]
    progress.errors += result["failed"]
    progress.total = progress.done + result["remaining"]
    if is_cancelled(task_id):
        return {"status": "cancelled", "mode": "incremental", **result}
    if result.get("ready_remaining", result["remaining"]) > 0:
        # Keep this deduplicated task alive while releasing the worker between
        # bounded batches. Waiting for the five-minute scheduler per batch makes
        # an initial peer catalog take hours to become visible.
        emit_progress(task_id, progress, force=True)
        return run_again_later(0.001, progress=progress.to_json())
    if progress.done:
        progress.phase = "refresh_genre_snapshots"
        progress.phase_index = 1
        emit_progress(task_id, progress, force=True)
        refresh_global_catalog_genre_snapshots()
        from crate.api.cache_events import broadcast_invalidation

        broadcast_invalidation("global_catalog")
    return {
        "status": "completed",
        "mode": "incremental",
        **result,
    }


def _handle_reconcile_full(task_id: str, params: dict, config: dict) -> dict:
    batch_size = _batch_size(params)
    state = get_catalog_state()
    bootstrap = state.get("bootstrap_cursor_json")
    bootstrap = bootstrap if isinstance(bootstrap, dict) else {}
    run_id = str(bootstrap.get("run_id") or "")
    phase = str(bootstrap.get("phase") or "local")
    cursor = bootstrap.get("cursor")
    emit_progress(
        task_id,
        TaskProgress(
            phase=phase,
            phase_index=_FULL_PHASES.index(phase) if phase in _FULL_PHASES else 0,
            phase_count=len(_FULL_PHASES),
            done=_FULL_PHASES.index(phase) if phase in _FULL_PHASES else 0,
            total=len(_FULL_PHASES),
        ),
        force=True,
    )
    try:
        if state["status"] == "failed":
            run_id = begin_global_catalog_reconciliation_run(mode="full")
            bootstrap = {**bootstrap, "run_id": run_id}
            transition_catalog_state(
                "backfilling",
                bootstrap_cursor_json=bootstrap,
            )
        elif state["status"] != "backfilling":
            transition_catalog_state("backfilling")
        if not run_id:
            run_id = begin_global_catalog_reconciliation_run(mode="full")
        if phase == "local":
            batch = reconcile_local_catalog_batch(
                batch_size=batch_size,
                cursor=cursor if isinstance(cursor, dict) else None,
                recompute_matches=True,
            )
            record_global_catalog_reconciliation_batch(run_id, batch)
            return _continue_full_reconciliation(
                task_id,
                params,
                current_phase="local",
                next_phase="local_prune" if batch["completed"] else "local",
                result=batch,
                batch_size=batch_size,
                run_id=run_id,
            )
        if phase == "local_prune":
            batch = prune_local_catalog_sources_batch(
                batch_size=batch_size,
                cursor=int(cursor) if cursor is not None else None,
            )
            return _continue_full_reconciliation(
                task_id,
                params,
                current_phase="local_prune",
                next_phase="remote" if batch["completed"] else "local_prune",
                result=batch,
                batch_size=batch_size,
                run_id=run_id,
            )
        if phase == "remote":
            hidden_before = _hidden_peers_now()
            batch = reconcile_remote_catalog_batch(
                batch_size=batch_size,
                cursor=cursor if isinstance(cursor, dict) else None,
                recompute_matches=True,
            )
            _announce_hidden_peer_changes(hidden_before)
            record_global_catalog_reconciliation_batch(run_id, batch)
            return _continue_full_reconciliation(
                task_id,
                params,
                current_phase="remote",
                next_phase="remote_prune" if batch["completed"] else "remote",
                result=batch,
                batch_size=batch_size,
                run_id=run_id,
            )
        if phase == "remote_prune":
            hidden_before = _hidden_peers_now()
            batch = prune_remote_catalog_sources_batch(
                batch_size=batch_size,
                cursor=int(cursor) if cursor is not None else None,
            )
            _announce_hidden_peer_changes(hidden_before)
            return _continue_full_reconciliation(
                task_id,
                params,
                current_phase="remote_prune",
                next_phase="local_refresh" if batch["completed"] else "remote_prune",
                result=batch,
                batch_size=batch_size,
                run_id=run_id,
            )
        if phase == "local_refresh":
            batch = reconcile_local_catalog_batch(
                batch_size=batch_size,
                cursor=cursor if isinstance(cursor, dict) else None,
            )
            return _continue_full_reconciliation(
                task_id,
                params,
                current_phase="local_refresh",
                next_phase="remote_refresh" if batch["completed"] else "local_refresh",
                result=batch,
                batch_size=batch_size,
                run_id=run_id,
            )
        if phase == "remote_refresh":
            hidden_before = _hidden_peers_now()
            batch = reconcile_remote_catalog_batch(
                batch_size=batch_size,
                cursor=cursor if isinstance(cursor, dict) else None,
            )
            _announce_hidden_peer_changes(hidden_before)
            return _continue_full_reconciliation(
                task_id,
                params,
                current_phase="remote_refresh",
                next_phase="user_refs" if batch["completed"] else "remote_refresh",
                result=batch,
                batch_size=batch_size,
                run_id=run_id,
            )
        if phase == "user_refs":
            report = bootstrap.get("user_refs_report")
            report = dict(report) if isinstance(report, dict) else {}
            user_refs = backfill_legacy_user_library_refs_batch(
                batch_size=batch_size,
                cursor=int(cursor) if cursor is not None else None,
                rebuild_listening_stats=(
                    int(state.get("user_refs_backfill_version") or 0)
                    < USER_LIBRARY_REFS_BACKFILL_VERSION
                ),
            )
            for name in _USER_REF_COUNTERS:
                report[name] = int(report.get(name) or 0) + int(
                    user_refs.get(name) or 0
                )
            if user_refs["completed"]:
                finalized_report = finalize_user_library_refs_backfill(report)
                next_cursor_json = {
                    "phase": "search_documents",
                    "cursor": None,
                    "user_refs_report": finalized_report,
                    "run_id": run_id,
                }
            else:
                next_cursor_json = {
                    "phase": "user_refs",
                    "cursor": user_refs["next_cursor"],
                    "user_refs_report": report,
                    "run_id": run_id,
                }
            transition_catalog_state(
                "backfilling",
                bootstrap_cursor_json=next_cursor_json,
            )
            continuation_task_id = _queue_full_reconciliation_continuation(
                task_id, params, batch_size
            )
            return {
                "status": "continued",
                "mode": "full",
                "phase": "user_refs",
                "completed": False,
                "batch": user_refs,
                "continuation_task_id": continuation_task_id,
            }
        if phase == "search_documents":
            try:
                begin_global_catalog_search_rebuild()
                search_documents = rebuild_global_catalog_search_documents_batch(
                    batch_size=batch_size,
                    cursor=cursor if isinstance(cursor, dict) else None,
                )
            except Exception as exc:
                fail_global_catalog_search_rebuild(str(exc))
                raise
            next_phase = (
                "snapshots" if search_documents["completed"] else "search_documents"
            )
            transition_catalog_state(
                "backfilling",
                bootstrap_cursor_json={
                    "phase": next_phase,
                    "cursor": search_documents.get("next_cursor"),
                    "run_id": run_id,
                },
            )
            continuation_task_id = _queue_full_reconciliation_continuation(
                task_id, params, batch_size
            )
            return {
                "status": "continued",
                "mode": "full",
                "phase": "search_documents",
                "completed": False,
                "batch": search_documents,
                "continuation_task_id": continuation_task_id,
            }
        if phase != "snapshots":
            raise ValueError(f"Unsupported catalog reconciliation phase: {phase}")
        refresh_global_catalog_genre_snapshots()
    except Exception as exc:
        if run_id:
            try:
                fail_global_catalog_reconciliation_run(run_id, str(exc))
            except Exception:
                log.exception(
                    "Failed to persist full catalog reconciliation failure",
                    extra={"run_id": run_id},
                )
        transition_catalog_state("failed", last_error=str(exc)[:4000])
        raise

    complete_global_catalog_reconciliation_run(run_id)
    completed_at = datetime.now(UTC).isoformat()
    transition_catalog_state(
        "ready",
        last_full_reconcile_at=completed_at,
        bootstrap_cursor_json={},
    )
    return {
        "status": "completed",
        "mode": "full",
        "phase": "snapshots",
        "completed": True,
    }


def _persist_partial_reconciliation(phase: str, result: dict) -> None:
    transition_catalog_state(
        "backfilling",
        bootstrap_cursor_json={"phase": phase, "cursor": result["next_cursor"]},
    )


def _continue_full_reconciliation(
    task_id: str,
    params: dict,
    *,
    current_phase: str,
    next_phase: str,
    result: dict,
    batch_size: int,
    run_id: str,
) -> dict:
    next_cursor = result.get("next_cursor") if next_phase == current_phase else None
    transition_catalog_state(
        "backfilling",
        bootstrap_cursor_json={
            "phase": next_phase,
            "cursor": next_cursor,
            "run_id": run_id,
        },
    )
    continuation_task_id = _queue_full_reconciliation_continuation(
        task_id, params, batch_size
    )
    return {
        "status": "continued",
        "mode": "full",
        "phase": current_phase,
        "completed": False,
        "batch": result,
        "continuation_task_id": continuation_task_id,
    }


def _queue_full_reconciliation_continuation(
    task_id: str, params: dict, batch_size: int
) -> str:
    continuation_params = {
        "batch_size": batch_size,
        "triggered_by": "continuation",
    }
    return create_task(
        "global_catalog_reconcile_full",
        continuation_params,
        parent_task_id=task_id,
        dedup_key=GLOBAL_CATALOG_FULL_DEDUP_KEY,
    )


def _batch_size(params: dict) -> int:
    try:
        return max(
            1, min(int(params.get("batch_size", DEFAULT_BATCH_SIZE)), MAX_BATCH_SIZE)
        )
    except (TypeError, ValueError):
        return DEFAULT_BATCH_SIZE


GLOBAL_CATALOG_TASK_HANDLERS: dict[str, TaskHandler] = {
    "global_catalog_reconcile_incremental": _handle_reconcile_incremental,
    "global_catalog_reconcile_full": _handle_reconcile_full,
}
