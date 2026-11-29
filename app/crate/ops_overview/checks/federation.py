from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "federation", "Federation", "/federation"
HIDDEN_STATES = {"unconfigured_singleton", "disabled", "healthy_singleton"}
UNHEALTHY_STATES = {"degraded", "unavailable"}


def check(signals: Signals, now: datetime) -> SubsystemResult:
    fed = signals.federation
    if not fed:
        return SubsystemResult(
            ID, LABEL, HREF, None, no_signal_reason="No federation data"
        )
    state = fed.get("state")
    if state in HIDDEN_STATES:
        return SubsystemResult(ID, LABEL, HREF, None, hidden=True)

    problems: list[Problem] = []
    peers = fed.get("peer_count") or 0
    healthy = fed.get("healthy_peer_count") or 0
    if state in UNHEALTHY_STATES:
        unhealthy = fed.get("unhealthy_peer_count") or 0
        problems.append(
            Problem(
                "federation:peers",
                ID,
                "warning",
                f"{unhealthy} of {peers} peers unhealthy",
                "Federated catalog and streams may be incomplete.",
                HREF,
            )
        )
    keys = signals.key_health
    if keys and keys.get("status") == "degraded":
        problems.append(
            Problem(
                "federation:keys",
                ID,
                "warning",
                "Federation keys degraded",
                keys.get("reason") or "",
                HREF,
            )
        )
    return SubsystemResult(
        ID, LABEL, HREF, f"{healthy}/{peers} healthy", problems=tuple(problems)
    )
