"""Data model for the admin system overview evaluator. Pure logic, no I/O."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, TypeGuard

log = logging.getLogger(__name__)

SEVERITY_RANK = {"ok": 0, "warning": 1, "critical": 2}


@dataclass(frozen=True)
class Problem:
    key: str
    subsystem: str
    severity: Literal["warning", "critical"]
    title: str
    detail: str
    href: str


@dataclass(frozen=True)
class SubsystemResult:
    id: str
    label: str
    href: str
    figure: str | None
    problems: tuple[Problem, ...] = ()
    no_signal_reason: str | None = None
    hidden: bool = False


@dataclass(frozen=True)
class Silence:
    problem_key: str
    silenced_severity: str
    until: datetime | None
    created_by: int | None


def _as_aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def is_stale(
    updated_at: datetime | str | None, cadence_seconds: int, now: datetime
) -> bool:
    """True when the value is missing or older than 3 * cadence_seconds."""
    if updated_at is None:
        return True
    if isinstance(updated_at, str):
        try:
            updated_at = datetime.fromisoformat(updated_at)
        except ValueError:
            return True
    age = (_as_aware(now) - _as_aware(updated_at)).total_seconds()
    return age > 3 * cadence_seconds


def format_age(seconds: float) -> str:
    """Compact duration: "N s" < 1 min, "N min" < 1 h, "N h" < 1 day, else "N d"."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 86400:
        return f"{seconds // 3600} h"
    return f"{seconds // 86400} d"


def format_number(value: float | int | None) -> str:
    """Render integral floats without a trailing .0."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def age_seconds(value: datetime | str | None, now: datetime) -> float | None:
    """Seconds between value and now; None when value is missing or unparsable."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return (_as_aware(now) - _as_aware(value)).total_seconds()


def health_usable(health: dict | None, now: datetime) -> TypeGuard[dict[str, Any]]:
    """True when the health snapshot exists, is not unavailable/stale and is fresh."""
    if not health:
        return False
    if health.get("availability") in ("unavailable", "stale"):
        return False
    return not is_stale(health.get("updated_at"), 120, now)


def safe_check(
    fn: Callable[[], SubsystemResult], *, id: str, label: str, href: str
) -> SubsystemResult:
    try:
        return fn()
    except Exception:
        log.exception("ops overview check %s failed", id)
        return SubsystemResult(
            id=id,
            label=label,
            href=href,
            figure=None,
            no_signal_reason="evaluation error",
        )


__all__ = [
    "Problem",
    "SEVERITY_RANK",
    "Silence",
    "SubsystemResult",
    "age_seconds",
    "format_age",
    "format_number",
    "health_usable",
    "is_stale",
    "safe_check",
]
