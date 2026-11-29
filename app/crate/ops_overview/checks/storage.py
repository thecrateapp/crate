from __future__ import annotations

import math
import re
from datetime import datetime

from crate.ops_overview.model import (
    Problem,
    SubsystemResult,
    format_number,
    health_usable,
)
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "storage", "Storage", "/system"
DISK_BREACH = re.compile(r"^(\w+) disk (warning|critical|emergency)$")
FILLING_DAYS = 14


def check(signals: Signals, now: datetime) -> SubsystemResult:
    if not health_usable(signals.health, now):
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="Health data unavailable"
        )
    if signals.storage is None:
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="No storage data"
        )
    storage = signals.storage
    problems: list[Problem] = []
    breached: set[str] = set()
    for breach in signals.health.get("breaches") or []:
        match = DISK_BREACH.match(breach.get("name") or "")
        if not match:
            continue
        label = match.group(1).lower()
        breached.add(label)
        info = storage.get(label) or {}
        percent = info.get("percent")
        if percent is None:
            percent = breach.get("value")
        free = info.get("free_gb")
        problems.append(
            Problem(
                f"storage:disk:{label}",
                ID,
                "warning" if match.group(2) == "warning" else "critical",
                f"{label.title()} disk at {format_number(percent)} %"
                if percent is not None
                else f"{label.title()} disk space is low",
                f"Free space: {format_number(free)} GB."
                if free is not None
                else "Free space is low.",
                HREF,
            )
        )
    for label, info in storage.items():
        days = (info or {}).get("days_until_full")
        if label in breached or days is None or not math.isfinite(days):
            continue
        if days < FILLING_DAYS:
            problems.append(
                Problem(
                    f"storage:filling:{label}",
                    ID,
                    "warning",
                    f"{label.title()} disk full in about {int(days)} days",
                    "At the current growth rate.",
                    HREF,
                )
            )
    figure = None
    fullest = [
        (info.get("percent"), label)
        for label, info in storage.items()
        if info and info.get("percent") is not None
    ]
    if fullest:
        percent, label = max(fullest)
        figure = f"{label} {format_number(percent)} %"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
