"""Dramatiq actors — thin wrappers around existing task handlers.

Each actor:
1. Reads the PG task row (created by dispatch_task)
2. Updates status to 'running' + starts heartbeat thread
3. Calls the existing handler function
4. Updates status to 'completed' or 'failed'
5. Checks memory and retires the process if its current RSS stays over the limit
   (crate.process_recycle; crate.worker starts a new process in its place)

Actors are registered dynamically from TASK_POOL_CONFIG to avoid 44 copy-paste blocks.
"""

import json
import logging
import os
import threading
import time
from typing import Any, NamedTuple, cast

import dramatiq

# Broker must be imported before actor registration
import crate.broker  # noqa: F401
import crate.musicbrainz_client  # noqa: F401  (shared MusicBrainz limiter per process)
from crate.ai.queues import AI_QUEUES
from crate.ai.requeue import (
    AI_CALL_DEADLINE_MARGIN_SECONDS,
    AI_CONCURRENCY_REQUEUE_LIMIT,
    AIConcurrencyDeferred,
    concurrency_window,
    requeue_delay_ms,
)
from crate.db.repositories.tasks_shared import DB_HEAVY_TASKS
from crate.process_recycle import recycle_if_over
from crate.worker_handlers import RUN_AGAIN_AFTER_KEY

log = logging.getLogger(__name__)

# ── Timing constants ──────────────────────────────────────────────
HEARTBEAT_INTERVAL_SECONDS = 15
DB_HEAVY_LOCK_TIMEOUT_SECONDS = 60
DB_HEAVY_LOCK_RETRY_SECONDS = 5
DB_HEAVY_LOCK_TTL_SECONDS = 7200  # 2h max
DOWNLOAD_SLOT_TIMEOUT_SECONDS = 120
DOWNLOAD_SEM_TTL_SECONDS = 14400  # 4h — matches tidal_download timeout
TASK_REQUEUE_DELAY_MS = 30_000
TASK_REQUEUE_DELAY_LONG_MS = 3600_000  # 1h cap for deferred downloads
DOWNLOAD_WINDOW_RETRY_MS = 300_000  # 5 min


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


DOWNLOAD_SEM_MAX = _env_int("CRATE_DOWNLOAD_SEM_MAX", 2)

# ── Pool configuration ────────────────────────────────────────────
# task_type → TaskPoolConfig(queue, priority, time_limit_seconds, max_retries)
#
# Queues:
#   fast    — I/O-bound: HTTP APIs, light DB
#   heavy   — CPU-bound: audio analysis, bliss vectors
#   default — mixed: sync, pipeline, downloads, management
#   content — long new-content processing (process_new_content), in pools of
#             its own so it never starves downloads and artwork on default
#   maintenance — deferrable repair/sync/export work
#   playback — interactive playback delivery and stream variant preparation
#   ai      — every interactive AI-provider call (≤ 300s; crate.ai.queues)
#   ai_bulk — long AI-provider batches such as the genre taxonomy runs
#
# A task that calls a model (directly or through a domain helper) belongs in
# ai or ai_bulk and nowhere else; tests/test_actor_config.py enforces it. Paid
# AI work keeps max_retries=0: the runtime reserves before transmitting and a
# connection-concurrency refusal is requeued by the actor, not retried.


class TaskPoolConfig(NamedTuple):
    queue: str
    priority: int
    time_limit_seconds: int
    max_retries: int


TASK_POOL_CONFIG: dict[str, TaskPoolConfig] = {
    # Admin-triggered and short (30s discovery budget): interactive lane.
    "ai_catalog_refresh": TaskPoolConfig("ai", 0, 180, 0),
    "ai_profile_test": TaskPoolConfig("ai", 0, 180, 0),
    # One genres.eq.propose call (≤ 45s) plus the optional apply.
    "propose_genre_eq": TaskPoolConfig("ai", 0, 120, 0),
    # One playlists.description.generate call (≤ 45s) plus the optional apply.
    "generate_playlist_description": TaskPoolConfig("ai", 0, 120, 0),
    # One genres.taxonomy.propose call (≤ 90s) after catalog and evidence reads.
    "propose_genre_taxonomy_node": TaskPoolConfig("ai", 0, 180, 0),
    # Replays the deterministic scene plan, then one music_paths.refine call (≤ 8s).
    "refine_music_path": TaskPoolConfig("ai", 0, 120, 0),
    # Loads one candidate (a fanart download stops within 30s + one 12s read), then one
    # artwork.hero.analyze call (≤ 90s).
    "analyze_artist_hero_candidate": TaskPoolConfig("ai", 0, 180, 0),
    # Manually requested artist facet proposal, independent of enrichment.
    "generate_entity_description": TaskPoolConfig("ai", 0, 180, 0),
    "infer_entity_artist": TaskPoolConfig("ai_bulk", 2, 180, 0),
    # A curator's scene or label refinement: context reads (bounded SQL), then one
    # scenes.refine / labels.refine call (≤ 90s) plus the 30s call margin.
    "refine_entity": TaskPoolConfig("ai", 0, 180, 0),
    "sweep_entity_artists": TaskPoolConfig("default", 1, 180, 0),
    "import_entity_seed": TaskPoolConfig("default", 1, 300, 0),
    "infer_artist_facets": TaskPoolConfig("ai", 0, 180, 0),
    # Error inbox: one ops.error.triage call (≤ 90s) plus the 30s call margin; queued
    # by the sync or a backlog.
    "triage_error_issue": TaskPoolConfig("ai", 1, 150, 0),
    # A person's Investigate: Sentry evidence reads (≤ 20s), then one
    # ops.error.investigate call (≤ 90s).
    "investigate_error_issue": TaskPoolConfig("ai", 0, 180, 0),
    # Error triage evaluation (gate EG2): Sentry reads for listed issues the inbox no
    # longer holds (≤ 600s), then one ops.error.triage call (≤ 90s) for each of at
    # most 100 issues, nothing saved; queued by tools/error-inbox-eval.
    "evaluate_error_triage": TaskPoolConfig("ai_bulk", 3, 10800, 0),
    # One smart_mix.transition.refine call (≤ 45 s) for a transition about to
    # play: top priority. 120 s leaves the longest action maximum (90 s) after
    # the call margin, like the other ai tasks.
    "smart_mix_refine_transition": TaskPoolConfig("ai", 0, 120, 0),
    # User-initiated (priority 0) — these should run ASAP
    "tidal_download": TaskPoolConfig(
        "default", 0, 14400, 0
    ),  # 4h — artist discographies in FLAC are huge
    "soulseek_download": TaskPoolConfig(
        "default", 0, 7200, 2
    ),  # 2h — soulseek transfers are slow
    # Batch driver: each run lasts seconds and reschedules itself with
    # run_again_later, so it stays on the default queue next to the downloads it
    # dispatches.
    "soulseek_discography": TaskPoolConfig("default", 1, 300, 0),
    "delete_artist": TaskPoolConfig("default", 0, 300, 0),
    "delete_album": TaskPoolConfig("default", 0, 300, 0),
    "library_track_quarantine": TaskPoolConfig("default", 0, 180, 0),
    "library_track_restore": TaskPoolConfig("default", 0, 180, 0),
    "library_track_hard_delete": TaskPoolConfig("default", 0, 180, 0),
    "library_quarantined_track_hard_delete": TaskPoolConfig("default", 0, 180, 0),
    "library_quarantined_tracks_hard_delete_all": TaskPoolConfig("default", 0, 1800, 0),
    "library_track_move": TaskPoolConfig("default", 0, 300, 0),
    "library_album_move_to_artist": TaskPoolConfig("default", 0, 600, 0),
    "library_album_merge": TaskPoolConfig("default", 0, 600, 0),
    "library_album_split": TaskPoolConfig("default", 0, 600, 0),
    "library_artist_merge": TaskPoolConfig("default", 0, 900, 0),
    "move_artist": TaskPoolConfig("default", 0, 600, 0),
    "update_artist_metadata": TaskPoolConfig("default", 0, 120, 0),
    "update_album_tags": TaskPoolConfig("default", 0, 300, 0),
    "update_track_tags": TaskPoolConfig("default", 0, 120, 0),
    "match_apply": TaskPoolConfig("default", 0, 300, 0),
    "fetch_cover": TaskPoolConfig("fast", 0, 120, 2),
    "apply_cover": TaskPoolConfig("fast", 0, 60, 0),
    "fetch_album_cover": TaskPoolConfig("fast", 0, 120, 1),
    "upload_image": TaskPoolConfig("fast", 0, 60, 0),
    "import_artist_artwork_asset": TaskPoolConfig("fast", 0, 60, 0),
    "assign_artist_artwork_slot": TaskPoolConfig("fast", 0, 60, 0),
    "delete_artist_artwork_asset": TaskPoolConfig("fast", 0, 60, 0),
    "delete_artist_hero_composition": TaskPoolConfig("fast", 0, 60, 0),
    "compose_artist_hero": TaskPoolConfig("fast", 0, 60, 0),
    "preview_artist_hero": TaskPoolConfig("fast", 0, 120, 0),
    "recompose_artist_hero": TaskPoolConfig("fast", 0, 60, 0),
    "resolve_external_artist_artwork": TaskPoolConfig("fast", 0, 30, 1),
    "prime_jam_auto_dj": TaskPoolConfig("fast", 0, 120, 2),
    "materialize_artwork_variants": TaskPoolConfig("default", 1, 300, 1),
    "library_upload": TaskPoolConfig("default", 0, 7200, 1),
    "library_withdraw_contribution": TaskPoolConfig("default", 0, 1800, 0),
    "library_cleanup_user_contributions": TaskPoolConfig("default", 1, 3600, 0),
    "import_queue_item": TaskPoolConfig("default", 0, 3600, 0),
    "import_queue_all": TaskPoolConfig("default", 0, 14400, 0),
    "import_queue_remove": TaskPoolConfig("default", 0, 300, 0),
    "federation_import_album": TaskPoolConfig("default", 0, 14400, 0),
    "federation_sync_catalog": TaskPoolConfig("maintenance", 2, 7200, 1),
    "federation_health_poll": TaskPoolConfig("maintenance", 1, 300, 0),
    "federation_directory_refresh": TaskPoolConfig("maintenance", 2, 600, 1),
    "federation_build_catalog_summaries": TaskPoolConfig("maintenance", 3, 900, 1),
    "federation_build_catalog_snapshots": TaskPoolConfig("maintenance", 3, 1800, 1),
    "federation_build_catalog_digests": TaskPoolConfig("maintenance", 3, 1800, 1),
    "federation_fetch_peer_summaries": TaskPoolConfig("maintenance", 2, 300, 0),
    "global_catalog_reconcile_incremental": TaskPoolConfig("maintenance", 2, 7200, 0),
    "global_catalog_reconcile_full": TaskPoolConfig("maintenance", 3, 14400, 0),
    # One catalog sweep: blocks of 200 artists, each call at most 15s by default.
    # No retries: failed blocks stay pending/error and the refresh retries them.
    "sync_catalog_artist_facets": TaskPoolConfig("maintenance", 2, 3600, 0),
    "refresh_catalog_facets": TaskPoolConfig("maintenance", 2, 3600, 0),
    # Mirrors the featured labels and scenes: a few hundred small reads. Not
    # retried: the next refresh or the admin's "Sync now" runs it again.
    "sync_catalog_registry": TaskPoolConfig("maintenance", 2, 1800, 0),
    "reset_enrichment": TaskPoolConfig("fast", 1, 120, 0),
    "refresh_user_listening_stats": TaskPoolConfig("fast", 1, 300, 0),
    "refresh_dirty_listening_stats": TaskPoolConfig("fast", 1, 120, 0),
    # Idempotent rebuilds from user_track_daily; one retry keeps the days of a
    # transient failure, since the task params are their only record.
    "rebuild_instance_listening_days": TaskPoolConfig("fast", 1, 300, 1),
    "backfill_instance_listening_rollups": TaskPoolConfig("maintenance", 3, 600, 1),
    "refresh_home_discovery_snapshot": TaskPoolConfig("fast", 1, 120, 1),
    "refresh_user_stats_dashboard_snapshot": TaskPoolConfig("fast", 1, 300, 1),
    "refresh_instance_stats_dashboard_snapshot": TaskPoolConfig("fast", 1, 600, 1),
    "refresh_collection_insights": TaskPoolConfig("maintenance", 2, 600, 1),
    "refresh_probable_setlist": TaskPoolConfig("fast", 1, 180, 3),
    "refresh_show_probable_setlists": TaskPoolConfig("fast", 1, 300, 1),
    "generate_cast_spectrum": TaskPoolConfig("heavy", 1, 1200, 2),
    # New content processing (priority 1)
    # Organise, enrich and MusicBrainz lookups for one artist: can run for an hour
    # or more, so it has its own lane (crate.content_queue). Messages sent to
    # default before this lane existed still run there: Dramatiq resolves the
    # actor by name, not by queue.
    "process_new_content": TaskPoolConfig("content", 1, 14400, 0),
    "enrich_artist": TaskPoolConfig("fast", 1, 180, 2),
    "sync_lyrics": TaskPoolConfig("maintenance", 2, 7200, 1),
    "analyze_album_full": TaskPoolConfig(
        "fast", 1, 60, 0
    ),  # just resets state for background daemon
    # Scheduled recurring (priority 2)
    "library_sync": TaskPoolConfig("maintenance", 2, 3600, 0),
    "library_pipeline": TaskPoolConfig("maintenance", 2, 7200, 0),
    "health_check": TaskPoolConfig("maintenance", 2, 1500, 0),
    "quality_check": TaskPoolConfig("maintenance", 2, 1800, 0),
    "show_extract": TaskPoolConfig("ai", 2, 180, 0),
    "agent_maintenance": TaskPoolConfig("maintenance", 2, 1800, 0),
    "agent_tidal_download": TaskPoolConfig("default", 0, 14400, 0),
    "agent_control": TaskPoolConfig("fast", 0, 60, 0),
    "repair": TaskPoolConfig("maintenance", 2, 3600, 0),
    "prepare_library_repairs": TaskPoolConfig("maintenance", 0, 1800, 0),
    "repair_duplicate_tracks": TaskPoolConfig("maintenance", 2, 3600, 0),
    "compute_analytics": TaskPoolConfig("maintenance", 2, 600, 0),
    "compute_product_kpis": TaskPoolConfig("maintenance", 2, 900, 0),
    "compute_observability_summary": TaskPoolConfig("maintenance", 2, 120, 0),
    "compute_recommendation_skips": TaskPoolConfig("maintenance", 2, 300, 0),
    # Error inbox: Sentry calls with external effects never retry.
    "sync_error_issues": TaskPoolConfig("maintenance", 1, 120, 0),
    "update_error_issue_status": TaskPoolConfig("fast", 0, 30, 0),
    "test_error_tracking_connection": TaskPoolConfig("fast", 0, 30, 0),
    # Launch fix: one submission to the fix executor, never retried.
    "dispatch_error_fix": TaskPoolConfig("fast", 0, 30, 0),
    # Fix runs: scheduled tracking of their pull requests (it merges approved ones
    # once green); Approve & merge and Discard change GitHub, so none retries.
    "track_error_fixes": TaskPoolConfig("maintenance", 2, 120, 0),
    "merge_error_fix": TaskPoolConfig("fast", 0, 60, 0),
    "discard_error_fix": TaskPoolConfig("fast", 0, 60, 0),
    # Works in batches of at most NEW_RELEASE_BATCH_SECONDS (worker_handlers/
    # acquisition.py) and gives the worker back between them.
    "check_new_releases": TaskPoolConfig("maintenance", 2, 1800, 1),
    "promote_due_releases": TaskPoolConfig("maintenance", 2, 900, 0),
    "scan": TaskPoolConfig("maintenance", 2, 1800, 0),
    "fix_issues": TaskPoolConfig("maintenance", 2, 3600, 0),
    "fetch_artist_covers": TaskPoolConfig("maintenance", 2, 300, 1),
    "batch_retag": TaskPoolConfig("maintenance", 2, 3600, 0),
    "batch_covers": TaskPoolConfig("maintenance", 2, 3600, 0),
    "wipe_library": TaskPoolConfig("default", 2, 300, 0),
    "rebuild_library": TaskPoolConfig("default", 2, 14400, 0),
    "resolve_duplicates": TaskPoolConfig("default", 2, 600, 0),
    "write_portable_metadata": TaskPoolConfig("maintenance", 2, 14400, 0),
    "rehydrate_portable_metadata": TaskPoolConfig("maintenance", 2, 14400, 0),
    "export_rich_metadata": TaskPoolConfig("maintenance", 2, 28800, 0),
    # Background batch (priority 3)
    "enrich_artists": TaskPoolConfig("maintenance", 3, 86400, 0),
    "enrich_mbids": TaskPoolConfig("maintenance", 3, 86400, 0),
    "rematch_album_mbids": TaskPoolConfig("maintenance", 3, 1800, 0),
    "compute_popularity": TaskPoolConfig("maintenance", 3, 3600, 0),
    "compute_bliss": TaskPoolConfig(
        "fast", 3, 60, 0
    ),  # just resets state for background daemon
    "analyze_tracks": TaskPoolConfig(
        "fast", 2, 60, 0
    ),  # just resets state for background daemon
    "analyze_all": TaskPoolConfig(
        "fast", 3, 60, 0
    ),  # just resets state for background daemon
    "compute_smart_mix_profile": TaskPoolConfig("heavy", 2, 900, 2),
    "backfill_smart_mix_profiles": TaskPoolConfig("heavy", 3, 1800, 0),
    # Smart Mix playlists' stems (Smart Mix Stems ST2.PR3): one track per run, ahead
    # of the backfill (3) and behind interactive work; the handler retries tracks.
    "analyze_playlist_stems": TaskPoolConfig("heavy", 2, 7200, 0),
    "refresh_smart_mix_coverage": TaskPoolConfig("maintenance", 3, 300, 0),
    # Daily retention of AI refinements (SM3-D5): records queued reads, then
    # deletes rows unread for 180 days. No model call.
    "cleanup_smart_mix_refinements": TaskPoolConfig("maintenance", 3, 600, 0),
    # Backups engine (admin backups, BK1): pg_dump of the database and the
    # grandfather-father-son pruning of the local dumps. Scheduled work, priority 2;
    # no retries, a failed run waits for the next schedule or a manual run.
    "backup_dump": TaskPoolConfig("maintenance", 2, 14400, 0),
    "backup_local_retention": TaskPoolConfig("maintenance", 2, 600, 0),
    # Test connection of a backup destination (BK2): asked from Admin, so priority 0
    # on the default queue; restic init plus a probe stay well under 15 minutes.
    "backup_test_destination": TaskPoolConfig("default", 0, 900, 0),
    # Test of unsaved settings (BK4): the rclone probe only.
    "backup_probe_destination": TaskPoolConfig("default", 0, 300, 0),
    # Backup policies (BK3): copies, verification and drills hold one destination's
    # lock each; the tick only reads and queues.
    "backup_offsite": TaskPoolConfig("maintenance", 2, 21600, 0),
    "backup_verify": TaskPoolConfig("maintenance", 3, 21600, 0),
    "backup_restore_drill": TaskPoolConfig("maintenance", 3, 14400, 0),
    "backup_policies_tick": TaskPoolConfig("maintenance", 1, 300, 0),
    # Backup alerts and metrics (BK6): a few small reads, then the alert state and
    # the gauges; scheduled every 5 minutes while backups are in use.
    "backup_alerts": TaskPoolConfig("maintenance", 1, 120, 0),
    "backfill_track_audio_fingerprints": TaskPoolConfig("heavy", 3, 14400, 0),
    "index_genres": TaskPoolConfig("maintenance", 3, 600, 0),
    "infer_genre_taxonomy": TaskPoolConfig("ai_bulk", 3, 3600, 0),
    "rebuild_genre_taxonomy_proposals": TaskPoolConfig("ai_bulk", 3, 7200, 0),
    "enrich_genre_descriptions": TaskPoolConfig("maintenance", 3, 3600, 0),
    "sync_musicbrainz_genre_graph": TaskPoolConfig("maintenance", 3, 5400, 0),
    "cleanup_invalid_genre_taxonomy": TaskPoolConfig("maintenance", 3, 900, 0),
    "remux_m4a_dash": TaskPoolConfig("maintenance", 3, 7200, 0),
    "scan_missing_covers": TaskPoolConfig("maintenance", 3, 3600, 0),
    "fetch_artwork_all": TaskPoolConfig("maintenance", 3, 3600, 0),
    "backfill_artwork_variants": TaskPoolConfig("maintenance", 3, 900, 1),
    "backfill_artist_heroes": TaskPoolConfig("maintenance", 3, 1800, 0),
    "migrate_artist_heroes": TaskPoolConfig("maintenance", 3, 1800, 0),
    "migrate_artist_hero": TaskPoolConfig("maintenance", 3, 1800, 0),
    "rollback_artist_hero": TaskPoolConfig("maintenance", 3, 1800, 0),
    "derive_artist_hero": TaskPoolConfig("maintenance", 2, 180, 0),
    "cleanup_artwork_variants": TaskPoolConfig("maintenance", 3, 1800, 0),
    "repair_artwork_variants": TaskPoolConfig("maintenance", 3, 3600, 1),
    "backfill_similarities": TaskPoolConfig("maintenance", 3, 3600, 0),
    "normalize_artist_bios": TaskPoolConfig("maintenance", 2, 3600, 0),
    # Web collection (bounded request timeouts) plus one model call of ≤ 90s.
    "research_artist_bio": TaskPoolConfig("ai", 1, 300, 0),
    "sync_shows": TaskPoolConfig("maintenance", 3, 3600, 1),
    "bandcamp_connect_credentials": TaskPoolConfig("maintenance", 1, 900, 0),
    "bandcamp_sync_collection": TaskPoolConfig("maintenance", 2, 7200, 1),
    "bandcamp_discover_refresh": TaskPoolConfig("maintenance", 2, 600, 1),
    "bandcamp_import_purchase": TaskPoolConfig("default", 0, 14400, 0),
    "bandcamp_radar_refresh": TaskPoolConfig("maintenance", 2, 600, 1),
    "bandcamp_backfill_entity_urls": TaskPoolConfig("maintenance", 2, 7200, 0),
    "bandcamp_withdraw_contribution": TaskPoolConfig("default", 0, 1800, 0),
    "bandcamp_cleanup_user_contributions": TaskPoolConfig("default", 1, 3600, 0),
    "cleanup_incomplete_downloads": TaskPoolConfig("default", 3, 600, 0),
    # Storage migration (priority 1 — user-initiated, long-running)
    "migrate_storage_v2": TaskPoolConfig(
        "maintenance", 1, 14400, 0
    ),  # deprecated legacy storage migration
    "fix_artist": TaskPoolConfig("maintenance", 1, 14400, 0),
    "verify_storage_v2": TaskPoolConfig(
        "maintenance", 2, 3600, 0
    ),  # deprecated legacy storage migration
    # Library completeness check
    "compute_completeness": TaskPoolConfig("maintenance", 3, 900, 1),
    # Playback delivery
    "prepare_stream_variant": TaskPoolConfig("playback", 0, 1200, 1),
    "warmup_stream_variants": TaskPoolConfig("maintenance", 3, 900, 0),
    "cleanup_stream_variants": TaskPoolConfig("maintenance", 3, 1800, 0),
    # Playlist generation
    "generate_system_playlist": TaskPoolConfig("fast", 1, 600, 0),
    "refresh_system_smart_playlists": TaskPoolConfig("maintenance", 3, 1800, 0),
    "persist_playlist_cover": TaskPoolConfig("fast", 0, 120, 1),
    "crate_download": TaskPoolConfig("default", 0, 7200, 0),
    "export_user_data": TaskPoolConfig("default", 0, 1800, 0),
    "cleanup_user_data_exports": TaskPoolConfig("maintenance", 2, 600, 0),
    # Listen i18n: one draft call (i18n.listen.draft allows ≤ 90s).
    "draft_i18n_translation": TaskPoolConfig("ai", 3, 300, 0),
}

# DB-heavy tasks — only one at a time via Redis mutex
DB_HEAVY_TASK_TYPES = frozenset(DB_HEAVY_TASKS)


# ── Heartbeat ─────────────────────────────────────────────────────


def _heartbeat_loop(task_id: str, stop_event: threading.Event):
    """Background thread: updates heartbeat_at while task runs."""
    from crate.db.repositories.tasks import heartbeat_task

    while not stop_event.wait(HEARTBEAT_INTERVAL_SECONDS):
        try:
            heartbeat_task(task_id)
        except Exception:
            log.debug("Heartbeat failed for %s", task_id, exc_info=True)


# ── Memory recycling ──────────────────────────────────────────────


def _check_memory():
    """Retire this process when its current RSS stays over the limit.

    The task has finished; the process stops taking messages and exits cleanly
    once Dramatiq acknowledges it (``crate.process_recycle``).
    """
    recycle_if_over()


# ── DB-heavy mutex ────────────────────────────────────────────────

_db_heavy_lock = threading.Lock()  # in-process lock
_DB_HEAVY_REDIS_KEY = "crate:db_heavy_lock"


def clear_db_heavy_lock():
    """Force-clear the DB-heavy lock for manual emergency recovery."""
    try:
        from crate.db.cache_runtime import get_redis

        r = get_redis()
        if r:
            r.delete(_DB_HEAVY_REDIS_KEY)
    except Exception:
        log.warning("Failed to clear DB-heavy lock", exc_info=True)


def _acquire_db_heavy_lock(
    task_id: str, timeout: int = DB_HEAVY_LOCK_TIMEOUT_SECONDS
) -> bool:
    """Acquire a Redis-based mutex for DB-heavy tasks. Blocks up to timeout seconds."""
    try:
        from crate.db.cache_runtime import get_redis

        r = get_redis()
        if not r:
            log.warning(
                "Redis unavailable — DB-heavy lock cannot be acquired, proceeding without lock"
            )
            return True  # no Redis → proceed with warning
        deadline = time.time() + timeout
        while time.time() < deadline:
            if r.set(
                _DB_HEAVY_REDIS_KEY, task_id, nx=True, ex=DB_HEAVY_LOCK_TTL_SECONDS
            ):
                return True
            time.sleep(DB_HEAVY_LOCK_RETRY_SECONDS)
        return False
    except Exception:
        log.warning(
            "Failed to acquire DB-heavy lock, proceeding without lock", exc_info=True
        )
        return True


def _release_db_heavy_lock(task_id: str):
    """Release the DB-heavy mutex. Uses Lua script for atomic check-and-delete."""
    try:
        from crate.db.cache_runtime import get_redis

        r = get_redis()
        if r:
            # Atomic: only delete if we hold the lock
            r.eval(
                "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end",
                1,
                _DB_HEAVY_REDIS_KEY,
                task_id,
            )
            log.debug("Released DB-heavy lock for task %s", task_id)
    except Exception:
        log.warning(
            "Failed to release DB-heavy lock for task %s", task_id, exc_info=True
        )


# ── Download concurrency limiter ──────────────────────────────────
# Tidal/Soulseek downloads are I/O-heavy and Tidal rate-limits
# aggressively.  Allow at most 2 concurrent downloads across all
# workers via a Redis-based counting semaphore.

DOWNLOAD_TASK_TYPES = frozenset(
    {
        "tidal_download",
        "agent_tidal_download",
        "soulseek_download",
        "bandcamp_import_purchase",
    }
)


def _is_download_allowed() -> bool:
    """Check if downloads should run right now.

    Three conditions, all must pass (when enabled):
    1. Time window: current time is within download_window_start/end
    2. Active users: fewer than download_max_active_users are using the app
    3. Active streams: fewer than download_max_active_streams are streaming

    Each condition is independently toggleable. If all are disabled,
    downloads run immediately (default behavior).
    """
    from crate.db.repositories.runtime_policy import (
        read_runtime_policy_state,
        record_runtime_adoption,
    )
    from crate.runtime_policy_contract import download_policy_status

    try:
        state = read_runtime_policy_state(include_adoptions=False)
        decision = download_policy_status(
            state["policy"],
            active_users=_count_active_users(),
            active_streams=_count_active_streams(),
        )
        if not decision["signals_available"]:
            return False
        record_runtime_adoption(
            "download_window", state["configured_revision"], state["policy_hash"]
        )
        return decision["downloads_allowed_now"]
    except Exception:
        log.warning("Download policy unavailable; deferring download", exc_info=True)
        return False


def _is_in_time_window() -> bool:
    from crate.db.repositories.runtime_policy import read_runtime_policy_state
    from crate.runtime_policy_contract import window_status

    try:
        state = read_runtime_policy_state(include_adoptions=False)
        return window_status(state["policy"]["download_window"])["in_window"]
    except Exception:
        return False


def _count_active_users() -> int | None:
    """Count users actually listening (play events in the last 5 minutes).

    NOT based on session last_seen_at — that fires on every heartbeat
    even for idle tabs. ``user_play_events`` reflects actual playback,
    which is the real indicator of load.
    """
    try:
        from crate.db.queries.management import count_recent_active_users

        return count_recent_active_users(window_minutes=5)
    except Exception:
        log.debug("Active users count failed", exc_info=True)
        return None


def _count_active_streams() -> int | None:
    """Count distinct streams in the last 3 minutes (tracks being played).

    Uses recent ``user_play_events`` as a best-effort playback signal.
    More granular than _count_active_users — counts recent stream events,
    not just unique users.
    """
    try:
        from crate.db.queries.management import count_recent_streams

        return count_recent_streams(window_minutes=3)
    except Exception:
        log.debug("Active streams count failed", exc_info=True)
        return None


def _ms_until_download_window() -> int:
    """Milliseconds until the next download window opens (or 5 min if user-gated)."""
    from crate.db.repositories.runtime_policy import read_runtime_policy_state
    from crate.runtime_policy_contract import window_status

    try:
        state = read_runtime_policy_state(include_adoptions=False)
        window = window_status(state["policy"]["download_window"])
        if not window["in_window"]:
            return max(1000, window["seconds_until_start"] * 1000)
    except Exception:
        log.debug("Cannot inspect next download window", exc_info=True)
    # If deferred by active users/streams, retry in 5 minutes
    return DOWNLOAD_WINDOW_RETRY_MS


def get_suggested_download_limits() -> dict:
    """Suggest download concurrency limits based on server hardware.

    Returns recommended settings that can be shown in the admin UI
    as defaults or hints.
    """
    import os
    import shutil

    cpu_count = os.cpu_count() or 2
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    ram_gb = int(line.split()[1]) / (1024 * 1024)
                    break
            else:
                ram_gb = 4
    except Exception:
        ram_gb = 4

    try:
        disk = shutil.disk_usage("/music")
        disk_free_gb = disk.free / (1024**3)
    except Exception:
        disk_free_gb = 100

    # Heuristics:
    # - Active users threshold: ~1 per GB of RAM (min 2)
    # - Active streams threshold: ~1 per CPU core (min 1)
    # - Download slots: 1 for <=4GB RAM, 2 for >4GB
    suggested_max_users = max(2, int(ram_gb * 0.8))
    suggested_max_streams = max(1, cpu_count - 1)
    suggested_download_slots = 1 if ram_gb <= 4 else 2

    return {
        "cpu_cores": cpu_count,
        "ram_gb": round(ram_gb, 1),
        "disk_free_gb": round(disk_free_gb, 0),
        "suggested_max_active_users": suggested_max_users,
        "suggested_max_active_streams": suggested_max_streams,
        "suggested_download_slots": suggested_download_slots,
        "explanation": (
            f"Server has {cpu_count} cores, {ram_gb:.1f} GB RAM, {disk_free_gb:.0f} GB free disk. "
            f"Recommended: defer downloads when {suggested_max_users}+ users or "
            f"{suggested_max_streams}+ streams are active. "
            f"Max {suggested_download_slots} concurrent download(s)."
        ),
    }


_DOWNLOAD_SEM_KEY = "crate:download_semaphore"
_DOWNLOAD_SLOT_ACQUIRE_SCRIPT = """
if redis.call("SISMEMBER", KEYS[1], ARGV[1]) == 1 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[3]))
    return 1
end
local current = redis.call("SCARD", KEYS[1])
if current < tonumber(ARGV[2]) then
    redis.call("SADD", KEYS[1], ARGV[1])
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[3]))
    return 1
end
return 0
"""


def _try_acquire_download_slot(redis_client, task_id: str) -> bool:
    acquired = redis_client.eval(
        _DOWNLOAD_SLOT_ACQUIRE_SCRIPT,
        1,
        _DOWNLOAD_SEM_KEY,
        task_id,
        DOWNLOAD_SEM_MAX,
        DOWNLOAD_SEM_TTL_SECONDS,
    )
    return int(acquired or 0) == 1


def _acquire_download_slot(
    task_id: str,
    timeout: int = DOWNLOAD_SLOT_TIMEOUT_SECONDS,
    *,
    fail_closed: bool = False,
) -> bool:
    try:
        from crate.db.cache_runtime import get_redis

        r = get_redis()
        if not r:
            return not fail_closed
        deadline = time.time() + timeout
        while time.time() < deadline:
            if _try_acquire_download_slot(r, task_id):
                return True
            time.sleep(10)
        return False
    except Exception:
        log.warning("Failed to acquire download slot", exc_info=True)
        return not fail_closed


def _release_download_slot(task_id: str):
    try:
        from crate.db.cache_runtime import get_redis

        r = get_redis()
        if r:
            r.srem(_DOWNLOAD_SEM_KEY, task_id)
    except Exception:
        log.warning("Failed to release download slot for %s", task_id, exc_info=True)


def clear_download_slots():
    """Force-clear the download semaphore for manual emergency recovery."""
    try:
        from crate.db.cache_runtime import get_redis

        r = get_redis()
        if r:
            r.delete(_DOWNLOAD_SEM_KEY)
    except Exception:
        log.warning("Failed to clear download slots", exc_info=True)


# ── Generic task executor ─────────────────────────────────────────


def _send_later(task_type: str, task_id: str, delay_ms: int, ai_requeues: int = 0):
    """Send the task's message again, keeping its AI capacity attempt count."""
    actor = _actors.get(task_type)
    if not actor:
        return
    options: dict[str, Any] = {"args": (task_id,), "delay": delay_ms}
    if ai_requeues:
        options["kwargs"] = {"ai_requeues": ai_requeues}
    actor.send_with_options(**options)


def _requeue_later(
    task_type: str,
    task_id: str,
    *,
    delay_ms: int,
    progress: str,
    ai_requeues: int = 0,
) -> bool:
    """Return a running task to pending and send its message again later.

    A cancellation request wins: the row is left alone and the cancellation is
    acknowledged instead. Returns whether the task was requeued.

    Once the row is pending a failed send must not fail the task: the caller's
    error path would mark a task that never ran again as failed. The stale
    pending redispatch of the service loop sends it again instead.
    """
    from crate.db.repositories.tasks import requeue_running_task
    from crate.worker import _is_cancelled

    if requeue_running_task(task_id, progress=progress) is None:
        if _is_cancelled(task_id):
            from crate.db.repositories.task_control import acknowledge_cancellation

            acknowledged = acknowledge_cancellation(task_id)
            if acknowledged:
                from crate.db.events import _publish_to_redis

                _publish_to_redis(
                    task_id,
                    "task_done",
                    {
                        "type": "task_done",
                        "status": acknowledged["status"],
                        "task_type": task_type,
                    },
                    "",
                )
        log.info("Task %s (%s) not requeued: no longer running", task_id, task_type)
        return False
    try:
        _send_later(task_type, task_id, delay_ms, ai_requeues=ai_requeues)
    except Exception:
        log.warning(
            "Task %s (%s) is pending but its message could not be sent; "
            "the stale pending redispatch will send it",
            task_id,
            task_type,
            exc_info=True,
        )
    return True


def _requeue_for_ai_capacity(task_type: str, task_id: str, attempt: int) -> None:
    """Put an AI task refused for connection concurrency back in its queue."""
    delay_ms = requeue_delay_ms()
    if not _requeue_later(
        task_type,
        task_id,
        delay_ms=delay_ms,
        progress=(
            "Waiting for AI provider capacity; "
            f"retry {attempt}/{AI_CONCURRENCY_REQUEUE_LIMIT} in {delay_ms // 1000}s"
        ),
        ai_requeues=attempt,
    ):
        return
    log.info(
        "Task %s (%s) waiting for AI provider capacity; requeue %d/%d in %dms",
        task_id,
        task_type,
        attempt,
        AI_CONCURRENCY_REQUEUE_LIMIT,
        delay_ms,
    )


def _execute_task(task_type: str, task_id: str, ai_requeues: int = 0):
    """Generic wrapper: read PG task → run handler → update PG → check memory."""
    # Dramatiq's time limit runs from here; AI calls must end before it.
    message_started = time.monotonic()
    from crate.config import load_config
    from crate.db.queries.tasks import get_task
    from crate.db.repositories.task_control import acknowledge_cancellation
    from crate.db.repositories.tasks import fail_or_retry_task, start_task, update_task
    from crate.resource_governor import record_decision, should_defer_task
    from crate.worker import TASK_HANDLERS, _is_cancelled

    task = get_task(task_id)
    if not task:
        log.warning("Task %s not found in DB, skipping", task_id)
        return
    if task.get("status") == "cancelled":
        log.info("Task %s already cancelled, skipping", task_id)
        _try_fan_in_parent(task, task_type, task_id)
        return

    handler = TASK_HANDLERS.get(task_type)
    if not handler:
        update_task(task_id, status="failed", error=f"Unknown task type: {task_type}")
        return

    resource_decision = should_defer_task(
        "agent_maintenance"
        if task_type in {"soulseek_download", "agent_tidal_download"}
        and task.get("params", {}).get("agent_command")
        else task_type,
        task.get("params", {}),
    )
    if not resource_decision.allowed:
        record_decision(resource_decision, task_type=task_type, source="task_start")
        log.info(
            "Task %s (%s) deferred by resource governor: %s",
            task_id,
            task_type,
            resource_decision.reason,
        )
        update_task(
            task_id,
            progress=f"Deferred by resource governor: {resource_decision.reason}",
        )
        _send_later(
            task_type,
            task_id,
            max(1, resource_decision.defer_seconds) * 1000,
            ai_requeues,
        )
        return

    # DB-heavy mutex — check BEFORE marking as running
    is_db_heavy = task_type in DB_HEAVY_TASK_TYPES
    if is_db_heavy:
        if not _acquire_db_heavy_lock(task_id):
            log.info(
                "Task %s (%s) waiting for DB-heavy lock, re-enqueueing in 30s",
                task_id,
                task_type,
            )
            actor = _actors.get(task_type)
            if actor:
                actor.send_with_options(args=(task_id,), delay=TASK_REQUEUE_DELAY_MS)
            return

    # Download deferral: time window + active user/stream limits
    is_download = task_type in DOWNLOAD_TASK_TYPES
    if is_download and not _is_download_allowed():
        delay_ms = _ms_until_download_window()
        active_users = _count_active_users()
        active_streams = _count_active_streams()
        reason = []
        from crate.db.cache_settings import get_setting

        if (
            get_setting("download_window_enabled", "false") == "true"
            and not _is_in_time_window()
        ):
            reason.append("outside download window")
        if active_users and active_users > 0:
            reason.append(f"{active_users} active user(s)")
        if active_streams and active_streams > 0:
            reason.append(f"{active_streams} active stream(s)")
        reason_str = ", ".join(reason) or "conditions not met"
        log.info(
            "Task %s (%s) deferred: %s. Retrying in %dmin",
            task_id,
            task_type,
            reason_str,
            delay_ms // 60000,
        )
        update_task(task_id, progress=f"Deferred: {reason_str}")
        actor = _actors.get(task_type)
        if actor:
            actor.send_with_options(
                args=(task_id,), delay=min(delay_ms, TASK_REQUEUE_DELAY_LONG_MS)
            )
        return

    # Download concurrency limiter
    if is_download:
        if not (
            _acquire_download_slot(task_id, fail_closed=True)
            if task.get("params", {}).get("agent_command")
            else _acquire_download_slot(task_id)
        ):
            log.info(
                "Task %s (%s) waiting for download slot, re-enqueueing in 30s",
                task_id,
                task_type,
            )
            actor = _actors.get(task_type)
            if actor:
                actor.send_with_options(args=(task_id,), delay=TASK_REQUEUE_DELAY_MS)
            return

    # Atomically claim the DB task row.  Dramatiq can redeliver a message or
    # receive a redispatch for a stale pending task; only the first worker that
    # flips pending -> running is allowed to execute the handler.
    worker_id = f"{os.uname().nodename}:{os.getpid()}:{threading.get_ident()}"
    policy_claim = {}
    if getattr(resource_decision, "policy_revision", None) is not None:
        policy_claim = {
            "expected_policy_revision": resource_decision.policy_revision,
            "expected_policy_hash": resource_decision.policy_hash,
        }
    started = start_task(task_id, worker_id=worker_id, **policy_claim)
    if not started:
        fresh = get_task(task_id)
        if fresh and fresh.get("status") in {
            "completed",
            "failed",
            "cancelled",
            "running",
            "delegated",
            "completing",
        }:
            log.info(
                "Task %s (%s) is already %s; skipping duplicate message",
                task_id,
                task_type,
                fresh.get("status"),
            )
        else:
            if fresh and fresh.get("status") == "pending":
                _send_later(task_type, task_id, TASK_REQUEUE_DELAY_MS, ai_requeues)
            log.info("Task %s (%s) waiting for runtime admission", task_id, task_type)
        if is_db_heavy:
            _release_db_heavy_lock(task_id)
        if is_download:
            _release_download_slot(task_id)
        return

    # Start heartbeat
    import time as _time

    _task_start = _time.monotonic()

    hb_stop = threading.Event()
    hb_thread = threading.Thread(
        target=_heartbeat_loop, args=(task_id, hb_stop), daemon=True
    )
    hb_thread.start()

    # Record queue wait time (created → first running). A retried or requeued
    # task already started once; counting from creation again would report its
    # earlier runs and delays as queue wait.
    try:
        from crate.metrics import record

        created = task.get("created_at")
        if created and hasattr(created, "timestamp") and not task.get("started_at"):
            wait_sec = _time.time() - created.timestamp()
            record("worker.queue.wait", wait_sec, {"type": task_type})
    except Exception:
        log.debug("Queue wait recording failed", exc_info=True)

    try:
        from crate.agent_diagnostics import DiagnosticError
        from crate.db.repositories.agent_task_control import check_task_authority

        authority_failed = False
        if task.get("origin") == "agent":
            try:
                check_task_authority(task_id)
            except DiagnosticError as error:
                from crate.db.repositories.agent_requests import fail_job

                if (task.get("params") or {}).get("agent_command"):
                    result = fail_job(task_id, error.code, str(error))
                else:
                    result = {
                        "status": "failed",
                        "error": str(error),
                        "error_code": error.code,
                        "verification": {"status": "not_required"},
                    }
                authority_failed = True
        if not authority_failed:
            config = load_config()
            queue = get_queue_for_task(task_type)
            if queue in AI_QUEUES:
                deadline = (
                    message_started
                    + TASK_POOL_CONFIG[task_type].time_limit_seconds
                    - AI_CALL_DEADLINE_MARGIN_SECONDS
                )
                with concurrency_window(
                    queue, ai_requeues, deadline=deadline, task_id=task_id
                ):
                    result = handler(task_id, task.get("params", {}), config)
            else:
                result = handler(task_id, task.get("params", {}), config)

        if not authority_failed and _is_cancelled(task_id):
            if isinstance(result, dict) and result.get("_delegated"):
                update_task(task_id, status="delegated", result=result)
            acknowledged = acknowledge_cancellation(
                task_id, result if isinstance(result, dict) else None
            )
            if acknowledged:
                from crate.db.events import _publish_to_redis

                _publish_to_redis(
                    task_id,
                    "task_done",
                    {
                        "type": "task_done",
                        "status": acknowledged["status"],
                        "task_type": task_type,
                    },
                    "",
                )
                _try_fan_in_parent(task, task_type, task_id)
            log.info("Task %s observed cancellation request", task_id)
        elif isinstance(result, dict) and result.get("_delegated"):
            # Coordinator dispatched sub-tasks — don't mark completed yet.
            # The last child to finish will complete this task.
            # Set status to 'delegated' so zombie cleanup doesn't kill it.
            update_task(
                task_id,
                status="delegated",
                result={
                    "chunks": result.get("chunks", 0),
                    "artists": result.get("artists", 0),
                },
            )
            from crate.worker_handlers.analysis import _try_complete_parent

            _try_complete_parent(task_id, task_type)
            log.info(
                "Task %s (%s) delegated to %d chunks",
                task_id,
                task_type,
                result.get("chunks", 0),
            )
        elif isinstance(result, dict) and result.get(RUN_AGAIN_AFTER_KEY):
            # The handler waits for capacity without holding this process.
            delay_ms = max(1, round(float(result[RUN_AGAIN_AFTER_KEY]) * 1000))
            if _requeue_later(
                task_type,
                task_id,
                delay_ms=delay_ms,
                progress=str(result.get("progress") or "Waiting to run again"),
            ):
                log.debug(
                    "Task %s (%s) runs again in %dms", task_id, task_type, delay_ms
                )
        elif isinstance(result, dict) and (
            result.get("error") or result.get("status") in {"failed", "conflict"}
        ):
            error = str(
                result.get("error")
                or result.get("reason")
                or f"Task returned status {result.get('status')}"
            )[:500]
            update_task(task_id, status="failed", result=result, error=error)
            log.warning("Task %s (%s) failed: %s", task_id, task_type, error)
            # An expected failure (an external service misconfigured or down, which
            # the page already explains) stays failed but is not a Sentry error.
            if not result.get("expected"):
                from crate.observability.sentry import capture_task_failure

                capture_task_failure(
                    task_type=task_type,
                    task_id=task_id,
                    queue=get_queue_for_task(task_type),
                    error=error,
                    retry_count=int(task.get("retry_count") or 0),
                    max_retries=int(task.get("max_retries") or 0),
                )
            _try_fan_in_parent(task, task_type, task_id)
            try:
                from crate.metrics import record as _record

                _record(
                    "worker.task.duration",
                    _time.monotonic() - _task_start,
                    {
                        "type": task_type,
                        "status": "failed",
                        "queue": get_queue_for_task(task_type),
                    },
                )
            except Exception:
                log.debug("Metrics recording failed", exc_info=True)
            try:
                from crate.db.events import _publish_to_redis

                _publish_to_redis(
                    task_id,
                    "task_done",
                    {
                        "type": "task_done",
                        "status": "failed",
                        "task_type": task_type,
                        "error": error[:200],
                    },
                    "",
                )
            except Exception:
                log.debug("Task event publish failed", exc_info=True)
        else:
            update_task(task_id, status="completed", result=result or {})
            log.info("Task %s (%s) completed", task_id, task_type)
            try:
                from crate.metrics import record as _record

                _record(
                    "worker.task.duration",
                    _time.monotonic() - _task_start,
                    {
                        "type": task_type,
                        "status": "completed",
                        "queue": get_queue_for_task(task_type),
                    },
                )
            except Exception:
                log.debug("Metrics recording failed", exc_info=True)
            try:
                from crate.db.events import _publish_to_redis

                _publish_to_redis(
                    task_id,
                    "task_done",
                    {
                        "type": "task_done",
                        "status": "completed",
                        "task_type": task_type,
                        "result": result or {},
                    },
                    "",
                )
            except Exception:
                log.debug("Task event publish failed", exc_info=True)

            _try_fan_in_parent(task, task_type, task_id)

    except Exception as e:
        from crate.observability.sentry import capture_task_exception

        capture_task_exception(
            e,
            task_type=task_type,
            task_id=task_id,
            queue=get_queue_for_task(task_type),
            retry_count=int(task.get("retry_count") or 0),
            max_retries=int(task.get("max_retries") or 0),
        )
        log.warning("Task %s (%s) failed", task_id, task_type, exc_info=True)
        try:
            from crate.metrics import record as _record

            _record(
                "worker.task.duration",
                _time.monotonic() - _task_start,
                {
                    "type": task_type,
                    "status": "failed",
                    "queue": get_queue_for_task(task_type),
                },
            )
        except Exception:
            log.debug("Metrics recording failed", exc_info=True)
        try:
            terminal_status = fail_or_retry_task(task_id, str(e)[:500])
            if terminal_status == "failed":
                _try_fan_in_parent(task, task_type, task_id)
        except Exception:
            log.error("Could not mark task %s as failed", task_id)
        try:
            from crate.db.events import _publish_to_redis

            _publish_to_redis(
                task_id,
                "task_done",
                {
                    "type": "task_done",
                    "status": "failed",
                    "task_type": task_type,
                    "error": str(e)[:200],
                },
                "",
            )
        except Exception:
            log.debug("Task event publish failed", exc_info=True)
        raise  # let dramatiq handle retry logic

    except AIConcurrencyDeferred as deferred:
        # Nothing was transmitted: the provider connection had no free slot.
        _requeue_for_ai_capacity(task_type, task_id, deferred.attempt)

    except BaseException as e:
        if e.__class__.__name__ != "TimeLimitExceeded":
            raise
        from crate.observability.sentry import capture_task_exception

        capture_task_exception(
            e,
            task_type=task_type,
            task_id=task_id,
            queue=get_queue_for_task(task_type),
            retry_count=int(task.get("retry_count") or 0),
            max_retries=int(task.get("max_retries") or 0),
        )
        log.warning(
            "Task %s (%s) exceeded time limit", task_id, task_type, exc_info=True
        )
        try:
            from crate.metrics import record as _record

            _record(
                "worker.task.duration",
                _time.monotonic() - _task_start,
                {
                    "type": task_type,
                    "status": "timeout",
                    "queue": get_queue_for_task(task_type),
                },
            )
        except Exception:
            log.debug("Metrics recording failed", exc_info=True)
        try:
            terminal_status = fail_or_retry_task(
                task_id, f"Task exceeded time limit: {task_type}"
            )
            if terminal_status == "failed":
                _try_fan_in_parent(task, task_type, task_id)
        except Exception:
            log.error("Could not mark timed-out task %s as failed", task_id)
        try:
            from crate.db.events import _publish_to_redis

            _publish_to_redis(
                task_id,
                "task_done",
                {
                    "type": "task_done",
                    "status": "failed",
                    "task_type": task_type,
                    "error": "time limit exceeded",
                },
                "",
            )
        except Exception:
            log.debug("Task event publish failed", exc_info=True)
        raise

    finally:
        hb_stop.set()
        hb_thread.join(timeout=2)
        if is_db_heavy:
            _release_db_heavy_lock(task_id)
        if is_download:
            _release_download_slot(task_id)
        _check_memory()


def _try_fan_in_parent(task: dict, task_type: str, task_id: str) -> None:
    parent_id = task.get("parent_task_id")
    if not parent_id:
        return
    try:
        from crate.worker_handlers.analysis import _try_complete_parent

        _try_complete_parent(parent_id, task_type)
    except Exception:
        log.warning(
            "Fan-in check failed for parent %s after child %s",
            parent_id,
            task_id,
            exc_info=True,
        )


# ── Dynamic actor registration ────────────────────────────────────
# Creates one dramatiq.actor per task type from TASK_POOL_CONFIG.

_actors: dict[str, dramatiq.Actor] = {}


def _make_actor_fn(task_type: str):
    """Create a closure that calls _execute_task for a specific task type."""

    def actor_fn(task_id: str, ai_requeues: int = 0):
        from crate.observability.sentry import task_scope

        with task_scope(task_type, task_id, get_queue_for_task(task_type)):
            _execute_task(task_type, task_id, ai_requeues=ai_requeues)

    actor_fn.__name__ = task_type
    actor_fn.__qualname__ = task_type
    return actor_fn


def _register_actors():
    """Register all task types as dramatiq actors."""
    for task_type, config in TASK_POOL_CONFIG.items():
        fn = _make_actor_fn(task_type)
        dramatiq_actor = cast(Any, dramatiq.actor)
        actor = dramatiq_actor(
            fn,
            actor_name=task_type,
            queue_name=config.queue,
            priority=config.priority,
            max_retries=config.max_retries,
            time_limit=config.time_limit_seconds * 1000,
            min_backoff=5_000,
            max_backoff=60_000,
        )
        _actors[task_type] = actor


_register_actors()


@dramatiq.actor(
    actor_name="scrobble_play_event_actor",
    queue_name="fast",
    max_retries=2,
    time_limit=120_000,
    min_backoff=5_000,
    max_backoff=60_000,
)
def scrobble_play_event_actor(event_id: int):
    from crate.scrobble import dispatch_scrobble_play_event

    dispatch_scrobble_play_event(event_id)


def get_actor(task_type: str) -> dramatiq.Actor | None:
    """Get the dramatiq actor for a task type."""
    return _actors.get(task_type)


def dispatch_to_dramatiq(task_type: str, task_id: str):
    """Send a task to Dramatiq for execution."""
    actor = _actors.get(task_type)
    if actor:
        actor.send(task_id)
    else:
        log.warning("No dramatiq actor for task type: %s (task %s)", task_type, task_id)


def enqueued_task_ids(tasks: list[dict[str, str]]) -> set[str] | None:
    """Ids of ``tasks`` that still have a message in the Redis broker.

    Looks at each task's queue and its delay queue (``<queue>.DQ``). A message
    stays in the ``.msgs`` hash from enqueue until ack, so this covers queued,
    delayed and fetched-but-unacked messages. Returns ``None`` when the broker
    cannot be read.
    """
    wanted = {str(task["id"]) for task in tasks}
    if not wanted:
        return set()
    try:
        broker = dramatiq.get_broker()
        client = broker.client  # type: ignore[attr-defined]
        namespace = getattr(broker, "namespace", "dramatiq")
        queues = {get_queue_for_task(str(task["type"])) for task in tasks}
        found: set[str] = set()
        for queue in queues:
            for name in (queue, f"{queue}.DQ"):
                for raw in client.hvals(f"{namespace}:{name}.msgs"):
                    try:
                        args = json.loads(raw).get("args") or []
                    except (TypeError, ValueError):
                        continue
                    if args and str(args[0]) in wanted:
                        found.add(str(args[0]))
        return found
    except Exception:
        log.debug("Could not read enqueued task ids from the broker", exc_info=True)
        return None


def get_queue_for_task(task_type: str) -> str:
    """Get the queue name for a task type."""
    config = TASK_POOL_CONFIG.get(task_type)
    return config.queue if config else "default"


def get_priority_for_task(task_type: str) -> int:
    """Get the default priority for a task type."""
    config = TASK_POOL_CONFIG.get(task_type)
    return config.priority if config else 2
