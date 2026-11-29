from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult, age_seconds, format_age
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "acquisition", "Acquisition", "/imports"
STALE_SECONDS = 7 * 86400


def check(signals: Signals, now: datetime) -> SubsystemResult:
    pending = signals.imports_pending
    if pending is None:
        return SubsystemResult(ID, LABEL, HREF, None, no_signal_reason="No import data")

    problems: list[Problem] = []
    oldest = age_seconds(signals.oldest_pending_import_at, now)
    if oldest is not None and oldest > STALE_SECONDS:
        problems.append(
            Problem(
                "acquisition:stale_imports",
                ID,
                "warning",
                f"{pending} staged imports waiting, oldest {format_age(oldest)}",
                "Review them in Staged Imports.",
                HREF,
            )
        )
    return SubsystemResult(
        ID, LABEL, HREF, f"{pending} pending", problems=tuple(problems)
    )
