from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult, format_number, is_stale
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "api", "API", "/system"
HEALTH_CADENCE_SECONDS = 120


def health_usable(health: dict | None, now: datetime) -> bool:
    if not health:
        return False
    if health.get("availability") in ("unavailable", "stale"):
        return False
    return not is_stale(health.get("updated_at"), HEALTH_CADENCE_SECONDS, now)


def check(signals: Signals, now: datetime) -> SubsystemResult:
    health = signals.health
    if not health_usable(health, now):
        return SubsystemResult(ID, LABEL, HREF, None, no_signal_reason="Health data unavailable")
    problems: list[Problem] = []
    for breach in health.get("breaches") or []:
        name = breach.get("name")
        value = format_number(breach.get("value"))
        if name == "API error rate":
            problems.append(
                Problem(
                    "api:error_rate",
                    ID,
                    "critical",
                    f"API error rate at {value} %",
                    "Requests are failing.",
                    HREF,
                )
            )
        elif name == "API max latency":
            problems.append(
                Problem(
                    "api:latency",
                    ID,
                    "warning",
                    f"API max latency {value} ms",
                    f"Above the threshold of {format_number(breach.get('threshold'))} ms.",
                    HREF,
                )
            )
    figure = f"{len(problems)} breaches" if problems else "Within thresholds"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
