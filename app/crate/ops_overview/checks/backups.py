from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult, is_stale
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "backups", "Backups", "/backups"
CADENCE_SECONDS = 300
_SEVERITY = {"danger": "critical", "warning": "warning"}


def check(signals: Signals, now: datetime) -> SubsystemResult:
    state = signals.backup_alerts
    if not state:
        return SubsystemResult(ID, LABEL, HREF, None, no_signal_reason="No data")
    if is_stale(state.get("updated_at"), CADENCE_SECONDS, now):
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="Backup state is stale"
        )

    entries = state.get("open") or []
    problems = tuple(
        Problem(
            f"backups:{entry.get('key')}",
            ID,
            _SEVERITY.get(entry.get("level"), "warning"),  # type: ignore[arg-type]
            entry.get("title") or "Backup alert",
            entry.get("text") or "",
            HREF,
        )
        for entry in entries
    )
    figure = f"{len(entries)} open alerts" if entries else "No open alerts"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=problems)
