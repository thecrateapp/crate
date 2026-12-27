from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult, is_stale
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "monitoring", "Monitoring", "/stack"
# The projector publishes every 30 s; stale after 3 x this.
CADENCE_SECONDS = 60
_SEVERITY = {"critical": "critical"}
_TITLE_MAX = 160
_DETAIL_MAX = 400


def _text(value: object, limit: int) -> str:
    return str(value or "").strip()[:limit]


def check(signals: Signals, now: datetime) -> SubsystemResult:
    state = signals.prometheus_alerts
    if not state:
        # Nothing was ever published: this install has no monitoring wired to Crate.
        return SubsystemResult(ID, LABEL, HREF, None, hidden=True)
    if is_stale(state.get("updated_at"), CADENCE_SECONDS, now):
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="Monitoring state is stale"
        )
    if not state.get("available"):
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="Prometheus is not answering"
        )
    if not state.get("rules_loaded"):
        # No rules means no alert can fire; that is not the same as all clear.
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="No alert rules loaded"
        )

    firing = state.get("firing") or []
    problems = []
    for alert in firing:
        name = _text(alert.get("name"), 80) or "alert"
        service = _text(alert.get("service"), 80)
        key = f"monitoring:{name}:{service}" if service else f"monitoring:{name}"
        problems.append(
            Problem(
                key,
                ID,
                _SEVERITY.get(alert.get("severity"), "warning"),  # type: ignore[arg-type]
                _text(alert.get("summary"), _TITLE_MAX) or name,
                _text(alert.get("description"), _DETAIL_MAX),
                HREF,
            )
        )
    figure = f"{len(firing)} firing" if firing else "No alerts firing"
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
