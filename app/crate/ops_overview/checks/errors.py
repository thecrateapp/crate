from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult, is_stale
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "errors", "Errors", "/errors"
SYNC_CADENCE_SECONDS = 300


def _no_signal(reason: str) -> SubsystemResult:
    return SubsystemResult(ID, LABEL, HREF, None, no_signal_reason=reason)


def check(signals: Signals, now: datetime) -> SubsystemResult:
    summary = signals.error_summary
    if not summary:
        return _no_signal("No data")
    if summary.get("configured") is False:
        return _no_signal("Error Inbox not configured")
    # Counts from an inbox that stopped syncing (3 missed syncs) are not current.
    if is_stale(summary.get("last_synced_at"), SYNC_CADENCE_SECONDS, now):
        return _no_signal("stale input")

    problems: list[Problem] = []
    critical = summary.get("critical_open") or 0
    if critical > 0:
        problems.append(
            Problem(
                "errors:critical",
                ID,
                "critical",
                f"{critical} critical errors open",
                "Open the Error Inbox to triage.",
                HREF,
            )
        )
    new = summary.get("new_24h") or 0
    regressed = summary.get("regressed_24h") or 0
    if (summary.get("untriaged") or 0) > 0 and new + regressed > 0:
        problems.append(
            Problem(
                "errors:untriaged",
                ID,
                "warning",
                f"{new} new and {regressed} regressed errors in 24 h",
                "Not triaged yet.",
                HREF,
            )
        )
    figure = f"{summary.get('open') or 0} open · {critical} critical"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
