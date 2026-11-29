from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "services", "Services", "/stack"
CORE = frozenset(
    {
        "crate-api",
        "crate-postgres",
        "crate-redis",
        "crate-redis-durable",
        "crate-worker",
        "crate-projector",
    }
)


def _entries(signals: Signals) -> list[dict]:
    if signals.stack is None:
        return []
    return (signals.stack.get("inventory") or {}).get("services") or []


def _name(entry: dict) -> str | None:
    return entry.get("service") or entry.get("container_name")


def down_services(signals: Signals) -> list[str]:
    """Names of services not running now; stored in history for the next evaluation."""
    return sorted(
        name
        for entry in _entries(signals)
        if (name := _name(entry)) and entry.get("runtime_state") != "running"
    )


def check(signals: Signals, now: datetime) -> SubsystemResult:
    if signals.stack is None:
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="Docker unreachable"
        )
    entries = _entries(signals)
    problems: list[Problem] = []
    running = 0
    for entry in entries:
        name = _name(entry)
        if not name:
            continue
        if entry.get("runtime_state") == "running":
            running += 1
        elif name in signals.services_down_before:
            # Only a service still down one evaluation later is a problem: a deploy
            # recreating a container must not raise a false alarm.
            core = name in CORE
            problems.append(
                Problem(
                    key=f"services:stopped:{name}",
                    subsystem=ID,
                    severity="critical" if core else "warning",
                    title=f"{name} is not running",
                    detail=(
                        "Features that depend on it fail."
                        if core
                        else "Its feature is unavailable."
                    ),
                    href=HREF,
                )
            )
        if entry.get("health") == "unhealthy":
            problems.append(
                Problem(
                    key=f"services:unhealthy:{name}",
                    subsystem=ID,
                    severity="warning",
                    title=f"{name} reports unhealthy",
                    detail="Its Docker healthcheck is failing.",
                    href=HREF,
                )
            )
    return SubsystemResult(
        ID, LABEL, HREF, f"{running}/{len(entries)} running", problems=tuple(problems)
    )
