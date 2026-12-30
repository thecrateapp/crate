import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, MutableMapping, Sequence
from importlib import import_module
from typing import Any

from crate.ai.queues import AI_QUEUES, lane_threads
from crate.content_queue import CONTENT_QUEUE, content_processes
from crate.db.cache_store import set_cache
from crate.db.init_db import init_db
from crate.db.ops_runtime_views import DEFAULT_QUEUE_BREAKDOWN
from crate.db.queries.tasks import get_task_activity_snapshot
from crate.db.repositories.tasks import (
    cleanup_zombie_tasks,
    redispatch_stale_pending_tasks,
)
from crate.worker_handlers import TaskHandler

log = logging.getLogger(__name__)


def _normalise_queues(value) -> list[str]:
    if isinstance(value, str):
        parts = value.replace(" ", ",").split(",")
    elif isinstance(value, (list, tuple, set)):
        parts = list(value)
    else:
        parts = []
    queues = [str(part).strip() for part in parts if str(part).strip()]
    return queues or [
        "fast",
        "heavy",
        "default",
        "maintenance",
        CONTENT_QUEUE,
        *AI_QUEUES,
    ]


# Dramatiq --worker-shutdown-timeout for every pool: on SIGTERM each pool stops
# consuming and gives in-flight tasks this long (an AI call is at most 90s).
POOL_SHUTDOWN_TIMEOUT_SECONDS = 90
# How long the siblings of a pool that died on its own get to drain before they
# are killed; a little more than their own shutdown timeout. The compose
# stop_grace_period of crate-worker covers it as well.
POOL_STOP_GRACE_SECONDS = POOL_SHUTDOWN_TIMEOUT_SECONDS + 15


def _dramatiq_commands(queues: Sequence[str], processes: int) -> list[list[str]]:
    """One single-process Dramatiq pool per general process, per content process
    and per AI lane.

    Dramatiq stops every process of a pool when one of them exits, so a process
    that recycles itself (``crate.process_recycle``) must be alone in its pool for
    the others to keep working. AI lanes wait on provider latency, so each gets a
    single process with its own thread count instead of sharing the general
    single-threaded processes. The content lane runs hour-long new-content
    processing, so it gets ``CRATE_CONTENT_WORKER_PROCESSES`` pools of its own and
    never takes the general processes that serve downloads and artwork.
    """
    base = [
        sys.executable,
        "-m",
        "dramatiq",
        "crate.actors",
        "--worker-shutdown-timeout",
        str(POOL_SHUTDOWN_TIMEOUT_SECONDS * 1000),
    ]
    general = [
        queue for queue in queues if queue not in AI_QUEUES and queue != CONTENT_QUEUE
    ]
    commands = []
    if general:
        for _ in range(max(1, processes)):
            commands.append(
                [*base, "--processes", "1", "--threads", "1", "--queues", *general]
            )
    if CONTENT_QUEUE in queues:
        for _ in range(content_processes()):
            commands.append(
                [*base, "--processes", "1", "--threads", "1", "--queues", CONTENT_QUEUE]
            )
    for lane in AI_QUEUES:
        if lane in queues:
            commands.append(
                [
                    *base,
                    "--processes",
                    "1",
                    "--threads",
                    str(lane_threads(lane)),
                    "--queues",
                    lane,
                ]
            )
    return commands


def _pool_environment(command: Sequence[str]) -> dict[str, str] | None:
    """Environment for an AI, heavy or content pool process; None keeps the
    inherited one.

    Every running task holds a handler session and a heartbeat session, so an
    AI pool with T threads needs at least 2T pooled connections.

    Dramatiq prefetches twice the thread count. A heavy pool has one thread and
    runs analyses of tens of seconds, so a prefetched message waits behind the
    running one while other processes sit idle; a heavy pool takes a message
    only when its thread is free. A content pool runs tasks of an hour or more,
    so it does the same.
    """
    queues = list(command[command.index("--queues") + 1 :])
    if "heavy" in queues or CONTENT_QUEUE in queues:
        return {**os.environ, "dramatiq_queue_prefetch": "1"}
    if not queues or any(queue not in AI_QUEUES for queue in queues):
        return None
    threads = int(command[command.index("--threads") + 1])
    configured = _env_int("CRATE_SQLALCHEMY_POOL_SIZE", 2) or 2
    return {
        **os.environ,
        "CRATE_SQLALCHEMY_POOL_SIZE": str(max(configured, 2 * threads)),
    }


def _request_pool_stop(
    processes: Sequence, stopping: threading.Event, signum: int
) -> None:
    """A requested stop: flag it first, then exactly one signal per pool.

    A Dramatiq parent drains on the first SIGTERM and kills its workers on the
    second, which would cut AI calls short and leak their provider slots.
    """
    stopping.set()
    for process in processes:
        if process.poll() is None:
            _send_stop(process, signum)


def _send_stop(process, signum: int) -> None:
    process.crate_stop_signal = signum
    process.send_signal(signum)


def _supervise_pools(
    processes: list,
    *,
    stopping: threading.Event | None = None,
    grace_seconds: float = POOL_STOP_GRACE_SECONDS,
    poll_seconds: float = 1.0,
    respawn: Callable[[int], Any] | None = None,
) -> int:
    """Run until the pools stop; return the exit code the container should use.

    On a requested stop every pool already has its one SIGTERM, so the
    supervisor only waits for all of them to drain. A pool that exits with 0 on
    its own has recycled its process after a task (``crate.process_recycle``):
    ``respawn(index)`` starts a new one in its place in ``processes`` and the
    others carry on. When a pool exits otherwise (OOM, crash) its siblings get
    one SIGTERM and ``grace_seconds`` to drain before they are killed, so the
    restart policy brings every lane back together instead of leaving a queue
    unconsumed.
    """
    stopping = stopping if stopping is not None else threading.Event()
    while not stopping.is_set():
        index, exited = next(
            ((i, p) for i, p in enumerate(processes) if p.poll() is not None),
            (-1, None),
        )
        if exited is not None and not stopping.is_set():
            if exited.returncode == 0 and respawn is not None:
                log.info("A Dramatiq pool recycled its process; starting a new one")
                processes[index] = respawn(index)
                continue
            return _stop_siblings(processes, exited, grace_seconds, poll_seconds)
        time.sleep(poll_seconds)
    _stop_unsignalled(processes)
    while any(process.poll() is None for process in processes):
        time.sleep(poll_seconds)
    return next((p.returncode for p in processes if p.returncode), 0)


def _stop_unsignalled(processes: Sequence) -> None:
    """Pass a requested stop on to a pool started while it was being handled.

    The stop handler runs on the supervisor's thread, so it has finished by now;
    a pool it already signalled is skipped, since a second SIGTERM makes Dramatiq
    kill its processes instead of letting them drain.
    """
    sent = [getattr(p, "crate_stop_signal", None) for p in processes]
    signum = next((s for s in sent if s is not None), signal.SIGTERM)
    for process, already in zip(processes, sent):
        if already is None and process.poll() is None:
            _send_stop(process, signum)


def _stop_siblings(
    processes: Sequence, exited, grace_seconds: float, poll_seconds: float
) -> int:
    siblings = [p for p in processes if p is not exited and p.poll() is None]
    for process in siblings:
        process.send_signal(signal.SIGTERM)
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline and any(p.poll() is None for p in siblings):
        time.sleep(poll_seconds)
    for process in siblings:
        if process.poll() is None:
            process.kill()
            process.wait()
    return exited.returncode


def _recover_stale_work() -> None:
    """Fail zombie tasks, then give back what they held.

    A killed task never reaches finish_invocation, so its provider slot would
    stay taken; reclaiming keeps the charged tokens (no daily refund). A Smart
    Mix profile task that failed for good leaves its backfill claim behind;
    releasing it frees the slot even while the backfill is paused.
    """
    cleanup_zombie_tasks(heartbeat_timeout_min=5, no_heartbeat_timeout_min=3)
    from crate.db.jobs.smart_mix_backfill import release_dead_smart_mix_claims
    from crate.db.repositories.ai_usage import reclaim_abandoned_invocations

    reclaimed = reclaim_abandoned_invocations()
    if reclaimed:
        log.warning("Reclaimed %d abandoned AI provider reservation(s)", reclaimed)
    released = release_dead_smart_mix_claims()
    if released:
        log.warning("Released %d dead Smart Mix backfill claim(s)", released)


# How often the service loop looks for tracks that became claimable after the Smart
# Mix campaign completed (new imports, library reanalyses).
SMART_MIX_WAKE_SECONDS = 600


def _wake_smart_mix_backfill() -> None:
    """Reopen a completed Smart Mix campaign when tracks became claimable since."""
    from crate.db.jobs.smart_mix_backfill import wake_smart_mix_backfill

    task_id = wake_smart_mix_backfill()
    if task_id:
        log.info("Reopened the completed Smart Mix campaign: coordinator %s", task_id)


def _env_int(name: str, default: int = 0) -> int:
    try:
        return int(os.environ.get(name, str(default)) or default)
    except (TypeError, ValueError):
        return default


def _configured_worker_slots(config: dict) -> int:
    """Return real Dramatiq process capacity across split worker containers."""
    primary = int(config.get("worker_processes") or 0)
    configured_queues = config.get("worker_queues")
    if configured_queues and CONTENT_QUEUE in _normalise_queues(configured_queues):
        primary += content_processes()
    split_workers = sum(
        _env_int(name)
        for name in (
            "FAST_WORKER_PROCESSES",
            "MAINTENANCE_WORKER_PROCESSES",
            "ANALYSIS_WORKER_PROCESSES",
            "PLAYBACK_WORKER_PROCESSES",
        )
    )
    return max(1, primary + split_workers)


def _is_cancelled(task_id: str) -> bool:
    from crate.worker_handlers import is_cancelled

    return is_cancelled(task_id)


def run_worker(config: dict):
    """Start Dramatiq workers + scheduler/watcher service loop."""

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    from crate.observability import init_sentry, resolve_service_name
    from crate.observability.metrics_server import start as start_metrics

    start_metrics(resolve_service_name("worker"))
    init_sentry(resolve_service_name("workers"))

    from crate.utils import init_musicbrainz

    queues = _normalise_queues(config.get("worker_queues"))
    start_service_loop = bool(config.get("worker_service_loop", True))
    start_analysis_daemons = bool(config.get("worker_analysis_daemons", True))
    start_projector = bool(config.get("worker_projector", True))

    init_db()
    init_musicbrainz()
    try:
        from crate.radio_engine import _load_radio_graphs

        _load_radio_graphs()
    except Exception:
        log.warning("Radio graph pre-warm failed", exc_info=True)

    # Runtime semaphores use TTLs and owner checks.  Do not clear them on
    # startup: another worker instance may still be doing real work.
    if "playback" in queues:
        from crate.worker_handlers.playback import prune_stream_transcode_slots

        prune_stream_transcode_slots()

    # Start scheduler + watcher + zombie cleanup in background thread
    service_stop = threading.Event()
    if start_service_loop:
        service_thread = threading.Thread(
            target=_run_service_loop,
            args=(config, service_stop),
            daemon=True,
        )
        service_thread.start()
        log.info("Service loop started (scheduler + watcher + zombie cleanup)")
    else:
        log.info("Service loop disabled for queues: %s", ",".join(queues))

    # Start background analysis daemons (independent of Dramatiq tasks)
    if start_analysis_daemons:
        from crate.analysis_daemon import analysis_daemon, bliss_daemon

        analysis_thread = threading.Thread(
            target=analysis_daemon,
            args=(config,),
            daemon=True,
            name="analysis-daemon",
        )
        bliss_thread = threading.Thread(
            target=bliss_daemon,
            args=(config,),
            daemon=True,
            name="bliss-daemon",
        )
        analysis_thread.start()
        bliss_thread.start()
        log.info("Background analysis daemons started")
    else:
        log.info(
            "Background analysis daemons disabled for queues: %s", ",".join(queues)
        )

    # Start projector daemon (domain events → snapshot warming)
    if start_projector:
        projector_thread = threading.Thread(
            target=_run_projector_loop,
            args=(service_stop,),
            daemon=True,
            name="projector",
        )
        projector_thread.start()
        log.info("Projector daemon started")
    else:
        log.info("Projector daemon disabled for queues: %s", ",".join(queues))

    # Start Dramatiq workers via CLI (each command manages its own process pool)
    commands = _dramatiq_commands(queues, int(config.get("worker_processes", 6)))

    def start_pool(index: int) -> subprocess.Popen:
        dramatiq_cmd = commands[index]
        log.info("Starting Dramatiq: %s", " ".join(dramatiq_cmd))
        return subprocess.Popen(dramatiq_cmd, env=_pool_environment(dramatiq_cmd))

    procs = [start_pool(index) for index in range(len(commands))]

    stopping = threading.Event()

    def handle_signal(signum, frame):
        log.info("Received signal %d, shutting down...", signum)
        service_stop.set()
        _request_pool_stop(procs, stopping, signum)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    exit_code = _supervise_pools(procs, stopping=stopping, respawn=start_pool)
    service_stop.set()
    log.info("Dramatiq exited with code %d", exit_code)
    sys.exit(exit_code)


def _run_projector_loop(stop_event: threading.Event):
    """Dedicated thread: consume domain events from Redis Stream and warm snapshots."""
    from crate.projector_daemon import run_projector_loop

    run_projector_loop(stop_event, interval_seconds=5, limit=200)


def _cleanup_federation_imports(config: dict) -> int:
    import shutil
    from pathlib import Path, PurePosixPath

    from crate.db.jobs.federation_imports import expire_stale_imports

    library_path = Path(str(config.get("library_path") or "")).resolve()
    if not config.get("library_path"):
        return 0
    removed = 0
    for item in expire_stale_imports():
        raw = str(item.get("staging_relative_path") or "")
        relative = PurePosixPath(raw)
        if (
            relative.is_absolute()
            or len(relative.parts) < 3
            or relative.parts[:2] != (".imports", "federation")
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            continue
        target = (library_path / Path(*relative.parts)).resolve()
        if library_path not in target.parents:
            continue
        if target.exists():
            shutil.rmtree(target)
            removed += 1
    return removed


def _run_periodic_cleanup(config: dict | None = None) -> None:
    from crate.db.events import cleanup_old_events, cleanup_old_tasks
    from crate.db.repositories.auth import (
        cleanup_ended_jam_rooms,
        cleanup_expired_sessions,
    )
    from crate.db.repositories.recommendations import (
        delete_expired_recommendation_exposures,
    )
    from crate.db.worker_logs import cleanup_old_logs

    from crate.db.repositories.show_extraction_jobs import cleanup_expired_show_sources

    cleanup_expired_show_sources()
    cleanup_old_events(max_age_hours=48)
    cleanup_old_tasks(max_age_days=7)
    cleanup_expired_sessions(max_age_days=3, stale_age_days=30)
    cleanup_ended_jam_rooms(max_age_days=30)
    delete_expired_recommendation_exposures()
    cleanup_old_logs(max_age_days=7)
    if config:
        _cleanup_federation_imports(config)


def _refresh_analysis_runtime_state() -> None:
    """Publish analysis coverage and latest successful outputs off the HTTP path."""
    from crate.analysis_daemon import get_analysis_status
    from crate.db.ops_runtime import set_ops_runtime_state
    from crate.db.queries.management import (
        get_last_analyzed_track,
        get_last_bliss_track,
        get_last_fingerprinted_track,
    )

    status = get_analysis_status()
    set_ops_runtime_state(
        "analysis_status",
        {
            **status,
            "last_analyzed": get_last_analyzed_track(),
            "last_bliss": get_last_bliss_track(),
            "last_fingerprinted": get_last_fingerprinted_track(),
        },
    )


def _prune_metric_history():
    try:
        from crate.metrics import prune_history

        deleted = prune_history()
        if deleted:
            log.debug("Pruned %d expired metric minutes", deleted)
    except Exception:
        log.warning("Metric minute retention failed", exc_info=True)


def _run_service_loop(config: dict, stop_event: threading.Event):
    """Background thread: scheduler checks, watcher, zombie cleanup, import queue."""
    import time as _time

    # Start filesystem watcher
    watcher = None
    try:
        from crate.library_sync import LibrarySync
        from crate.library_watcher import LibraryWatcher

        sync = LibrarySync(config)
        watcher = LibraryWatcher(config, sync)
        watcher.start()
        log.info("Filesystem watcher started")
    except Exception:
        log.warning("Library watcher failed to start", exc_info=True)

    last_schedule_check = 0
    last_zombie_check = 0
    last_pending_redispatch = 0
    last_import_check = 0
    last_cleanup = 0
    last_status_update = 0
    last_analysis_status_update = 0
    last_health_update = 0
    last_overview_update = 0.0
    last_overview_slow = 0.0
    last_metrics_flush = 0
    last_metrics_prune = 0
    metrics_prune_thread = None
    last_shadow_backfill = 0
    last_media_worker_bridge = 0
    last_jam_auto_dj = 0
    last_governor_sample = 0
    last_smart_mix_wake = 0

    while not stop_event.is_set():
        now = _time.time()

        # Detached Auto DJ rooms are driven by the worker, so playback keeps
        # advancing even when the host has disconnected.
        if now - last_jam_auto_dj > 3:
            last_jam_auto_dj = now
            try:
                from crate.jam_auto_dj import run_auto_dj_once

                run_auto_dj_once()
            except Exception:
                log.debug("Detached Jam Auto DJ tick failed", exc_info=True)

        # Scheduled tasks every 60s
        if now - last_schedule_check > 60:
            last_schedule_check = now
            try:
                from crate.scheduler import check_and_create_scheduled_tasks

                check_and_create_scheduled_tasks()
            except Exception:
                log.debug("Schedule check failed", exc_info=True)

        # Import queue scan every 60s
        if now - last_import_check > 60:
            last_import_check = now
            try:
                from crate.importer import ImportQueue
                from crate.config import load_config
                from crate.db.import_queue_mutations import (
                    release_orphaned_import_claims,
                )

                release_orphaned_import_claims()
                queue = ImportQueue(load_config())
                count = len(queue.refresh_pending_state())
                set_cache("imports_pending", {"count": count})
            except Exception:
                pass

        # A completed Smart Mix campaign reopens when tracks became claimable since
        if now - last_smart_mix_wake > SMART_MIX_WAKE_SECONDS:
            last_smart_mix_wake = now
            try:
                _wake_smart_mix_backfill()
            except Exception:
                log.debug("Smart Mix backfill wake-up failed", exc_info=True)

        # Zombie task cleanup and AI slot reclamation every 30s
        if now - last_zombie_check > 30:
            last_zombie_check = now
            try:
                _recover_stale_work()
            except Exception:
                log.debug("Zombie cleanup failed", exc_info=True)

        # Redispatch old pending DB tasks every minute.  The DB row is the
        # durable source of truth; this heals lost Dramatiq messages after
        # Redis restarts or post-commit dispatch failures.
        if now - last_pending_redispatch > 60:
            last_pending_redispatch = now
            try:
                from crate.actors import enqueued_task_ids

                redispatch_stale_pending_tasks(
                    age_seconds=300, limit=100, already_enqueued=enqueued_task_ids
                )
            except Exception:
                log.debug("Pending task redispatch failed", exc_info=True)

        # Worker status cache + queue depth metrics every 15s
        if now - last_status_update > 15:
            last_status_update = now
            try:
                from crate.db.ops_runtime import set_ops_runtime_state

                activity = get_task_activity_snapshot(
                    running_limit=100, pending_limit=100, recent_limit=10
                )
                running = activity["running_tasks"]
                pending = activity["pending_tasks"]
                recent = activity["recent_tasks"]
                max_workers = _configured_worker_slots(config)
                scan_running = next(
                    (task for task in running if task.get("type") == "scan"), None
                )
                worker_live = {
                    "engine": "dramatiq",
                    "running_count": int(activity["running_count"]),
                    "pending_count": int(activity["pending_count"]),
                    "running_tasks": [
                        {
                            "id": task["id"],
                            "type": task["type"],
                            "status": task["status"],
                            "pool": task.get("pool", "default"),
                            "progress": task.get("progress", ""),
                            "created_at": task.get("created_at"),
                            "started_at": task.get("started_at"),
                            "updated_at": task.get("updated_at"),
                        }
                        for task in running
                    ],
                    "pending_tasks": [
                        {
                            "id": task["id"],
                            "type": task["type"],
                            "status": task["status"],
                            "pool": task.get("pool", "default"),
                            "progress": task.get("progress", ""),
                            "created_at": task.get("created_at"),
                            "started_at": task.get("started_at"),
                            "updated_at": task.get("updated_at"),
                        }
                        for task in pending[:12]
                    ],
                    "recent_tasks": [
                        {
                            "id": task["id"],
                            "type": task["type"],
                            "status": task["status"],
                            "updated_at": task.get("updated_at"),
                        }
                        for task in recent
                    ],
                    "worker_slots": {
                        "max": max_workers,
                        "active": int(activity["running_count"]),
                    },
                    "queue_breakdown": activity.get("queue_breakdown")
                    or DEFAULT_QUEUE_BREAKDOWN,
                    "db_heavy_gate": activity.get("db_heavy_gate")
                    or {
                        "active": 0,
                        "pending": 0,
                        "blocking": False,
                    },
                    "scan": {
                        "running": scan_running is not None,
                        "progress": (scan_running or {}).get("progress", {})
                        if scan_running
                        else {},
                    },
                }
                set_cache(
                    "worker_status",
                    {
                        "running": int(activity["running_count"]),
                        "pending": int(activity["pending_count"]),
                        "engine": "dramatiq",
                    },
                    ttl=60,
                )
                set_ops_runtime_state("worker_live", worker_live)
                # Record queue depth as a metric
                try:
                    from crate.metrics import record

                    record("worker.queue.depth", int(activity["pending_count"]))
                    record("worker.queue.running", int(activity["running_count"]))
                except Exception:
                    pass
            except Exception:
                pass

        # Sample the governor in the worker process so the UI sees the same
        # runtime policy and resource limits that gate background work.
        if now - last_governor_sample > 15:
            last_governor_sample = now
            try:
                from crate.db.ops_runtime import set_ops_runtime_state
                from crate.resource_governor import build_governor_surface

                set_ops_runtime_state("resource_governor", build_governor_surface())
            except Exception:
                log.debug("Resource governor sample failed", exc_info=True)

        # Analysis coverage is expensive to compute; refresh it off the HTTP path.
        if now - last_analysis_status_update > 120:
            last_analysis_status_update = now
            try:
                _refresh_analysis_runtime_state()
            except Exception:
                log.debug("Analysis status refresh failed", exc_info=True)

        if now - last_health_update > 120:
            last_health_update = now
            try:
                from crate.alerting import evaluate_health
                from crate.db.ops_runtime import set_ops_runtime_state

                set_ops_runtime_state("health", evaluate_health().snapshot())
            except Exception:
                log.debug("Health snapshot refresh failed", exc_info=True)

        # System overview: collect -> evaluate -> store every 60s; the slow checks
        # (playback, library) and the usage pulse refresh every 5 minutes.
        if now - last_overview_update > 60:
            last_overview_update = now
            include_slow = now - last_overview_slow >= 300
            try:
                from datetime import datetime, timezone

                from crate.ops_overview.service import run_overview_evaluation

                run_overview_evaluation(
                    datetime.now(timezone.utc), include_slow=include_slow
                )
                if include_slow:
                    last_overview_slow = now
            except Exception:
                log.warning("System overview evaluation failed", exc_info=True)

        # Metrics flush every 5 minutes
        if now - last_metrics_flush > 300:
            last_metrics_flush = now
            try:
                from crate.metrics import flush_to_postgres

                flush_to_postgres()
            except Exception:
                log.debug("Metrics flush failed", exc_info=True)

        # Retention has an independent cadence and never blocks scheduler/Auto DJ.
        if now - last_metrics_prune > 60:
            last_metrics_prune = now
            if metrics_prune_thread is None or not metrics_prune_thread.is_alive():
                try:
                    metrics_prune_thread = threading.Thread(
                        target=_prune_metric_history,
                        name="crate-metric-retention",
                        daemon=True,
                    )
                    metrics_prune_thread.start()
                except RuntimeError:
                    metrics_prune_thread = None
                    log.warning(
                        "Metric retention thread could not start", exc_info=True
                    )

        # Media-worker Redis events → task progress/events every 2s.
        if now - last_media_worker_bridge > 2:
            last_media_worker_bridge = now
            try:
                from crate.media_worker_progress import bridge_media_worker_task_events

                bridge_media_worker_task_events(
                    limit=200, block_ms=0, consumer_name="service-loop"
                )
            except Exception:
                log.debug("Media-worker event bridge failed", exc_info=True)

        # Incrementally backfill shadow pipeline read models every 30s
        if now - last_shadow_backfill > 30:
            last_shadow_backfill = now
            try:
                from crate.db.jobs.analysis import backfill_pipeline_read_models

                result = backfill_pipeline_read_models(limit=1000)
                if any(result.values()):
                    log.info(
                        "Pipeline shadow backfill: analysis=%d bliss=%d features=%d embeddings=%d",
                        result["processing_analysis"],
                        result["processing_bliss"],
                        result["analysis_features"],
                        result["bliss_embeddings"],
                    )
            except Exception:
                log.debug("Pipeline shadow backfill failed", exc_info=True)

        # Old task/event/log cleanup every hour
        if now - last_cleanup > 3600:
            last_cleanup = now
            try:
                _run_periodic_cleanup(config)
            except Exception:
                log.debug("Auto-cleanup failed")

        stop_event.wait(2)

    # Shutdown watcher
    if watcher:
        try:
            watcher.stop()
        except Exception:
            pass
    log.info("Service loop stopped")


_HANDLER_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "crate.worker_handlers.product_kpis",
        "PRODUCT_KPI_TASK_HANDLERS",
        ("compute_product_kpis",),
    ),
    (
        "crate.worker_handlers.observability_summary",
        "OBSERVABILITY_SUMMARY_TASK_HANDLERS",
        ("compute_observability_summary",),
    ),
    (
        "crate.worker_handlers.recommendation_skips",
        "RECOMMENDATION_SKIP_TASK_HANDLERS",
        ("compute_recommendation_skips",),
    ),
    (
        "crate.worker_handlers.error_inbox",
        "ERROR_INBOX_TASK_HANDLERS",
        (
            "sync_error_issues",
            "update_error_issue_status",
            "test_error_tracking_connection",
            "triage_error_issue",
            "investigate_error_issue",
            "evaluate_error_triage",
        ),
    ),
    (
        "crate.worker_handlers.error_fixes",
        "ERROR_FIX_TASK_HANDLERS",
        (
            "dispatch_error_fix",
            "track_error_fixes",
            "merge_error_fix",
            "discard_error_fix",
        ),
    ),
    (
        "crate.worker_handlers.ai_configuration",
        "AI_CONFIGURATION_TASK_HANDLERS",
        ("ai_catalog_refresh", "ai_profile_test"),
    ),
    (
        "crate.worker_handlers.smart_mix_refinement",
        "SMART_MIX_REFINEMENT_TASK_HANDLERS",
        ("smart_mix_refine_transition", "cleanup_smart_mix_refinements"),
    ),
    (
        "crate.worker_handlers.backups",
        "BACKUP_TASK_HANDLERS",
        (
            "backup_dump",
            "backup_local_retention",
            "backup_test_destination",
            "backup_probe_destination",
            "backup_offsite",
            "backup_verify",
            "backup_restore_drill",
            "backup_policies_tick",
            "backup_alerts",
        ),
    ),
    (
        "crate.worker_handlers.smart_mix_stems",
        "SMART_MIX_STEMS_TASK_HANDLERS",
        ("analyze_playlist_stems",),
    ),
    (
        "crate.worker_handlers.entities",
        "ENTITY_TASK_HANDLERS",
        (
            "generate_entity_description",
            "refine_entity",
            "infer_entity_artist",
            "sweep_entity_artists",
            "import_entity_seed",
        ),
    ),
    (
        "crate.worker_handlers.ai_proposals",
        "AI_PROPOSAL_TASK_HANDLERS",
        (
            "propose_genre_eq",
            "generate_playlist_description",
            "propose_genre_taxonomy_node",
            "refine_music_path",
            "analyze_artist_hero_candidate",
            "infer_artist_facets",
        ),
    ),
    (
        "crate.worker_handlers.acquisition",
        "ACQUISITION_TASK_HANDLERS",
        (
            "tidal_download",
            "check_new_releases",
            "promote_due_releases",
            "soulseek_download",
            "cleanup_incomplete_downloads",
            "library_upload",
            "import_queue_item",
            "import_queue_all",
            "import_queue_remove",
            "remux_m4a_dash",
        ),
    ),
    (
        "crate.worker_handlers.soulseek_discography",
        "SOULSEEK_DISCOGRAPHY_TASK_HANDLERS",
        ("soulseek_discography",),
    ),
    (
        "crate.worker_handlers.federation",
        "FEDERATION_TASK_HANDLERS",
        (
            "federation_sync_catalog",
            "federation_health_poll",
            "federation_import_album",
            "federation_directory_refresh",
            "federation_build_catalog_summaries",
            "federation_build_catalog_snapshots",
            "federation_build_catalog_digests",
            "federation_fetch_peer_summaries",
        ),
    ),
    (
        "crate.worker_handlers.catalog_facets",
        "CATALOG_FACETS_TASK_HANDLERS",
        (
            "sync_catalog_artist_facets",
            "refresh_catalog_facets",
        ),
    ),
    (
        "crate.worker_handlers.catalog_registry",
        "CATALOG_REGISTRY_TASK_HANDLERS",
        ("sync_catalog_registry",),
    ),
    (
        "crate.worker_handlers.global_catalog",
        "GLOBAL_CATALOG_TASK_HANDLERS",
        (
            "global_catalog_reconcile_incremental",
            "global_catalog_reconcile_full",
        ),
    ),
    (
        "crate.worker_handlers.analysis",
        "ANALYSIS_TASK_HANDLERS",
        (
            "compute_analytics",
            "refresh_user_listening_stats",
            "refresh_dirty_listening_stats",
            "rebuild_instance_listening_days",
            "backfill_instance_listening_rollups",
            "refresh_home_discovery_snapshot",
            "refresh_user_stats_dashboard_snapshot",
            "refresh_instance_stats_dashboard_snapshot",
            "refresh_collection_insights",
            "index_genres",
            "infer_genre_taxonomy",
            "rebuild_genre_taxonomy_proposals",
            "enrich_genre_descriptions",
            "sync_musicbrainz_genre_graph",
            "cleanup_invalid_genre_taxonomy",
            "compute_popularity",
            "compute_smart_mix_profile",
            "backfill_smart_mix_profiles",
            "refresh_smart_mix_coverage",
            "backfill_track_audio_fingerprints",
            "analyze_tracks",
            "analyze_all",
            "analyze_album_full",
            "compute_bliss",
        ),
    ),
    (
        "crate.worker_handlers.artwork",
        "ARTWORK_TASK_HANDLERS",
        (
            "materialize_artwork_variants",
            "compose_artist_hero",
            "preview_artist_hero",
            "recompose_artist_hero",
            "derive_artist_hero",
            "backfill_artist_heroes",
            "migrate_artist_heroes",
            "migrate_artist_hero",
            "rollback_artist_hero",
            "backfill_artwork_variants",
            "cleanup_artwork_variants",
            "repair_artwork_variants",
            "resolve_external_artist_artwork",
            "fetch_cover",
            "fetch_album_cover",
            "fetch_artist_covers",
            "fetch_artwork_all",
            "batch_covers",
            "scan_missing_covers",
            "apply_cover",
            "assign_artist_artwork_slot",
            "delete_artist_artwork_asset",
            "delete_artist_hero_composition",
            "import_artist_artwork_asset",
            "upload_image",
        ),
    ),
    (
        "crate.worker_handlers.enrichment",
        "ENRICHMENT_TASK_HANDLERS",
        (
            "enrich_artist",
            "enrich_artists",
            "sync_lyrics",
            "reset_enrichment",
            "enrich_mbids",
            "rematch_album_mbids",
            "process_new_content",
            "compute_completeness",
            "refresh_probable_setlist",
            "refresh_show_probable_setlists",
            "normalize_artist_bios",
            "research_artist_bio",
        ),
    ),
    (
        "crate.worker_handlers.jam",
        "JAM_TASK_HANDLERS",
        ("prime_jam_auto_dj",),
    ),
    (
        "crate.worker_handlers.integrations",
        "INTEGRATION_TASK_HANDLERS",
        (
            "sync_shows",
            "backfill_similarities",
        ),
    ),
    (
        "crate.worker_handlers.bandcamp",
        "BANDCAMP_TASK_HANDLERS",
        (
            "bandcamp_connect_credentials",
            "bandcamp_sync_collection",
            "bandcamp_discover_refresh",
            "bandcamp_import_purchase",
            "bandcamp_radar_refresh",
            "bandcamp_backfill_entity_urls",
            "bandcamp_withdraw_contribution",
            "bandcamp_cleanup_user_contributions",
        ),
    ),
    (
        "crate.worker_handlers.contributions",
        "CONTRIBUTION_TASK_HANDLERS",
        (
            "library_withdraw_contribution",
            "library_cleanup_user_contributions",
        ),
    ),
    (
        "crate.worker_handlers.library",
        "LIBRARY_TASK_HANDLERS",
        (
            "scan",
            "fix_issues",
            "batch_retag",
            "library_sync",
        ),
    ),
    (
        "crate.worker_handlers.quality",
        "QUALITY_TASK_HANDLERS",
        ("quality_check",),
    ),
    (
        "crate.worker_handlers.show_imports",
        "SHOW_IMPORT_TASK_HANDLERS",
        ("show_extract",),
    ),
    (
        "crate.worker_handlers.agent_library",
        "AGENT_LIBRARY_TASK_HANDLERS",
        ("agent_maintenance", "agent_tidal_download", "agent_control"),
    ),
    (
        "crate.worker_handlers.management",
        "MANAGEMENT_TASK_HANDLERS",
        (
            "prepare_library_repairs",
            "health_check",
            "repair",
            "repair_duplicate_tracks",
            "library_pipeline",
            "delete_artist",
            "delete_album",
            "library_track_quarantine",
            "library_track_restore",
            "library_track_hard_delete",
            "library_quarantined_track_hard_delete",
            "library_quarantined_tracks_hard_delete_all",
            "library_track_move",
            "library_album_move_to_artist",
            "library_album_merge",
            "library_album_split",
            "library_artist_merge",
            "move_artist",
            "wipe_library",
            "rebuild_library",
            "match_apply",
            "update_artist_metadata",
            "update_album_tags",
            "update_track_tags",
            "resolve_duplicates",
            "generate_system_playlist",
            "refresh_system_smart_playlists",
            "persist_playlist_cover",
            "draft_i18n_translation",
            "write_portable_metadata",
            "rehydrate_portable_metadata",
            "export_rich_metadata",
        ),
    ),
    (
        "crate.worker_handlers.migration",
        "MIGRATION_TASK_HANDLERS",
        (
            "migrate_storage_v2",
            "fix_artist",
            "verify_storage_v2",
        ),
    ),
    (
        "crate.worker_handlers.playback",
        "PLAYBACK_TASK_HANDLERS",
        (
            "prepare_stream_variant",
            "warmup_stream_variants",
            "cleanup_stream_variants",
        ),
    ),
    (
        "crate.worker_handlers.crate_download",
        "CRATE_DOWNLOAD_TASK_HANDLERS",
        ("crate_download",),
    ),
    (
        "crate.worker_handlers.user_data_export",
        "USER_DATA_EXPORT_TASK_HANDLERS",
        ("export_user_data", "cleanup_user_data_exports"),
    ),
    (
        "crate.worker_handlers.cast_spectrum",
        "CAST_SPECTRUM_TASK_HANDLERS",
        ("generate_cast_spectrum",),
    ),
)


class LazyTaskHandlers(MutableMapping[str, TaskHandler]):
    """Mapping-compatible task registry that imports handler modules on demand."""

    def __init__(self, groups: tuple[tuple[str, str, tuple[str, ...]], ...]) -> None:
        task_modules: dict[str, tuple[str, str]] = {}
        for module_name, attr_name, task_types in groups:
            for task_type in task_types:
                if task_type in task_modules:
                    raise AssertionError(
                        f"Duplicate task_type in handlers: {task_type}"
                    )
                task_modules[task_type] = (module_name, attr_name)
        self._task_modules = task_modules
        self._loaded_groups: dict[tuple[str, str], dict[str, TaskHandler]] = {}
        self._overrides: dict[str, TaskHandler] = {}

    def _load_group(self, module_name: str, attr_name: str) -> dict[str, TaskHandler]:
        key = (module_name, attr_name)
        if key not in self._loaded_groups:
            module = import_module(module_name)
            handlers = getattr(module, attr_name)
            self._loaded_groups[key] = dict(handlers)
        return self._loaded_groups[key]

    def __getitem__(self, task_type: str) -> TaskHandler:
        if task_type in self._overrides:
            return self._overrides[task_type]
        module_name, attr_name = self._task_modules[task_type]
        return self._load_group(module_name, attr_name)[task_type]

    def __setitem__(self, task_type: str, handler: TaskHandler) -> None:
        self._overrides[task_type] = handler

    def __delitem__(self, task_type: str) -> None:
        if task_type in self._overrides:
            del self._overrides[task_type]
            return
        raise KeyError(task_type)

    def __iter__(self) -> Iterator[str]:
        return iter({*self._task_modules, *self._overrides})

    def __len__(self) -> int:
        return len({*self._task_modules, *self._overrides})


TASK_HANDLERS: MutableMapping[str, TaskHandler] = LazyTaskHandlers(_HANDLER_GROUPS)
