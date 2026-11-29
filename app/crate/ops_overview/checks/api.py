from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import (
    Problem,
    SubsystemResult,
    format_number,
    health_usable,
)
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "api", "API", "/system"


def check(signals: Signals, now: datetime) -> SubsystemResult:
    health = signals.health
    if not health_usable(health, now):
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="Health data unavailable"
        )
    problems: list[Problem] = []
    for breach in health.get("breaches") or []:
        name = breach.get("name")
        # A missing number drops its phrase; "None" never reaches the copy.
        value = breach.get("value")
        threshold = breach.get("threshold")
        if name == "API error rate":
            problems.append(
                Problem(
                    "api:error_rate",
                    ID,
                    "critical",
                    f"API error rate at {format_number(value)} %"
                    if value is not None
                    else "API error rate above its threshold",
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
                    f"API max latency {format_number(value)} ms"
                    if value is not None
                    else "API max latency above its threshold",
                    f"Above the threshold of {format_number(threshold)} ms."
                    if threshold is not None
                    else "Requests are slow.",
                    HREF,
                )
            )
    figure = f"{len(problems)} breaches" if problems else "Within thresholds"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
