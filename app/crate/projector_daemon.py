"""Standalone domain-event projector loop."""

from __future__ import annotations

import logging
import os
import signal
import threading
import time

from crate.db.init_db import init_db

log = logging.getLogger(__name__)


def _live_activity_sampler():
    import time as wall_clock

    from crate.db.cache_runtime import get_redis
    from crate.db.queries.live_activity import count_listening_now
    from crate.metrics import _minute_bucket
    from crate.observability.live_activity import ActivitySampler

    prometheus = os.environ.get("CRATE_PROMETHEUS_URL", "").strip()
    fetch_resources = None
    if prometheus:
        from functools import partial

        from crate.observability.prometheus_adapter import fetch_stack_resources

        fetch_resources = partial(fetch_stack_resources, prometheus)
    return ActivitySampler(
        redis=get_redis,
        minute=_minute_bucket,
        now=wall_clock.time,
        count_listening=count_listening_now,
        fetch_resources=fetch_resources,
    )


def _alert_state_fetcher():
    """Reader for Prometheus alert state, or None when monitoring is not wired in."""
    prometheus = os.environ.get("CRATE_PROMETHEUS_URL", "").strip()
    if not prometheus:
        return None
    from functools import partial

    from crate.observability.prometheus_adapter import fetch_alert_state

    return partial(fetch_alert_state, prometheus)


def run_projector_loop(
    stop_event: threading.Event,
    *,
    interval_seconds: float = 5.0,
    limit: int = 200,
    home_warm_interval_seconds: float = 600.0,
    outbox_cleanup_interval_seconds: float = 3600.0,
) -> None:
    """Consume domain events and warm UI snapshots until stopped."""
    from crate.db.home_warming import warm_recent_home_discovery_snapshots
    from crate.projector import process_domain_events

    interval = max(0.5, float(interval_seconds))
    batch_limit = max(1, min(int(limit), 1000))
    home_warm_interval = max(0.0, float(home_warm_interval_seconds))
    outbox_cleanup_interval = max(60.0, float(outbox_cleanup_interval_seconds))
    last_home_warm = 0.0
    last_agent_health_warm: float | None = None
    last_outbox_cleanup: float | None = None
    live_sampler = _live_activity_sampler()
    fetch_alerts = _alert_state_fetcher()
    last_alert_publish: float | None = None
    while not stop_event.is_set():
        now = time.monotonic()
        processed: int | None = None
        if os.environ.get("CRATE_MCP_ENABLED", "false").lower() == "true" and (
            last_agent_health_warm is None or now - last_agent_health_warm >= 60
        ):
            last_agent_health_warm = now
            try:
                from crate.db.jobs.agent_diagnostic_snapshots import (
                    warm_agent_health_snapshot,
                )

                warm_agent_health_snapshot()
            except Exception:
                log.warning("Diagnostic health snapshot warm failed", exc_info=True)
        try:
            from crate.domain_event_relay import relay_domain_events

            relay_result = relay_domain_events(limit=batch_limit)
            now = time.monotonic()
            if (
                last_outbox_cleanup is None
                or now - last_outbox_cleanup >= outbox_cleanup_interval
            ):
                last_outbox_cleanup = now
                from crate.db.domain_event_outbox import cleanup_delivered_outbox

                cleaned = cleanup_delivered_outbox()
                if cleaned:
                    log.info("Pruned %d delivered domain outbox event(s)", cleaned)
            result = process_domain_events(limit=batch_limit)
            processed = int(result.get("processed", 0))
            if not relay_result.get("failed") and not result.get("failed"):
                from crate.role_readiness import progress

                progress("projector")
            if result.get("processed"):
                log.info(
                    "Processed %d domain events (ops=%d, home=%d)",
                    result.get("processed", 0),
                    result.get("ops_refreshes", 0),
                    result.get("home_refreshes", 0),
                )
            if home_warm_interval > 0:
                now = time.monotonic()
                if now - last_home_warm >= home_warm_interval:
                    last_home_warm = now
                    warmed = warm_recent_home_discovery_snapshots()
                    if warmed:
                        log.info(
                            "Warmed home discovery snapshots for %d recent user(s)",
                            warmed,
                        )
        except Exception as error:
            from crate.observability.sentry import capture_background_exception

            capture_background_exception(error, "projector.iteration")
            log.debug("Snapshot projector failed", exc_info=True)
        try:
            from crate.observability import live_activity

            live_activity.publish_if_watched(live_sampler, events=processed)
        except Exception:
            log.debug("Live stack activity publish failed", exc_info=True)
        if fetch_alerts is not None:
            from crate.observability.alert_state import (
                PUBLISH_INTERVAL_SECONDS,
                publish_alert_state,
            )

            now = time.monotonic()
            if (
                last_alert_publish is None
                or now - last_alert_publish >= PUBLISH_INTERVAL_SECONDS
            ):
                last_alert_publish = now
                try:
                    publish_alert_state(fetch_alerts)
                except Exception:
                    log.debug("Prometheus alert state publish failed", exc_info=True)
        stop_event.wait(interval)
    log.info("Projector loop stopped")


def run_projector(
    config: dict | None = None,
    *,
    interval_seconds: float = 5.0,
    limit: int = 200,
) -> None:
    """Run the projector as its own long-lived process."""
    del config
    from crate.observability import init_sentry
    from crate.observability.metrics_server import start as start_metrics

    start_metrics("projector")
    init_sentry("projector")
    init_db()

    stop_event = threading.Event()

    def handle_signal(signum, frame):
        del frame
        log.info("Received signal %d, shutting projector down...", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    log.info(
        "Projector daemon started (interval=%.1fs, limit=%d)",
        max(0.5, float(interval_seconds)),
        max(1, min(int(limit), 1000)),
    )
    run_projector_loop(
        stop_event,
        interval_seconds=interval_seconds,
        limit=limit,
    )


__all__ = ["run_projector", "run_projector_loop"]
