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
    # Counts from an inbox whose sync passes stopped succeeding (3 missed passes) are
    # not current. Freshness follows the pass itself, not issue rows: a clean inbox
    # stamps no rows yet is current.
    last_success_at = (summary.get("sync") or {}).get("last_success_at")
    if is_stale(last_success_at, SYNC_CADENCE_SECONDS, now):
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
