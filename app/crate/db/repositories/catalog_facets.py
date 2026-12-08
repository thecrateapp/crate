"""Persistence for facets learned from the music catalog service.

Catalog rows live in ``library_artist_catalog_facets``, apart from the values a
person approved. A batch groups the changes of one sweep, refresh or policy
change: it is previewed first (``record_changes``), then applied and, while it
stays applied, undone. ``active`` is decided when a row is written, from the
confidences each dimension allows.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import optional_scope

_ACTIONS = frozenset({"add", "update", "remove"})
# How many dropped changes a batch summary lists (all of them are counted).
DROPPED_SAMPLE = 50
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


_CONFIDENCE_RANK = {"low": 1, "medium": 2, "high": 3}


def _suppressed_sql(dimension: str, slug: str, confidence: str) -> str:
    """SQL for "a suppression hides this value at this confidence".

    The three arguments are SQL expressions for the row being decided (column
    references or bind parameters), never user text.
    """
    return f"""EXISTS (
        SELECT 1 FROM catalog_facet_suppressions suppression
        WHERE suppression.dimension = {dimension}
          AND suppression.slug = {slug}
          AND (
              suppression.mode = 'hidden'
              OR CASE {confidence}
                     WHEN 'high' THEN 3 WHEN 'medium' THEN 2 ELSE 1 END
                 < CASE suppression.min_confidence WHEN 'high' THEN 3 ELSE 2 END
          )
    )"""


_ROW_SUPPRESSED_SQL = _suppressed_sql(
    "library_artist_catalog_facets.dimension",
    "library_artist_catalog_facets.slug",
    "library_artist_catalog_facets.confidence",
)
# The same test for a row an undo is about to restore (values arrive as binds).
_RESTORED_SUPPRESSED_SQL = _suppressed_sql(
    ":dimension", ":slug", "CAST(:confidence AS text)"
)
# The one SQL definition of ``active`` for a stored row: the policy allows its
# confidence and no suppression hides it.
_ACTIVE_SQL = f"""(
    (library_artist_catalog_facets.dimension || ':'
        || library_artist_catalog_facets.confidence)
        = ANY(CAST(:allowed AS text[]))
    AND NOT {_ROW_SUPPRESSED_SQL}
)"""


def _suppressions(current: Session) -> dict[tuple[str, str], tuple[str, str | None]]:
    rows = current.execute(
        text(
            "SELECT dimension, slug, mode, min_confidence "
            "FROM catalog_facet_suppressions"
        )
    ).all()
    return {(row.dimension, row.slug): (row.mode, row.min_confidence) for row in rows}


def _is_active(
    dimension: str,
    slug: str,
    confidence: str | None,
    allowed: Mapping[str, set[str]],
    suppressed: Mapping[tuple[str, str], tuple[str, str | None]],
) -> bool:
    """Whether a row is shown: the policy allows it and no suppression hides it."""
    if confidence not in allowed.get(dimension, ()):
        return False
    rule = suppressed.get((dimension, slug))
    if rule is None:
        return True
    mode, minimum = rule
    if mode == "hidden":
        return False
    return _CONFIDENCE_RANK.get(confidence or "", 1) >= _CONFIDENCE_RANK.get(
        minimum or "", 2
    )


def _json(value: object) -> str | None:
    return None if value is None else json.dumps(value, default=str)


def _snapshot(row: Mapping[str, object]) -> dict:
    return {key: row.get(key) for key in _SNAPSHOT_KEYS}


def _rejected_keys(
    current: Session, artist_ids: Sequence[int]
) -> set[tuple[int, str, str]]:
    rows = current.execute(
        text("""
            SELECT artist_id, dimension, slug
            FROM library_artist_catalog_rejections
            WHERE artist_id = ANY(:ids)
        """),
        {"ids": list(artist_ids)},
    ).all()
    return {
        (int(artist), str(dimension), str(slug)) for artist, dimension, slug in rows
    }


def _curated_keys(
    current: Session, artist_ids: Sequence[int]
) -> set[tuple[int, str, str]]:
    rows = current.execute(
        text("""
            SELECT artist_id, dimension, slug
            FROM library_artist_facets
            WHERE artist_id = ANY(:ids)
        """),
        {"ids": list(artist_ids)},
    ).all()
    return {
        (int(artist), str(dimension), str(slug)) for artist, dimension, slug in rows
    }


def _stored_owners(
    current: Session, artist_ids: Sequence[int]
) -> dict[tuple[int, str, str], int | None]:
    """The batch that last wrote each catalog row of these artists, rows locked."""
    return {
        (int(artist), str(dimension), str(slug)): owner
        for artist, dimension, slug, owner in current.execute(
            text("""
                SELECT artist_id, dimension, slug, batch_id
                FROM library_artist_catalog_facets
                WHERE artist_id = ANY(:ids)
                FOR UPDATE
            """),
            {"ids": list(artist_ids)},
        ).all()
    }


def _is_stale(
    change: Mapping[Any, Any], owners: Mapping[tuple[int, str, str], int | None]
) -> bool:
    """Whether the stored row is no longer the one the change was planned on."""
    ident = (int(change["artist_id"]), str(change["dimension"]), str(change["slug"]))
    if change["action"] == "add":
        return ident in owners
    if ident not in owners:
        return True
    before = change.get("before")
    planned_on = before.get("batch_id") if isinstance(before, Mapping) else None
    return owners[ident] != planned_on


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


def supersede_previewed(
    artist_ids: Sequence[int],
    *,
    superseded_by: int | None = None,
    session: Session | None = None,
) -> dict:
    """Drop what older previews planned for artists a newer sweep planned again.

    The changes of ``artist_ids`` are deleted from every ``previewed`` batch
    other than a policy batch, older than ``superseded_by`` (every one when it
    is None: the sweep that planned them again recorded no batch). Applied,
    undone and failed batches are never touched. An older preview left without
    changes is closed: status ``failed`` with ``reason: "superseded"`` and
    ``superseded_by`` in its summary, so it can no longer be applied. Returns
    ``removed`` (changes deleted) and ``closed`` (batch ids).
    """
    ids = sorted({int(artist_id) for artist_id in artist_ids})
    if not ids:
        return {"removed": 0, "closed": []}
    with optional_scope(session) as current:
        # Locked like apply_batch locks them, so neither sees half of the other.
        older = list(
            current.execute(
                text("""
                    SELECT id FROM catalog_facet_batches
                    WHERE status = 'previewed' AND kind <> 'policy'
                      AND (CAST(:newer AS bigint) IS NULL OR id < :newer)
                    ORDER BY id
                    FOR UPDATE
                """),
                {"newer": superseded_by},
            )
            .scalars()
            .all()
        )
        if not older:
            return {"removed": 0, "closed": []}
        deleted = current.execute(
            text("""
                DELETE FROM catalog_facet_batch_changes
                WHERE batch_id = ANY(:batches) AND artist_id = ANY(:artists)
            """),
            {"batches": older, "artists": ids},
        )
        removed = int(getattr(deleted, "rowcount", 0) or 0)
        closed = list(
            current.execute(
                text("""
                    UPDATE catalog_facet_batches AS batch
                    SET status = 'failed',
                        summary = batch.summary || jsonb_build_object(
                            'reason', 'superseded',
                            'superseded_by', CAST(:newer AS bigint)
                        )
                    WHERE batch.id = ANY(:batches)
                      AND NOT EXISTS (
                          SELECT 1 FROM catalog_facet_batch_changes change
                          WHERE change.batch_id = batch.id
                      )
                    RETURNING batch.id
                """),
                {"batches": older, "newer": superseded_by},
            )
            .scalars()
            .all()
        )
        return {"removed": int(removed), "closed": sorted(closed)}


def record_changes(
    batch_id: int,
    changes: Sequence[dict],
    *,
    supersede: Sequence[int] | None = None,
    session: Session | None = None,
) -> None:
    """Record what a previewed batch will do; nothing is written to the facets yet.

    Each change carries ``artist_id, dimension, slug, action, before, after``.
    ``before`` is the stored row an ``update`` or ``remove`` replaces; when the
    caller leaves it out it is read from the database now. ``after`` is the new
    value of an ``add`` or ``update``.

    ``supersede`` lists the artists this batch planned again (a sweep passes
    every artist whose answer it planned, with or without changes): in the same
    transaction their changes leave the older previews
    (``supersede_previewed``), so an older preview applied later cannot bring
    back what this one dropped.
    """
    prepared = []
    for change in changes:
        action = change.get("action")
        if action not in _ACTIONS:
            raise ValueError(f"Invalid catalog facet change action: {action!r}")
        if action != "remove" and not change.get("after"):
            raise ValueError("An add or update change needs the new value")
        prepared.append(change)
    if not prepared and not supersede:
        return

    with optional_scope(session) as current:
        if supersede:
            supersede_previewed(supersede, superseded_by=batch_id, session=current)
        if not prepared:
            return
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
    summary: Mapping[str, object] | None = None,
    session: Session | None = None,
) -> dict:
    """Write a previewed batch to the catalog facets, all of it or none of it.

    A row is stored ``active`` when its confidence is in the set for its
    dimension (a dimension without an entry never activates). Changes that no
    longer fit what is stored are dropped and counted: for an artist deleted
    since the preview (``skipped``); ``add`` and ``update`` of a value a person
    rejected (``rejected``) or approved (``curated``) since then; and changes
    whose row another batch wrote since then (``stale``: an ``add`` whose row
    now exists, an ``update`` or ``remove`` whose row is gone or was last written
    by another batch than the one in ``before``). Dropped changes are deleted
    from the batch, so that it keeps only what it wrote and an undo leaves them
    alone; the summary counts them (``dropped_count``) and lists the first
    ``DROPPED_SAMPLE`` with their reason (``dropped``). Returns the summary, which is also saved on the batch; ``summary`` adds
    caller keys to it (a policy batch has no changes to count).
    """
    from crate.db.repositories.entities import get_or_create_label_by_mbid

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
                    SELECT artist_id, dimension, slug, action, before, after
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

        artist_ids = sorted(existing_artists)
        rejected = _rejected_keys(current, artist_ids)
        curated = _curated_keys(current, artist_ids)
        owners = _stored_owners(current, artist_ids)
        suppressed = _suppressions(current)

        by_dimension: dict[str, dict[str, int]] = {}
        upserts: list[dict] = []
        deletes: list[dict] = []
        active_count = inactive_count = 0
        dropped_counts = dict.fromkeys(("skipped", "rejected", "curated", "stale"), 0)
        # The changes not written: deleted from the batch so that an undo
        # leaves them alone too, and sampled in the summary.
        dropped: list[dict] = []
        for change in changes:
            ident = (int(change["artist_id"]), change["dimension"], change["slug"])
            reason = None
            if ident[0] not in existing_artists:
                reason = "skipped"
            elif change["action"] != "remove" and ident in rejected:
                reason = "rejected"
            elif change["action"] != "remove" and ident in curated:
                reason = "curated"
            elif _is_stale(change, owners):
                reason = "stale"
            if reason is not None:
                dropped_counts[reason] += 1
                dropped.append(
                    {
                        "artist_id": ident[0],
                        "dimension": ident[1],
                        "slug": ident[2],
                        "reason": reason,
                    }
                )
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
            mbid = (
                (after.get("label_mbid") or "").strip()
                if change["dimension"] == "label"
                else ""
            )
            if mbid:
                get_or_create_label_by_mbid(mbid, after["name"], session=current)
            confidence = after.get("confidence")
            active = _is_active(
                change["dimension"],
                change["slug"],
                confidence,
                active_by_dimension,
                suppressed,
            )
            active_count += active
            inactive_count += not active
            upserts.append(
                {
                    **key,
                    "name": after["name"],
                    "confidence": confidence,
                    "sources": json.dumps(after.get("sources") or []),
                    "role": after.get("role"),
                    "label_mbid": mbid.lower() or None,
                    "active": active,
                    "catalog_version": after.get("catalog_version")
                    or batch["catalog_version"],
                    "batch_id": batch_id,
                }
            )

        result = {
            **(summary or {}),
            "total": len(upserts) + len(deletes),
            "by_dimension": by_dimension,
            "active": active_count,
            "inactive": inactive_count,
            **dropped_counts,
            "dropped_count": len(dropped),
            "dropped": dropped[:DROPPED_SAMPLE],
        }
        # A savepoint keeps the batch atomic even inside a caller's transaction.
        with current.begin_nested():
            if dropped:
                current.execute(
                    text("""
                        DELETE FROM catalog_facet_batch_changes
                        WHERE batch_id = :batch_id AND artist_id = :artist_id
                          AND dimension = :dimension AND slug = :slug
                    """),
                    [
                        {
                            "batch_id": batch_id,
                            "artist_id": key["artist_id"],
                            "dimension": key["dimension"],
                            "slug": key["slug"],
                        }
                        for key in dropped
                    ],
                )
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
                {"id": batch_id, "summary": json.dumps(result)},
            )
        return result


def undo_batch(
    batch_id: int,
    *,
    active_by_dimension: Mapping[str, set[str]] | None = None,
    session: Session | None = None,
) -> dict:
    """Put back what an applied batch replaced, then mark it ``undone``.

    Only rows the batch still owns are touched: a row is deleted or restored
    when its current ``batch_id`` is this batch (for a ``remove`` the row must
    be absent). Anything a later batch rewrote is left alone and counted as
    ``superseded``; a value a person rejected is never put back (``rejected``);
    a restore for a deleted artist counts as ``missing_artist``. Rows the batch
    added are deleted; rows it updated or removed return to the ``before``
    snapshot, including its old ``active`` flag. With ``active_by_dimension``
    every row's ``active`` is then recomputed for that policy in the same
    transaction (``reevaluate_active``); without it the caller should do so
    when the policy has changed since. Policy batches carry no per-row changes
    and cannot be undone. Returns the counts, which are also saved under
    ``undo`` in the batch summary.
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
                    SELECT artist_id, dimension, slug, action, before
                    FROM catalog_facet_batch_changes
                    WHERE batch_id = :batch_id
                    ORDER BY artist_id, dimension, slug
                """),
                {"batch_id": batch_id},
            )
            .mappings()
            .all()
        )
        artist_ids = sorted({int(row["artist_id"]) for row in changes})
        existing_artists = set(
            current.execute(
                text("SELECT id FROM library_artists WHERE id = ANY(:ids)"),
                {"ids": artist_ids},
            )
            .scalars()
            .all()
        )
        rejected = _rejected_keys(current, artist_ids)
        # Lock the rows so nothing rewrites them between this check and the writes.
        owners = {
            (int(artist), str(dimension), str(slug)): owner
            for artist, dimension, slug, owner in current.execute(
                text("""
                    SELECT artist_id, dimension, slug, batch_id
                    FROM library_artist_catalog_facets
                    WHERE artist_id = ANY(:ids)
                    FOR UPDATE
                """),
                {"ids": artist_ids},
            ).all()
        }

        deletes: list[dict] = []
        restores: list[dict] = []
        superseded = rejected_count = missing_artist = 0
        for change in changes:
            key = {
                "artist_id": change["artist_id"],
                "dimension": change["dimension"],
                "slug": change["slug"],
            }
            ident = (int(change["artist_id"]), change["dimension"], change["slug"])
            before = change["before"]
            if ident in rejected:
                rejected_count += 1
                continue
            present = ident in owners
            if change["action"] == "remove":
                if present:
                    superseded += 1  # a later batch wrote the row again
                    continue
                if before is None:
                    continue  # nothing existed to remove
            elif present:
                if owners[ident] != batch_id:
                    superseded += 1
                    continue
            elif before is not None:
                superseded += 1  # the row is gone: something later removed it
                continue
            else:
                continue  # added by this batch and already absent
            if before is None:
                # The row did not exist before the batch.
                deletes.append(key)
            elif int(change["artist_id"]) not in existing_artists:
                missing_artist += 1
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
            "skipped": superseded + rejected_count + missing_artist,
            "superseded": superseded,
            "rejected": rejected_count,
            "missing_artist": missing_artist,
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
                    text(f"""
                        INSERT INTO library_artist_catalog_facets
                            (artist_id, dimension, slug, name, confidence, sources,
                             role, label_mbid, active, catalog_version, batch_id,
                             updated_at)
                        VALUES
                            (:artist_id, :dimension, :slug, :name, :confidence,
                             CAST(:sources AS jsonb), :role, :label_mbid,
                             (:active AND NOT {_RESTORED_SUPPRESSED_SQL}),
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
                    SET status = 'undone', undone_at = NOW(),
                        summary = summary || jsonb_build_object(
                            'undo', CAST(:undo AS jsonb)
                        )
                    WHERE id = :id
                """),
                {"id": batch_id, "undo": json.dumps(result)},
            )
            if active_by_dimension is not None:
                reevaluate_active(active_by_dimension, session=current)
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
) -> bool:
    """Forget a rejection so later sweeps may add the value again.

    Returns whether there was one to forget.
    """
    with optional_scope(session) as current:
        result = current.execute(
            text("""
                DELETE FROM library_artist_catalog_rejections
                WHERE artist_id = :artist_id AND dimension = :dimension
                  AND slug = :slug
            """),
            {"artist_id": artist_id, "dimension": dimension, "slug": slug},
        )
        return int(getattr(result, "rowcount", 0) or 0) > 0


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
        return int(getattr(result, "rowcount", 0) or 0)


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
            text(f"""
                UPDATE library_artist_catalog_facets
                SET active = {_ACTIVE_SQL},
                    updated_at = NOW()
                WHERE active IS DISTINCT FROM {_ACTIVE_SQL}
            """),
            {"allowed": allowed},
        )
        return int(getattr(result, "rowcount", 0) or 0)


def recompute_value_active(
    dimension: str,
    slug: str,
    active_by_dimension: Mapping[str, set[str]],
    *,
    session: Session,
) -> list[bool]:
    """Recompute ``active`` for the rows of one value; return the flags that changed.

    The suppressions change one value at a time, so only its rows are touched.
    """
    allowed = sorted(
        f"{dim}:{confidence}"
        for dim, confidences in active_by_dimension.items()
        for confidence in confidences
    )
    return list(
        session.execute(
            text(f"""
                UPDATE library_artist_catalog_facets
                SET active = {_ACTIVE_SQL},
                    updated_at = NOW()
                WHERE dimension = :dimension AND slug = :slug
                  AND active IS DISTINCT FROM {_ACTIVE_SQL}
                RETURNING active
            """),
            {"allowed": allowed, "dimension": dimension, "slug": slug},
        )
        .scalars()
        .all()
    )


def record_policy_change(
    active_by_dimension: Mapping[str, set[str]],
    *,
    catalog_version: str,
    summary: Mapping[str, object] | None = None,
    session: Session | None = None,
) -> dict:
    """Recompute ``active`` for the new policy and record it as one policy batch.

    In one transaction: every catalog row gets the ``active`` flag the new
    confidences give it, and an applied batch of kind ``policy`` stores how many
    rows turned active and inactive, plus ``summary``. A policy batch has no
    per-row changes and cannot be undone: setting the policy back undoes it.
    Returns the batch summary with ``batch_id``.
    """
    allowed = sorted(
        f"{dimension}:{confidence}"
        for dimension, confidences in active_by_dimension.items()
        for confidence in confidences
    )
    with optional_scope(session) as current:
        turned = (
            current.execute(
                text(f"""
                    UPDATE library_artist_catalog_facets
                    SET active = {_ACTIVE_SQL},
                        updated_at = NOW()
                    WHERE active IS DISTINCT FROM {_ACTIVE_SQL}
                    RETURNING active
                """),
                {"allowed": allowed},
            )
            .scalars()
            .all()
        )
        counts = {
            "turned_active": sum(1 for active in turned if active),
            "turned_inactive": sum(1 for active in turned if not active),
        }
        batch_id = create_batch("policy", "auto", catalog_version, session=current)
        result = apply_batch(
            batch_id,
            active_by_dimension=active_by_dimension,
            summary={**(summary or {}), **counts},
            session=current,
        )
        return {**result, "batch_id": batch_id}


__all__ = [
    "apply_batch",
    "clear_rejection",
    "create_batch",
    "delete_values",
    "recompute_value_active",
    "record_changes",
    "record_policy_change",
    "reevaluate_active",
    "reject",
    "set_state",
    "supersede_previewed",
    "undo_batch",
]
