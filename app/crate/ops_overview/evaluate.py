"""Overview evaluator: results + silences -> payload. Pure logic, no I/O."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from crate.ops_overview.model import SEVERITY_RANK, SubsystemResult
from crate.ops_overview.silences import apply_silences


def _worst(severities: list[str]) -> str:
    return max(severities, key=SEVERITY_RANK.__getitem__, default="ok")


def evaluate(
    results: Sequence[SubsystemResult],
    *,
    previous: Mapping[str, Any] | None,
    silences: Sequence[Any],
    pulse: Mapping[str, Any] | None,
    now: datetime,
    history: Mapping[str, Any] | None = None,
) -> tuple[dict, list[str]]:
    now_iso = now.isoformat()
    prev_since = {
        p["key"]: p["since"]
        for p in ((previous or {}).get("problems") or [])
        if p.get("key") and p.get("since")
    }

    all_problems = [p for r in results for p in r.problems]
    problem_dicts, to_delete = apply_silences(all_problems, silences, now)
    for d in problem_dicts:
        d["since"] = prev_since.get(d["key"], now_iso)
    problem_dicts.sort(key=lambda d: (-SEVERITY_RANK[d["severity"]], d["since"]))

    by_sub: dict[str, list[dict]] = {}
    for d in problem_dicts:
        by_sub.setdefault(d["subsystem"], []).append(d)

    subsystems: list[dict] = []
    no_signal = 0
    for r in results:
        if r.hidden:
            continue
        mine = by_sub.get(r.id, [])
        unsilenced = [d["severity"] for d in mine if d["silenced"] is None]
        all_silenced = bool(mine) and not unsilenced
        if r.no_signal_reason:
            state = "no_signal"
            no_signal += 1
        elif unsilenced:
            state = _worst(unsilenced)
        elif all_silenced:
            state = _worst([d["severity"] for d in mine])
        else:
            state = "ok"
        subsystems.append(
            {
                "id": r.id,
                "label": r.label,
                "state": state,
                "silenced": all_silenced,
                "figure": r.figure,
                "href": r.href,
                "reason": r.no_signal_reason,
            }
        )

    verdict = _worst([d["severity"] for d in problem_dicts if d["silenced"] is None])
    payload = {
        "evaluated_at": now_iso,
        "verdict": verdict,
        "scope": {"checked": len(subsystems) - no_signal, "no_signal": no_signal},
        "subsystems": subsystems,
        "problems": problem_dicts,
        "pulse": pulse,
        "history": history if history is not None else {},
    }
    return payload, to_delete


__all__ = ["evaluate"]
