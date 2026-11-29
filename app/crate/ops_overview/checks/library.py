from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import (
    Problem,
    SubsystemResult,
    age_seconds,
    format_age,
    is_stale,
)
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "library", "Library and analysis", "/analysis"
CADENCE_SECONDS = 120
STALL_SECONDS = 3600
DETAIL = "See Analysis for the affected tracks."


def check(signals: Signals, now: datetime) -> SubsystemResult:
    status = signals.analysis_status
    if not status:
        return SubsystemResult(ID, LABEL, HREF, None, no_signal_reason="No data")
    if is_stale(status.get("updated_at"), CADENCE_SECONDS, now):
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="Analysis status is stale"
        )

    problems: list[Problem] = []

    def add(key: str, title: str, detail: str) -> None:
        problems.append(Problem(f"library:{key}", ID, "warning", title, detail, HREF))

    failed = status.get("analysis_failed") or 0
    if failed > 0:
        add("analysis_failed", f"{failed} tracks failed analysis", DETAIL)
    bliss = status.get("bliss_failed") or 0
    if bliss > 0:
        add("bliss_failed", f"{bliss} tracks failed Bliss analysis", DETAIL)

    pending = status.get("analysis_pending") or 0
    if pending > 0 and (status.get("analysis_active") or 0) == 0:
        since = age_seconds((status.get("last_analyzed") or {}).get("updated_at"), now)
        if since is not None and since > STALL_SECONDS:
            add(
                "analysis_stalled",
                "Analysis backlog not moving",
                f"{pending} tracks pending; last analyzed {format_age(since)} ago.",
            )

    total = status.get("total") or 0
    figure = None
    if total > 0:
        pct = int((status.get("analysis_done") or 0) * 100 // total)
        figure = f"analysis {pct} %"
        if signals.issue_counts is not None:
            figure += f" · {sum(signals.issue_counts.values())} open issues"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
