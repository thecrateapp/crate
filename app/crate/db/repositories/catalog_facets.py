"""Persistence for facets learned from the music catalog service.

Catalog rows live in ``library_artist_catalog_facets``, apart from the values a
person approved. A batch groups the changes of one sweep, refresh or policy
change: it is previewed first (``record_changes``), then applied and, while it
stays applied, undone. ``active`` is decided when a row is written, from the
confidences each dimension allows.
"""

import json
from collections.abc import Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import optional_scope

_ACTIONS = frozenset({"add", "update", "remove"})
_STATES = frozenset({"found", "not_found", "mismatch", "pending", "error"})
_SNAPSHOT_KEYS = (
    "name",
    "confidence",
    "sources",
    "role",
    "label_mbid",
    "active",
    "catalog_version",
    "batch_id",
    "updated_at",
)


def _json(value: object) -> str | None:
    return None if value is None else json.dumps(value, default=str)


def _snapshot(row: Mapping[str, object]) -> dict:
    return {key: row.get(key) for key in _SNAPSHOT_KEYS}


def create_batch(
    kind: str, mode: str, catalog_version: str, *, session: Session | None = None
) -> int:
    """Create a ``previewed`` batch and return its id."""
    with optional_scope(session) as current:
        return int(
            current.execute(
                text("""
                    INSERT INTO catalog_facet_batches (kind, mode, status, catalog_version)
                    VALUES (:kind, :mode, 'previewed', :catalog_version)
                    RETURNING id
                """),
                {"kind": kind, "mode": mode, "catalog_version": catalog_version},
            ).scalar_one()
        )


def record_changes(
    batch_id: int, changes: Sequence[dict], *, session: Session | None = None
) -> None:
    """Record what a previewed batch will do; nothing is written to the facets yet.

    Each change carries ``artist_id, dimension, slug, action, before, after``.
    ``before`` is the stored row an ``update`` or ``remove`` replaces; when the
    caller leaves it out it is read from the database now. ``after`` is the new
    value of an ``add`` or ``update``.
    """
    prepared = []
    for change in changes:
        action = change.get("action")
        if action not in _ACTIONS:
            raise ValueError(f"Invalid catalog facet change action: {action!r}")
        if action != "remove" and not change.get("after"):
            raise ValueError("An add or update change needs the new value")
        prepared.append(change)
    if not prepared:
        return

    with optional_scope(session) as current:
        status = current.execute(
            text("SELECT status FROM catalog_facet_batches WHERE id = :id FOR UPDATE"),
            {"id": batch_id},
        ).scalar_one_or_none()
        if status is None:
            raise ValueError("Catalog facet batch does not exist")
        if status != "previewed":
            raise ValueError("Changes can only be recorded on a previewed batch")

        params = []
        for change in prepared:
            before = change.get("before")
            if before is None and change["action"] != "add":
                existing = (
                    current.execute(
                        text("""
                            SELECT name, confidence, sources, role, label_mbid, active,
                                   catalog_version, batch_id, updated_at
                            FROM library_artist_catalog_facets
                            WHERE artist_id = :artist_id AND dimension = :dimension
                              AND slug = :slug
                        """),
                        {
                            "artist_id": change["artist_id"],
                            "dimension": change["dimension"],
                            "slug": change["slug"],
                        },
                    )
                    .mappings()
                    .first()
                )
                before = dict(existing) if existing is not None else None
            elif before is not None:
                before = _snapshot(before)
            params.append(
                {
                    "batch_id": batch_id,
                    "artist_id": change["artist_id"],
                    "dimension": change["dimension"],
                    "slug": change["slug"],
                    "action": change["action"],
                    "before": _json(before),
                    "after": _json(change.get("after")),
                }
            )
        current.execute(
            text("""
                INSERT INTO catalog_facet_batch_changes
                    (batch_id, artist_id, dimension, slug, action, before, after)
                VALUES
                    (:batch_id, :artist_id, :dimension, :slug, :action,
                     CAST(:before AS jsonb), CAST(:after AS jsonb))
                ON CONFLICT (batch_id, artist_id, dimension, slug) DO UPDATE
                SET action = EXCLUDED.action,
                    before = EXCLUDED.before,
                    after = EXCLUDED.after
            """),
            params,
        )


def apply_batch(
    batch_id: int,
    *,
    active_by_dimension: Mapping[str, set[str]],
    session: Session | None = None,
) -> dict:
    """Write a previewed batch to the catalog facets, all of it or none of it.

    A row is stored ``active`` when its confidence is in the set for its
    dimension (a dimension without an entry never activates). Changes for an
    artist deleted since the preview are skipped and counted. Returns the
    summary, which is also saved on the batch.
    """
    with optional_scope(session) as current:
        batch = (
            current.execute(
                text("""
                    SELECT status, catalog_version
                    FROM catalog_facet_batches
                    WHERE id = :id
                    FOR UPDATE
                """),
                {"id": batch_id},
            )
            .mappings()
            .first()
        )
        if batch is None:
            raise ValueError("Catalog facet batch does not exist")
        if batch["status"] != "previewed":
            raise ValueError("Only a previewed batch can be applied")

        changes = (
            current.execute(
                text("""
                    SELECT artist_id, dimension, slug, action, after
                    FROM catalog_facet_batch_changes
                    WHERE batch_id = :batch_id
                    ORDER BY artist_id, dimension, slug
                """),
                {"batch_id": batch_id},
            )
            .mappings()
            .all()
        )
        existing_artists = set(
            current.execute(
                text("SELECT id FROM library_artists WHERE id = ANY(:ids)"),
                {"ids": sorted({int(row["artist_id"]) for row in changes})},
            )
            .scalars()
            .all()
        )

        by_dimension: dict[str, dict[str, int]] = {}
        upserts: list[dict] = []
        deletes: list[dict] = []
        active_count = inactive_count = skipped = 0
        for change in changes:
            if int(change["artist_id"]) not in existing_artists:
                skipped += 1
                continue
            counts = by_dimension.setdefault(change["dimension"], {})
            counts[change["action"]] = counts.get(change["action"], 0) + 1
            key = {
                "artist_id": change["artist_id"],
                "dimension": change["dimension"],
                "slug": change["slug"],
            }
            if change["action"] == "remove":
                deletes.append(key)
                continue
            after = change["after"] or {}
            confidence = after.get("confidence")
            active = confidence in active_by_dimension.get(change["dimension"], ())
            active_count += active
            inactive_count += not active
            upserts.append(
                {
                    **key,
                    "name": after["name"],
                    "confidence": confidence,
                    "sources": json.dumps(after.get("sources") or []),
                    "role": after.get("role"),
                    "label_mbid": after.get("label_mbid"),
                    "active": active,
                    "catalog_version": after.get("catalog_version")
                    or batch["catalog_version"],
                    "batch_id": batch_id,
                }
            )

        summary = {
            "total": len(upserts) + len(deletes),
            "by_dimension": by_dimension,
            "active": active_count,
            "inactive": inactive_count,
            "skipped": skipped,
        }
        # A savepoint keeps the batch atomic even inside a caller's transaction.
        with current.begin_nested():
            if deletes:
                current.execute(
                    text("""
                        DELETE FROM library_artist_catalog_facets
                        WHERE artist_id = :artist_id AND dimension = :dimension
                          AND slug = :slug
                    """),
                    deletes,
                )
            if upserts:
                current.execute(
                    text("""
                        INSERT INTO library_artist_catalog_facets
                            (artist_id, dimension, slug, name, confidence, sources,
                             role, label_mbid, active, catalog_version, batch_id)
                        VALUES
                            (:artist_id, :dimension, :slug, :name, :confidence,
                             CAST(:sources AS jsonb), :role, :label_mbid, :active,
                             :catalog_version, :batch_id)
                        ON CONFLICT (artist_id, dimension, slug) DO UPDATE
                        SET name = EXCLUDED.name,
                            confidence = EXCLUDED.confidence,
                            sources = EXCLUDED.sources,
                            role = EXCLUDED.role,
                            label_mbid = EXCLUDED.label_mbid,
                            active = EXCLUDED.active,
                            catalog_version = EXCLUDED.catalog_version,
                            batch_id = EXCLUDED.batch_id,
                            updated_at = NOW()
                    """),
                    upserts,
                )
            current.execute(
                text("""
                    UPDATE catalog_facet_batches
                    SET status = 'applied', applied_at = NOW(),
                        summary = CAST(:summary AS jsonb)
                    WHERE id = :id
                """),
                {"id": batch_id, "summary": json.dumps(summary)},
            )
        return summary


def undo_batch(batch_id: int, *, session: Session | None = None) -> dict:
    """Put back what an applied batch replaced, then mark it ``undone``.

    Rows the batch added are deleted; rows it updated or removed return to the
    ``before`` snapshot (with their old ``active`` flag). Policy batches carry no
    per-row changes and cannot be undone. Returns the counts of what was done.
    """
    with optional_scope(session) as current:
        batch = (
            current.execute(
                text("""
                    SELECT kind, status, catalog_version
                    FROM catalog_facet_batches
                    WHERE id = :id
                    FOR UPDATE
                """),
                {"id": batch_id},
            )
            .mappings()
            .first()
        )
        if batch is None:
            raise ValueError("Catalog facet batch does not exist")
        if batch["kind"] == "policy":
            raise ValueError("A policy batch cannot be undone")
        if batch["status"] != "applied":
            raise ValueError("Only an applied batch can be undone")

        changes = (
            current.execute(
                text("""
                    SELECT artist_id, dimension, slug, before
                    FROM catalog_facet_batch_changes
                    WHERE batch_id = :batch_id
                    ORDER BY artist_id, dimension, slug
                """),
                {"batch_id": batch_id},
            )
            .mappings()
            .all()
        )
        existing_artists = set(
            current.execute(
                text("SELECT id FROM library_artists WHERE id = ANY(:ids)"),
                {"ids": sorted({int(row["artist_id"]) for row in changes})},
            )
            .scalars()
            .all()
        )

        deletes: list[dict] = []
        restores: list[dict] = []
        skipped = 0
        for change in changes:
            key = {
                "artist_id": change["artist_id"],
                "dimension": change["dimension"],
                "slug": change["slug"],
            }
            before = change["before"]
            if before is None:
                # The row did not exist before the batch.
                deletes.append(key)
            elif int(change["artist_id"]) not in existing_artists:
                skipped += 1
            else:
                restores.append(
                    {
                        **key,
                        "name": before["name"],
                        "confidence": before["confidence"],
                        "sources": json.dumps(before.get("sources") or []),
                        "role": before.get("role"),
                        "label_mbid": before.get("label_mbid"),
                        # Unknown activity stays hidden, never shown by accident.
                        "active": bool(before.get("active")),
                        "catalog_version": before.get("catalog_version")
                        or batch["catalog_version"],
                        "batch_id": before.get("batch_id"),
                        "updated_at": before.get("updated_at"),
                    }
                )

        result = {
            "deleted": len(deletes),
            "restored": len(restores),
            "skipped": skipped,
        }
        with current.begin_nested():
            if deletes:
                current.execute(
                    text("""
                        DELETE FROM library_artist_catalog_facets
                        WHERE artist_id = :artist_id AND dimension = :dimension
                          AND slug = :slug
                    """),
                    deletes,
                )
            if restores:
                current.execute(
                    text("""
                        INSERT INTO library_artist_catalog_facets
                            (artist_id, dimension, slug, name, confidence, sources,
                             role, label_mbid, active, catalog_version, batch_id,
                             updated_at)
                        VALUES
                            (:artist_id, :dimension, :slug, :name, :confidence,
                             CAST(:sources AS jsonb), :role, :label_mbid, :active,
                             :catalog_version, :batch_id,
                             COALESCE(CAST(:updated_at AS timestamptz), NOW()))
                        ON CONFLICT (artist_id, dimension, slug) DO UPDATE
                        SET name = EXCLUDED.name,
                            confidence = EXCLUDED.confidence,
                            sources = EXCLUDED.sources,
                            role = EXCLUDED.role,
                            label_mbid = EXCLUDED.label_mbid,
                            active = EXCLUDED.active,
                            catalog_version = EXCLUDED.catalog_version,
                            batch_id = EXCLUDED.batch_id,
                            updated_at = EXCLUDED.updated_at
                    """),
                    restores,
                )
            current.execute(
                text("""
                    UPDATE catalog_facet_batches
                    SET status = 'undone', undone_at = NOW()
                    WHERE id = :id
                """),
                {"id": batch_id},
            )
        return result


def reject(
    artist_id: int,
    values: Sequence[tuple[str, str]],
    *,
    session: Session | None = None,
) -> None:
    """Remember that a person rejected these values and drop their catalog rows."""
    params = [
        {"artist_id": artist_id, "dimension": dimension, "slug": slug}
        for dimension, slug in dict.fromkeys(values)
    ]
    if not params:
        return
    with optional_scope(session) as current:
        current.execute(
            text("""
                INSERT INTO library_artist_catalog_rejections (artist_id, dimension, slug)
                VALUES (:artist_id, :dimension, :slug)
                ON CONFLICT (artist_id, dimension, slug) DO NOTHING
            """),
            params,
        )
        current.execute(
            text("""
                DELETE FROM library_artist_catalog_facets
                WHERE artist_id = :artist_id AND dimension = :dimension
                  AND slug = :slug
            """),
            params,
        )


def clear_rejection(
    artist_id: int, dimension: str, slug: str, *, session: Session | None = None
) -> None:
    with optional_scope(session) as current:
        current.execute(
            text("""
                DELETE FROM library_artist_catalog_rejections
                WHERE artist_id = :artist_id AND dimension = :dimension
                  AND slug = :slug
            """),
            {"artist_id": artist_id, "dimension": dimension, "slug": slug},
        )


def delete_values(
    artist_id: int,
    values: Sequence[tuple[str, str]],
    *,
    session: Session | None = None,
) -> int:
    """Delete these ``(dimension, slug)`` catalog rows of an artist; return how many."""
    pairs = list(dict.fromkeys(values))
    if not pairs:
        return 0
    with optional_scope(session) as current:
        result = current.execute(
            text("""
                DELETE FROM library_artist_catalog_facets
                WHERE artist_id = :artist_id
                  AND (dimension, slug) IN (
                      SELECT * FROM unnest(
                          CAST(:dimensions AS text[]), CAST(:slugs AS text[])
                      )
                  )
            """),
            {
                "artist_id": artist_id,
                "dimensions": [dimension for dimension, _slug in pairs],
                "slugs": [slug for _dimension, slug in pairs],
            },
        )
        return int(result.rowcount)


def set_state(
    artist_id: int,
    status: str,
    *,
    catalog_version: str | None,
    name_match: bool | None,
    error_code: str | None = None,
    session: Session | None = None,
) -> None:
    """Record the outcome of the latest catalog lookup for an artist."""
    if status not in _STATES:
        raise ValueError(f"Invalid catalog state: {status!r}")
    with optional_scope(session) as current:
        current.execute(
            text("""
                INSERT INTO library_artist_catalog_state
                    (artist_id, status, name_match, catalog_version, error_code)
                VALUES (:artist_id, :status, :name_match, :catalog_version, :error_code)
                ON CONFLICT (artist_id) DO UPDATE
                SET status = EXCLUDED.status,
                    name_match = EXCLUDED.name_match,
                    catalog_version = EXCLUDED.catalog_version,
                    error_code = EXCLUDED.error_code,
                    checked_at = NOW()
            """),
            {
                "artist_id": artist_id,
                "status": status,
                "name_match": name_match,
                "catalog_version": catalog_version,
                "error_code": error_code,
            },
        )


def reevaluate_active(
    active_by_dimension: Mapping[str, set[str]], *, session: Session | None = None
) -> int:
    """Recompute ``active`` for every catalog row after the policy changed.

    Returns how many rows changed.
    """
    allowed = sorted(
        f"{dimension}:{confidence}"
        for dimension, confidences in active_by_dimension.items()
        for confidence in confidences
    )
    with optional_scope(session) as current:
        result = current.execute(
            text("""
                UPDATE library_artist_catalog_facets
                SET active = ((dimension || ':' || confidence) = ANY(CAST(:allowed AS text[]))),
                    updated_at = NOW()
                WHERE active IS DISTINCT FROM
                    ((dimension || ':' || confidence) = ANY(CAST(:allowed AS text[])))
            """),
            {"allowed": allowed},
        )
        return int(result.rowcount)


__all__ = [
    "apply_batch",
    "clear_rejection",
    "create_batch",
    "delete_values",
    "record_changes",
    "reevaluate_active",
    "reject",
    "set_state",
    "undo_batch",
]
