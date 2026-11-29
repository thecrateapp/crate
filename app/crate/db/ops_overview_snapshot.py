"""Overview section of the ops snapshot (pure; the state is read by the caller)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from crate.ops_overview.model import format_age

OVERVIEW_STALL_SECONDS = 180
STALL_PROBLEM_KEY = "workers:overview_stalled"


def _parse_evaluated_at(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def build_overview_section(
    state: dict[str, Any] | None, now: datetime
) -> dict[str, Any] | None:
    """Shape the stored overview for the snapshot, injecting a stall problem if stale."""
    if state is None:
        return None

    section = deepcopy(state)
    section.pop("history", None)
    section.pop("updated_at", None)

    evaluated_at = _parse_evaluated_at(section.get("evaluated_at"))
    age = None if evaluated_at is None else (now - evaluated_at).total_seconds()
    if age is not None and age <= OVERVIEW_STALL_SECONDS:
        return section

    title = (
        "Health evaluation has not run"
        if age is None
        else f"Health evaluation has not run for {format_age(age)}"
    )
    stall = {
        "key": STALL_PROBLEM_KEY,
        "subsystem": "workers",
        "severity": "critical",
        "title": title,
        "detail": "The worker service loop is not evaluating the system.",
        "href": "/tasks",
        "since": state.get("evaluated_at") if evaluated_at is not None else None,
        "silenced": None,
        "escalated": False,
    }
    section["problems"] = [stall, *(section.get("problems") or [])]
    section["verdict"] = "critical"
    for subsystem in section.get("subsystems") or []:
        if subsystem.get("id") == "workers":
            subsystem["state"] = "critical"
    return section


__all__ = ["build_overview_section"]
