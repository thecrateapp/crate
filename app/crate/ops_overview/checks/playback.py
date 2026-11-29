from __future__ import annotations

from datetime import datetime

from crate.ops_overview.model import Problem, SubsystemResult, format_number
from crate.ops_overview.signals import Signals

ID, LABEL, HREF = "playback", "Playback", "/playback"


def check(signals: Signals, now: datetime) -> SubsystemResult:
    stats = (signals.playback or {}).get("stats")
    if not stats:
        return SubsystemResult(ID, LABEL, HREF, None, no_signal_reason="No data")

    problems: list[Problem] = []
    failed = stats.get("failed") or 0
    if failed > 0:
        problems.append(
            Problem(
                "playback:failed",
                ID,
                "warning",
                f"{failed} stream variants failed",
                "Those tracks fall back to direct streaming.",
                HREF,
            )
        )
    stale = stats.get("pending_stale") or 0
    if stale > 0:
        problems.append(
            Problem(
                "playback:stuck",
                ID,
                "warning",
                f"{stale} prepares stuck",
                "Playback preparation is not progressing.",
                HREF,
            )
        )
    coverage = stats.get("coverage_percent")
    figure = f"{format_number(coverage)} % ready" if coverage is not None else None
    return SubsystemResult(ID, LABEL, HREF, figure, problems=tuple(problems))
