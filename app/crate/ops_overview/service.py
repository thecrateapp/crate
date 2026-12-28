"""Orchestrates one overview evaluation: collect, check, evaluate, persist (worker only)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from crate.db.ops_runtime import get_ops_runtime_state
from crate.db.repositories.ops_overview_state import SYSTEM_OVERVIEW_KEY, save_overview
from crate.db.repositories.ops_problem_silences import list_problem_silences
from crate.ops_overview.checks import (
    acquisition,
    api,
    backups,
    errors,
    events,
    federation,
    library,
    monitoring,
    playback,
    services,
    storage,
    workers,
)
from crate.ops_overview.collect import collect_pulse, collect_signals
from crate.ops_overview.evaluate import evaluate
from crate.ops_overview.model import (
    Problem,
    Silence,
    SubsystemResult,
    age_seconds,
    safe_check,
)

CHECKS = (
    services,
    workers,
    events,
    api,
    errors,
    storage,
    backups,
    playback,
    library,
    federation,
    acquisition,
    monitoring,
)
SLOW_CHECK_IDS = frozenset({"playback", "library"})
# Below 2 x the 60 s evaluation cadence so loop jitter still lands the heartbeat
# well inside the 150 s ops snapshot max age.
EVENT_HEARTBEAT_SECONDS = 110
_CONTENT_FIELDS = ("verdict", "scope", "subsystems", "problems", "pulse")


def overview_content_hash(payload: Mapping[str, Any]) -> str:
    """Hash of what the Dashboard shows; `evaluated_at` and `history` are excluded."""
    content = {field: payload.get(field) for field in _CONTENT_FIELDS}
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _mark_event(
    payload: dict[str, Any],
    previous_history: Mapping[str, Any] | None,
    now: datetime,
    *,
    force: bool = False,
) -> bool:
    """Decide whether this save notifies the projector and record it in `history`.

    An event goes out when the content changed, when the last one is at least
    EVENT_HEARTBEAT_SECONDS old, or when forced. The bookkeeping lives in the stored
    payload so it survives worker restarts.
    """
    previous_history = previous_history or {}
    content_hash = overview_content_hash(payload)
    last_event_at = previous_history.get("last_event_at")
    since_last = age_seconds(last_event_at, now)
    emit = (
        force
        or content_hash != previous_history.get("content_hash")
        or since_last is None
        or since_last >= EVENT_HEARTBEAT_SECONDS
    )
    history = dict(payload.get("history") or {})
    history["content_hash"] = content_hash
    history["last_event_at"] = now.isoformat() if emit else last_event_at
    payload["history"] = history
    return emit


def _load_previous() -> dict[str, Any] | None:
    stored = get_ops_runtime_state(SYSTEM_OVERVIEW_KEY)
    if not stored:
        return None
    stored = dict(stored)
    stored.pop("updated_at", None)
    return stored


def _load_silences() -> list[Silence]:
    return [
        Silence(
            problem_key=row["problem_key"],
            silenced_severity=row["silenced_severity"],
            until=row.get("until"),
            created_by=row.get("created_by"),
        )
        for row in list_problem_silences()
    ]


def _problems_by_subsystem(payload: Mapping[str, Any]) -> dict[str, list[Problem]]:
    grouped: dict[str, list[Problem]] = {}
    for p in payload.get("problems") or []:
        grouped.setdefault(p["subsystem"], []).append(
            Problem(
                key=p["key"],
                subsystem=p["subsystem"],
                severity=p["severity"],
                title=p["title"],
                detail=p["detail"],
                href=p["href"],
            )
        )
    return grouped


def _result_from_payload(
    sub: Mapping[str, Any], problems: Sequence[Problem]
) -> SubsystemResult:
    return SubsystemResult(
        id=sub["id"],
        label=sub["label"],
        href=sub["href"],
        figure=sub.get("figure"),
        problems=tuple(problems),
        no_signal_reason=sub.get("reason"),
    )


def _stored_results(payload: Mapping[str, Any]) -> list[SubsystemResult]:
    """Rebuild every stored subsystem result; problems of hidden subsystems stay attached."""
    grouped = _problems_by_subsystem(payload)
    results = [
        _result_from_payload(sub, grouped.pop(sub["id"], ()))
        for sub in payload.get("subsystems") or []
    ]
    for sid, problems in grouped.items():
        results.append(
            SubsystemResult(sid, sid, "", None, problems=tuple(problems), hidden=True)
        )
    return results


def _previous_slow_results(
    previous: Mapping[str, Any] | None,
) -> dict[str, SubsystemResult] | None:
    if not previous:
        return None
    subs = {s.get("id"): s for s in previous.get("subsystems") or []}
    if not SLOW_CHECK_IDS <= subs.keys():
        return None
    grouped = _problems_by_subsystem(previous)
    return {
        sid: _result_from_payload(subs[sid], grouped.get(sid, ()))
        for sid in SLOW_CHECK_IDS
    }


def _utc(now: datetime) -> datetime:
    return (
        now.replace(tzinfo=timezone.utc)
        if now.tzinfo is None
        else now.astimezone(timezone.utc)
    )


def run_overview_evaluation(now: datetime, *, include_slow: bool) -> dict:
    now = _utc(now)
    previous = _load_previous()
    silences = _load_silences()

    reused = None if include_slow else _previous_slow_results(previous)
    run_slow = reused is None
    signals = collect_signals(now, include_slow=run_slow, previous=previous)

    results: list[SubsystemResult] = []
    for module in CHECKS:
        if reused is not None and module.ID in reused:
            results.append(reused[module.ID])
            continue
        results.append(
            safe_check(
                lambda module=module: module.check(signals, now),
                id=module.ID,
                label=module.LABEL,
                href=module.HREF,
            )
        )

    pulse = (previous or {}).get("pulse") if not run_slow else None
    if pulse is None:
        pulse = collect_pulse(now)

    payload, delete_keys = evaluate(
        results,
        previous=previous,
        silences=silences,
        pulse=pulse,
        now=now,
        history={
            "events_lag": list(signals.events_lag_history),
            "services_down": services.down_services(signals),
        },
    )
    emit = _mark_event(payload, (previous or {}).get("history"), now)
    save_overview(payload, delete_silence_keys=delete_keys, emit_event=emit)
    return payload


def reapply_silences(now: datetime) -> dict | None:
    """Re-apply the current silences to the stored overview without collecting signals."""
    now = _utc(now)
    stored = _load_previous()
    if stored is None:
        return None
    payload, delete_keys = evaluate(
        _stored_results(stored),
        previous=stored,
        silences=_load_silences(),
        pulse=stored.get("pulse"),
        now=now,
        history=stored.get("history") or {},
    )
    # The evaluation time stays that of the last collection, so a stalled loop still shows.
    payload["evaluated_at"] = stored.get("evaluated_at", payload["evaluated_at"])
    # A silence change is an operator action: always notify the projector.
    _mark_event(payload, stored.get("history"), now, force=True)
    save_overview(payload, delete_silence_keys=delete_keys)
    return payload


__all__ = [
    "CHECKS",
    "EVENT_HEARTBEAT_SECONDS",
    "SLOW_CHECK_IDS",
    "overview_content_hash",
    "reapply_silences",
    "run_overview_evaluation",
]
