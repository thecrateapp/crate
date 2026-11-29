"""Persistence for admin-silenced ops problems."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from crate.db.tx import optional_scope, read_scope


def list_problem_silences(*, session: Session | None = None) -> list[dict]:
    def _impl(s: Session) -> list[dict]:
        rows = s.execute(
            text(
                "SELECT problem_key, silenced_severity, until, created_by, created_at "
                "FROM ops_problem_silences ORDER BY problem_key"
            )
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as s:
        return _impl(s)


def upsert_problem_silence(
    problem_key: str,
    *,
    silenced_severity: str,
    until: datetime | None,
    created_by: int | None,
    session: Session | None = None,
) -> None:
    def _impl(s: Session) -> None:
        s.execute(
            text(
                """
                INSERT INTO ops_problem_silences
                    (problem_key, silenced_severity, until, created_by)
                VALUES (:problem_key, :silenced_severity, :until, :created_by)
                ON CONFLICT (problem_key) DO UPDATE SET
                    silenced_severity = EXCLUDED.silenced_severity,
                    until = EXCLUDED.until,
                    created_by = EXCLUDED.created_by,
                    created_at = now()
                """
            ),
            {
                "problem_key": problem_key,
                "silenced_severity": silenced_severity,
                "until": until,
                "created_by": created_by,
            },
        )

    with optional_scope(session) as s:
        _impl(s)


def delete_problem_silences(
    problem_keys: Sequence[str], *, session: Session | None = None
) -> int:
    keys = list(problem_keys)
    if not keys:
        return 0

    def _impl(s: Session) -> int:
        result = s.execute(
            text("DELETE FROM ops_problem_silences WHERE problem_key = ANY(:keys)"),
            {"keys": keys},
        )
        return int(cast(CursorResult, result).rowcount or 0)

    with optional_scope(session) as s:
        return _impl(s)


__all__ = [
    "delete_problem_silences",
    "list_problem_silences",
    "upsert_problem_silence",
]
