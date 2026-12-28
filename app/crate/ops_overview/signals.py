"""Input bundle for the overview checks. Built from real sources in the collector."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Signals:
    health: dict[str, Any] | None = None
    worker_live: dict[str, Any] | None = None
    eventing: dict[str, Any] | None = None
    stack: dict[str, Any] | None = None
    storage: dict[str, Any] | None = None
    failed_tasks_1h: int | None = None
    error_summary: dict[str, Any] | None = None
    backup_alerts: dict[str, Any] | None = None
    playback: dict[str, Any] | None = None
    analysis_status: dict[str, Any] | None = None
    issue_counts: dict[str, int] | None = None
    federation: dict[str, Any] | None = None
    key_health: dict[str, Any] | None = None
    # Alert state the projector copies from Prometheus; None when monitoring is not wired in.
    prometheus_alerts: dict[str, Any] | None = None
    imports_pending: int | None = None
    oldest_pending_import_at: datetime | None = None
    events_lag_history: tuple[int, ...] = ()
    # Services seen not running in the previous evaluation (debounces deploy recreations).
    services_down_before: frozenset[str] = frozenset()


__all__ = ["Signals"]
