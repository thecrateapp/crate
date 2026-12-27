"""Copies Prometheus alert state into ops_runtime_state for the admin overview.

Runs in the projector, the one process that reaches Prometheus. The worker's
overview evaluation reads the stored state, so it needs no network path to
Prometheus and no credentials.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from crate.db.ops_runtime import set_ops_runtime_state
from crate.observability.prometheus_adapter import PrometheusUnavailableError

log = logging.getLogger(__name__)

STATE_KEY = "prometheus_alerts"
PUBLISH_INTERVAL_SECONDS = 30.0


def publish_alert_state(
    fetch: Callable[[], dict[str, Any]],
    *,
    write: Callable[[str, dict[str, Any]], None] = set_ops_runtime_state,
) -> bool:
    """Store the current alert state; an unreachable Prometheus is stored as such.

    Returns True when Prometheus answered. A failed read must not leave the previous
    "nothing is firing" in place, so it overwrites it with `available: False`.
    """
    try:
        state = fetch()
    except PrometheusUnavailableError:
        log.debug("Prometheus alert state unavailable", exc_info=True)
        write(STATE_KEY, {"available": False})
        return False
    write(STATE_KEY, {"available": True, **state})
    return True


__all__ = ["PUBLISH_INTERVAL_SECONDS", "STATE_KEY", "publish_alert_state"]
