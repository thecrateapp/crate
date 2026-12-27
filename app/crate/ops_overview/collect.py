"""Build the overview `Signals` and usage pulse from real sources (worker only).

Every source is isolated: a failure is logged and leaves its field `None`, so only the
subsystems that depend on it report `no_signal`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, TypeVar

from crate.db.admin_stack_surface import get_cached_stack_surface
from crate.db.health import get_issue_counts
from crate.db.ops_runtime import get_ops_runtime_state
from crate.db.ops_snapshot_eventing import build_eventing_payload
from crate.db.queries.management import count_recent_active_users, count_recent_streams
from crate.db.queries.ops_overview import (
    count_failed_tasks_since,
    count_imported_since,
    count_play_events_between,
    oldest_pending_import_at,
)
from crate.db.queries.streaming_admin import get_playback_delivery_snapshot
from crate.error_inbox.views import inbox_summary
from crate.federation.health import federation_health_snapshot
from crate.federation.key_verify import get_key_material_health
from crate.ops_overview.signals import Signals
from crate.storage_health import collect_storage_health

log = logging.getLogger(__name__)

T = TypeVar("T")

EVENTS_LAG_KEEP = 4
TYPICAL_WEEKS = 4


def _safe(name: str, fn: Callable[[], T]) -> T | None:
    try:
        return fn()
    except Exception:
        log.warning("ops overview source %s failed", name, exc_info=True)
        return None


def _state(key: str) -> dict[str, Any] | None:
    return _safe(key, lambda: get_ops_runtime_state(key))


def _imports_pending() -> int | None:
    state = _state("imports_pending")
    if not state or state.get("count") is None:
        return None
    return int(state["count"])


def _stack() -> dict[str, Any] | None:
    surface = _safe("stack", get_cached_stack_surface)
    if not surface:
        return None
    # The cached surface degrades to an empty "unavailable" payload on Docker errors;
    # that is an absence of signal, never "0/0 running".
    if (surface.get("stack") or {}).get("available") is False:
        return None
    if (surface.get("inventory") or {}).get("availability") == "unavailable":
        return None
    # A last good surface served because Docker failed is old data, not current state.
    if (surface.get("snapshot") or {}).get("stale"):
        return None
    return surface


def _events_lag_history(
    eventing: Mapping[str, Any] | None, previous: Mapping[str, Any] | None
) -> tuple[int, ...]:
    lag = ((eventing or {}).get("domain_events") or {}).get("lag")
    if lag is None:
        # A missed observation breaks the "grew in each evaluation" streak.
        return ()
    history = ((previous or {}).get("history") or {}).get("events_lag") or []
    kept = [int(v) for v in list(history)[-EVENTS_LAG_KEEP:] if v is not None]
    return (*kept, int(lag))


def collect_signals(
    now: datetime, *, include_slow: bool, previous: Mapping[str, Any] | None
) -> Signals:
    eventing = _safe("eventing", build_eventing_payload)
    return Signals(
        health=_state("health"),
        worker_live=_state("worker_live"),
        eventing=eventing,
        stack=_stack(),
        storage=_safe("storage", collect_storage_health),
        failed_tasks_1h=_safe(
            "failed_tasks", lambda: count_failed_tasks_since(now - timedelta(hours=1))
        ),
        error_summary=_safe("error_inbox", lambda: inbox_summary(now=now)),
        backup_alerts=_state("backup_alerts"),
        playback=(
            _safe("playback", lambda: get_playback_delivery_snapshot(limit=1))
            if include_slow
            else None
        ),
        analysis_status=_state("analysis_status"),
        issue_counts=_safe("issue_counts", get_issue_counts),
        federation=_safe("federation", federation_health_snapshot),
        key_health=_safe("key_health", get_key_material_health),
        prometheus_alerts=_state("prometheus_alerts"),
        imports_pending=_imports_pending(),
        oldest_pending_import_at=_safe(
            "oldest_pending_import", oldest_pending_import_at
        ),
        events_lag_history=_events_lag_history(eventing, previous),
        services_down_before=frozenset(
            str(name)
            for name in ((previous or {}).get("history") or {}).get("services_down")
            or []
        ),
    )


def _plays_typical(now: datetime) -> int | None:
    windows = []
    for k in range(1, TYPICAL_WEEKS + 1):
        end = now - timedelta(days=7 * k)
        count = _safe(
            "plays_typical",
            lambda end=end: count_play_events_between(end - timedelta(hours=24), end),
        )
        if count is None:
            return None
        windows.append(count)
    if not any(windows):
        return None
    return round(sum(windows) / len(windows))


def collect_pulse(now: datetime) -> dict[str, Any]:
    return {
        "listeners_now": _safe(
            "listeners_now", lambda: count_recent_active_users(window_minutes=5)
        ),
        "streams_now": _safe(
            "streams_now", lambda: count_recent_streams(window_minutes=3)
        ),
        "plays_24h": _safe(
            "plays_24h",
            lambda: count_play_events_between(now - timedelta(hours=24), now),
        ),
        "plays_typical": _plays_typical(now),
        "imports_24h": _safe(
            "imports_24h", lambda: count_imported_since(now - timedelta(hours=24))
        ),
        "evaluated_at": now.isoformat(),
    }


__all__ = ["collect_pulse", "collect_signals"]
