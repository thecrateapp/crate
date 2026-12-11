"""Hide catalog facet values in Crate, and bring them back.

A suppression turns a catalog value inactive for every artist, whatever the
catalog keeps publishing and whatever policy is set, without touching what a
person approved or a Hybrid Tag gives. Each change is recorded as one policy
batch with the suppression before and after. Undoing a suppression means
clearing it: ``active`` is a pure function of the policy, the suppressions and
the confidence, so clearing returns every row to the state it would have had.
"""

from collections.abc import Mapping

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.repositories.catalog_facets import (
    apply_batch,
    create_batch,
    recompute_value_active,
)
from crate.db.tx import optional_scope

_MODES = frozenset({"hidden", "min_confidence"})
_MINIMUMS = frozenset({"medium", "high"})


def _state(current: Session, dimension: str, slug: str) -> dict | None:
    row = (
        current.execute(
            text("""
                SELECT mode, min_confidence
                FROM catalog_facet_suppressions
                WHERE dimension = :dimension AND slug = :slug
                FOR UPDATE
            """),
            {"dimension": dimension, "slug": slug},
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _record(
    current: Session,
    dimension: str,
    slug: str,
    before: dict | None,
    after: dict | None,
    *,
    reason: str | None,
    actor_id: int | None,
    active_by_dimension: Mapping[str, set[str]],
    catalog_version: str,
) -> dict:
    turned = recompute_value_active(
        dimension, slug, active_by_dimension, session=current
    )
    batch_id = create_batch("policy", "auto", catalog_version, session=current)
    summary = apply_batch(
        batch_id,
        active_by_dimension=active_by_dimension,
        summary={
            "suppression": {
                "dimension": dimension,
                "slug": slug,
                "before": before,
                "after": after,
            },
            "reason": reason,
            "actor_id": actor_id,
            "turned_active": sum(1 for active in turned if active),
            "turned_inactive": sum(1 for active in turned if not active),
        },
        session=current,
    )
    return {**summary, "batch_id": batch_id}


def set_suppression(
    dimension: str,
    slug: str,
    *,
    mode: str,
    min_confidence: str | None,
    reason: str,
    actor_id: int | None,
    active_by_dimension: Mapping[str, set[str]],
    catalog_version: str,
    session: Session | None = None,
) -> dict:
    """Create or replace the suppression of a value and recompute its rows.

    ``mode`` is ``hidden`` (every row of the value) or ``min_confidence`` (rows
    below ``min_confidence``, ``medium`` or ``high``). In one transaction it
    upserts the suppression, recomputes ``active`` for the value and records a
    ``policy`` batch whose summary holds the suppression before and after.
    Returns that summary with ``batch_id``.
    """
    if mode not in _MODES:
        raise ValueError("mode must be 'hidden' or 'min_confidence'")
    if (mode == "hidden") != (min_confidence is None):
        raise ValueError("min_confidence goes with the min_confidence mode only")
    if min_confidence is not None and min_confidence not in _MINIMUMS:
        raise ValueError("min_confidence must be 'medium' or 'high'")
    with optional_scope(session) as current:
        before = _state(current, dimension, slug)
        current.execute(
            text("""
                INSERT INTO catalog_facet_suppressions
                    (dimension, slug, mode, min_confidence, reason, created_by,
                     created_at, batch_id)
                VALUES (:dimension, :slug, :mode, :min_confidence, :reason,
                        :actor_id, NOW(), NULL)
                ON CONFLICT (dimension, slug) DO UPDATE
                SET mode = EXCLUDED.mode,
                    min_confidence = EXCLUDED.min_confidence,
                    reason = EXCLUDED.reason,
                    created_by = EXCLUDED.created_by,
                    created_at = NOW(),
                    batch_id = NULL
            """),
            {
                "dimension": dimension,
                "slug": slug,
                "mode": mode,
                "min_confidence": min_confidence,
                "reason": reason,
                "actor_id": actor_id,
            },
        )
        result = _record(
            current,
            dimension,
            slug,
            before,
            {"mode": mode, "min_confidence": min_confidence},
            reason=reason,
            actor_id=actor_id,
            active_by_dimension=active_by_dimension,
            catalog_version=catalog_version,
        )
        current.execute(
            text("""
                UPDATE catalog_facet_suppressions SET batch_id = :batch_id
                WHERE dimension = :dimension AND slug = :slug
            """),
            {"batch_id": result["batch_id"], "dimension": dimension, "slug": slug},
        )
        return result


def clear_suppression(
    dimension: str,
    slug: str,
    *,
    actor_id: int | None,
    active_by_dimension: Mapping[str, set[str]],
    catalog_version: str,
    session: Session | None = None,
) -> dict | None:
    """Remove a suppression and recompute its rows; ``None`` if there was none."""
    with optional_scope(session) as current:
        before = _state(current, dimension, slug)
        if before is None:
            return None
        current.execute(
            text("""
                DELETE FROM catalog_facet_suppressions
                WHERE dimension = :dimension AND slug = :slug
            """),
            {"dimension": dimension, "slug": slug},
        )
        return _record(
            current,
            dimension,
            slug,
            before,
            None,
            reason=None,
            actor_id=actor_id,
            active_by_dimension=active_by_dimension,
            catalog_version=catalog_version,
        )


__all__ = ["clear_suppression", "set_suppression"]
