from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult, format_age
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "events", "Events", "/system"
OUTBOX_MAX_SECONDS = 300
LAG_WINDOW = 5


def check(signals: Signals, now: datetime) -> SubsystemResult:
    ev = signals.eventing
    if not ev:
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="No eventing data"
        )
    domain = ev.get("domain_events") or {}
    outbox = ev.get("outbox") or {}
    problems: list[Problem] = []

    def add(key: str, severity: str, title: str, detail: str) -> None:
        problems.append(Problem(f"events:{key}", ID, severity, title, detail, HREF))  # type: ignore[arg-type]

    if domain.get("redis_connected") is False:
        add(
            "redis",
            "critical",
            "Event bus disconnected",
            "Snapshots and live updates stop refreshing.",
        )
    dead = int(domain.get("dead_letter") or 0) + int(outbox.get("dead_letter") or 0)
    if dead > 0:
        add(
            "dead_letter",
            "warning",
            f"{dead} events in dead letter",
            "These events were not projected.",
        )
    oldest = outbox.get("oldest_pending_seconds")
    if oldest is not None and oldest > OUTBOX_MAX_SECONDS:
        add(
            "outbox_age",
            "warning",
            f"Outbox backlog of {format_age(oldest)}",
            "Domain events are not being relayed.",
        )
    window = signals.events_lag_history[-LAG_WINDOW:]
    if len(window) == LAG_WINDOW and all(a < b for a, b in zip(window, window[1:])):
        add(
            "lag_growing",
            "warning",
            "Event consumer falling behind",
            f"Lag grew in each of the last {LAG_WINDOW} checks.",
        )
    return SubsystemResult(
        ID, LABEL, HREF, f"{dead} dead letters", problems=tuple(problems)
    )
