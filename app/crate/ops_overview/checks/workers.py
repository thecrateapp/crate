from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import (
    Problem,
    SubsystemResult,
    age_seconds,
    format_age,
    format_number,
    health_usable,
)
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "workers", "Workers and queues", "/tasks"
HEARTBEAT_MAX_SECONDS = 180
OLDEST_PENDING_MAX_SECONDS = 30 * 60
FAILED_1H_MAX = 10


def _breach(health: dict | None, name: str) -> dict | None:
    for breach in (health or {}).get("breaches") or []:
        if breach.get("name") == name:
            return breach
    return None


def check(signals: Signals, now: datetime) -> SubsystemResult:
    live = signals.worker_live
    problems: list[Problem] = []

    def add(key: str, severity: str, title: str, detail: str) -> None:
        problems.append(Problem(f"workers:{key}", ID, severity, title, detail, HREF))  # type: ignore[arg-type]

    age = age_seconds(live.get("updated_at"), now) if live else None
    if age is None or age > HEARTBEAT_MAX_SECONDS:
        title = (
            f"Worker has not reported for {format_age(age)}"
            if age is not None
            else "Worker has not reported"
        )
        add("heartbeat", "critical", title, "Background work is not running.")

    breach = (
        _breach(signals.health, "Worker queue depth")
        if health_usable(signals.health, now)
        else None
    )
    if breach:
        # A missing number drops its phrase; "None" never reaches the copy.
        depth, threshold = breach.get("value"), breach.get("threshold")
        add(
            "queue_depth",
            "warning",
            f"{format_number(depth)} tasks waiting"
            if depth is not None
            else "Task queue above its threshold",
            f"Above the threshold of {format_number(threshold)}."
            if threshold is not None
            else "Tasks are waiting longer than usual.",
        )

    oldest = ((live or {}).get("queue_breakdown") or {}).get("oldest_pending") or {}
    for pool, entry in oldest.items():
        waited = age_seconds((entry or {}).get("created_at"), now)
        if waited is not None and waited > OLDEST_PENDING_MAX_SECONDS:
            add(
                f"oldest_pending:{pool}",
                "warning",
                f"Oldest {pool} task waiting for {format_age(waited)}",
                "Tasks in this queue are not being picked up.",
            )

    failed = signals.failed_tasks_1h
    if failed is not None and failed > FAILED_1H_MAX:
        add(
            "failed_1h",
            "warning",
            f"{failed} tasks failed in the last hour",
            "Check Tasks for the failing type.",
        )

    figure = None
    if live and age is not None and age <= HEARTBEAT_MAX_SECONDS:
        figure = f"{live.get('running_count', 0)} running · {live.get('pending_count', 0)} waiting"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
