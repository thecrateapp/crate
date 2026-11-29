"""Silence rules. Pure logic, no I/O."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from crate.ops_overview.model import SEVERITY_RANK, Problem, Silence


def apply_silences(
    problems: Sequence[Problem], silences: Sequence[Silence], now: datetime
) -> tuple[list[dict], list[str]]:
    by_key = {s.problem_key: s for s in silences}
    present = {p.key for p in problems}
    to_delete: list[str] = []
    for s in silences:
        if s.until is not None and s.until <= now:
            to_delete.append(s.problem_key)
        elif s.until is None and s.problem_key not in present:
            to_delete.append(s.problem_key)
    deleted = set(to_delete)

    out: list[dict] = []
    for p in problems:
        s = by_key.get(p.key)
        silenced = None
        escalated = False
        if s is not None and p.key not in deleted:
            if SEVERITY_RANK[p.severity] > SEVERITY_RANK.get(s.silenced_severity, 0):
                escalated = True
            else:
                silenced = {
                    "until": s.until.isoformat() if s.until else None,
                    "by": s.created_by,
                }
        out.append(
            {
                "key": p.key,
                "subsystem": p.subsystem,
                "severity": p.severity,
                "title": p.title,
                "detail": p.detail,
                "href": p.href,
                "silenced": silenced,
                "escalated": escalated,
            }
        )
    return out, to_delete


__all__ = ["apply_silences"]
