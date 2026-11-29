"""Atomic persistence of the admin system overview evaluation."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.orm import Session

from crate.db.domain_events import append_domain_event
from crate.db.ops_runtime import set_ops_runtime_state
from crate.db.repositories.ops_problem_silences import delete_problem_silences
from crate.db.tx import optional_scope

SYSTEM_OVERVIEW_KEY = "system_overview"
OVERVIEW_EVALUATED_EVENT = "ops.overview.evaluated"


def save_overview(
    payload: dict[str, Any],
    *,
    delete_silence_keys: Sequence[str],
    emit_event: bool = True,
    session: Session | None = None,
) -> None:
    """Store the overview, prune ended silences and notify the projector in one transaction.

    The state is always written; ``emit_event=False`` skips the domain event when the
    caller knows the projected overview has not changed.
    """
    with optional_scope(session) as s:
        set_ops_runtime_state(SYSTEM_OVERVIEW_KEY, payload, session=s)
        delete_problem_silences(delete_silence_keys, session=s)
        if not emit_event:
            return
        append_domain_event(
            OVERVIEW_EVALUATED_EVENT,
            {"verdict": payload["verdict"]},
            scope="ops",
            subject_key="dashboard",
            session=s,
        )


__all__ = ["OVERVIEW_EVALUATED_EVENT", "SYSTEM_OVERVIEW_KEY", "save_overview"]
