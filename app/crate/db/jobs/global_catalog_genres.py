"""Attributed genre assertions for the canonical global catalog."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import text

from crate.db.queries.federation_visibility import clear_hidden_peer_cache
from crate.genre_taxonomy import (
    CORE_TAXONOMY_ID,
    get_core_taxonomy_descriptor,
    slugify_genre,
)

_MAX_ASSERTION_WEIGHT = 1.0


def normalize_genre_assertions(assertions: Iterable[Any]) -> list[dict[str, Any]]:
    """Normalize typed or legacy source genre evidence without resolving it."""
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()
    for candidate in assertions:
        if isinstance(candidate, str):
            payload: dict[str, Any] = {"raw_label": candidate}
        elif isinstance(candidate, dict):
            payload = candidate
        else:
            continue

        raw_label = (
            str(
                payload.get("raw_label")
                or payload.get("label")
                or payload.get("name")
                or ""
            )
            .strip()
            .lower()
        )
        if not raw_label:
            continue
        genre_uid = (
            str(
                payload.get("global_genre_uid") or payload.get("genre_uid") or ""
            ).strip()
            or None
        )
        dedupe_key = (raw_label, genre_uid)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        taxonomy = payload.get("taxonomy")
        taxonomy = taxonomy if isinstance(taxonomy, dict) else {}
        normalized.append(
            {
                "raw_label": raw_label,
                "global_genre_uid": genre_uid,
                "taxonomy_id": str(
                    taxonomy.get("id") or payload.get("taxonomy_id") or CORE_TAXONOMY_ID
                ).strip()
                or CORE_TAXONOMY_ID,
                "taxonomy_version": str(
                    taxonomy.get("version") or payload.get("taxonomy_version") or ""
                ).strip()
                or None,
                "taxonomy_digest": str(
                    taxonomy.get("digest") or payload.get("taxonomy_digest") or ""
                ).strip()
                or None,
                "weight": _bounded(payload.get("weight"), default=1.0),
                "confidence": _bounded(payload.get("confidence"), default=1.0),
                "is_direct": bool(payload.get("is_direct", True)),
            }
        )
    return normalized


def project_source_genre_assertions(
    session,
    *,
    source_id: int,
    entity_type: str,
    global_entity_uid: str,
    source_kind: str,
    source_revision: str | None,
    assertions: Iterable[Any],
) -> None:
    """Replace one source's genre evidence and refresh just its entity aggregate."""
    session.execute(
        text(
            """
            UPDATE global_catalog_genre_assertions
            SET invalidated_at = NOW()
            WHERE source_id = :source_id
              AND invalidated_at IS NULL
            """
        ),
        {"source_id": source_id},
    )

    for assertion in normalize_genre_assertions(assertions):
        resolved = _resolve_assertion(
            session,
            assertion=assertion,
            source_kind=source_kind,
        )
        session.execute(
            text(
                """
                INSERT INTO global_catalog_genre_assertions (
                    source_id,
                    global_genre_uid,
                    taxonomy_id,
                    taxonomy_version,
                    taxonomy_digest,
                    raw_label,
                    mapping_method,
                    confidence,
                    weight,
                    is_direct,
                    source_revision
                )
                VALUES (
                    :source_id,
                    CAST(:global_genre_uid AS uuid),
                    :taxonomy_id,
                    :taxonomy_version,
                    :taxonomy_digest,
                    :raw_label,
                    :mapping_method,
                    :confidence,
                    :weight,
                    :is_direct,
                    :source_revision
                )
                """
            ),
            {
                "source_id": source_id,
                "global_genre_uid": resolved["global_genre_uid"],
                "taxonomy_id": assertion["taxonomy_id"],
                "taxonomy_version": assertion["taxonomy_version"],
                "taxonomy_digest": assertion["taxonomy_digest"],
                "raw_label": assertion["raw_label"],
                "mapping_method": resolved["mapping_method"],
                "confidence": assertion["confidence"],
                "weight": assertion["weight"],
                "is_direct": assertion["is_direct"],
                "source_revision": source_revision,
            },
        )

    recompute_entity_genre_memberships(
        session,
        entity_type=entity_type,
        global_entity_uid=global_entity_uid,
    )


def recompute_entity_genre_memberships(
    session,
    *,
    entity_type: str,
    global_entity_uid: str,
) -> None:
    """Rebuild only the direct genre rows for one canonical entity."""
    _recompute_genre_memberships(session, [(entity_type, global_entity_uid)])


def _recompute_genre_memberships(session, entities) -> None:
    if not entities:
        return
    params = {
        "entity_types": [entity_type for entity_type, _ in entities],
        "entity_uids": [str(uid) for _, uid in entities],
    }
    session.execute(
        text(
            """
            DELETE FROM global_catalog_entity_genres membership
            USING unnest(CAST(:entity_types AS text[]), CAST(:entity_uids AS uuid[]))
                AS affected(entity_type, global_entity_uid)
            WHERE membership.entity_type = affected.entity_type
              AND membership.global_entity_uid = affected.global_entity_uid
            """
        ),
        params,
    )
    session.execute(
        text(
            """
            INSERT INTO global_catalog_entity_genres (
                entity_type,
                global_entity_uid,
                global_genre_uid,
                direct_score,
                aggregate_score,
                supporting_source_count,
                supporting_node_count,
                preferred_for_display,
                computed_at
            )
            SELECT
                source.entity_type,
                source.global_entity_uid,
                assertion.global_genre_uid,
                LEAST(
                    1.0,
                    SUM(
                        CASE WHEN assertion.is_direct
                            THEN assertion.weight * assertion.confidence
                            ELSE 0
                        END
                    )
                ) AS direct_score,
                LEAST(1.0, SUM(assertion.weight * assertion.confidence))
                    AS aggregate_score,
                COUNT(DISTINCT source.id)::integer AS supporting_source_count,
                COUNT(DISTINCT COALESCE(source.node_uid::text, 'local'))::integer
                    AS supporting_node_count,
                BOOL_OR(source.preferred_for_display) AS preferred_for_display,
                NOW()
            FROM global_catalog_genre_assertions assertion
            JOIN global_catalog_sources source ON source.id = assertion.source_id
            JOIN unnest(CAST(:entity_types AS text[]), CAST(:entity_uids AS uuid[]))
                AS affected(entity_type, global_entity_uid)
              ON source.entity_type = affected.entity_type
             AND source.global_entity_uid = affected.global_entity_uid
            WHERE source.source_deleted_at IS NULL
              AND NOT source.source_stale
              AND assertion.invalidated_at IS NULL
              AND assertion.global_genre_uid IS NOT NULL
            GROUP BY source.entity_type, source.global_entity_uid, assertion.global_genre_uid
            """
        ),
        params,
    )


def remap_catalog_genre_assertions(session, source_uid, target_uid) -> None:
    """Reassign live evidence for a merged genre and retain its assertion history."""
    # Projectors lock this table on their initial assertion UPDATE, before alias lookup.
    session.execute(
        text("LOCK TABLE global_catalog_genre_assertions IN SHARE ROW EXCLUSIVE MODE")
    )
    entities = session.execute(
        text(
            """
            WITH retired AS (
                UPDATE global_catalog_genre_assertions
                SET invalidated_at = NOW()
                WHERE global_genre_uid = :source_uid AND invalidated_at IS NULL
                RETURNING *
            ), remapped AS (
                INSERT INTO global_catalog_genre_assertions (
                    source_id, global_genre_uid, taxonomy_id, taxonomy_version,
                    taxonomy_digest, raw_label, mapping_method, confidence,
                    weight, is_direct, source_revision
                )
                SELECT source_id, :target_uid, taxonomy_id, taxonomy_version,
                       taxonomy_digest, raw_label, mapping_method, confidence,
                       weight, is_direct, source_revision
                FROM retired
                ON CONFLICT DO NOTHING
            )
            SELECT source.entity_type, source.global_entity_uid
            FROM retired
            JOIN global_catalog_sources source ON source.id = retired.source_id
            UNION
            SELECT entity_type, global_entity_uid
            FROM global_catalog_entity_genres
            WHERE global_genre_uid = :source_uid
            """
        ),
        {"source_uid": source_uid, "target_uid": target_uid},
    ).all()
    _recompute_genre_memberships(session, entities)


def repair_stale_alias_assertions(session) -> dict[str, int]:
    """Invalidate removed alias mappings and rebuild only affected memberships."""
    session.execute(
        text(
            """
            SELECT pg_advisory_xact_lock(
                hashtextextended('crate:repair-stale-genre-aliases', 0)
            )
            """
        )
    )
    session.execute(
        text(
            """
            CREATE TEMP TABLE crate_stale_genre_alias_assertions
            ON COMMIT DROP AS
            SELECT
                assertion.id AS assertion_id,
                source.entity_type,
                source.global_entity_uid
            FROM global_catalog_genre_assertions assertion
            JOIN global_catalog_sources source ON source.id = assertion.source_id
            WHERE assertion.invalidated_at IS NULL
              AND assertion.global_genre_uid IS NOT NULL
              AND assertion.mapping_method IN ('local_alias', 'receiver_mapping')
              AND source.source_deleted_at IS NULL
              AND NOT source.source_stale
              AND NOT EXISTS (
                  SELECT 1
                  FROM genre_taxonomy_nodes node
                  WHERE node.taxonomy_id = :taxonomy_id
                    AND node.global_genre_uid = assertion.global_genre_uid
                    AND (
                        node.slug = trim(
                            both '-' from regexp_replace(
                                lower(assertion.raw_label),
                                '[^a-z0-9]+',
                                '-',
                                'g'
                            )
                        )
                        OR EXISTS (
                            SELECT 1
                            FROM genre_taxonomy_aliases alias
                            WHERE alias.genre_id = node.id
                              AND (
                                  alias.alias_slug = trim(
                                      both '-' from regexp_replace(
                                          lower(assertion.raw_label),
                                          '[^a-z0-9]+',
                                          '-',
                                          'g'
                                      )
                                  )
                                  OR lower(alias.alias_name) = lower(assertion.raw_label)
                              )
                        )
                    )
              )
            """
        ),
        {"taxonomy_id": CORE_TAXONOMY_ID},
    )
    counts = (
        session.execute(
            text(
                """
                SELECT
                    COUNT(*)::integer AS assertion_count,
                    COUNT(DISTINCT (entity_type, global_entity_uid))::integer
                        AS affected_entity_count
                FROM crate_stale_genre_alias_assertions
                """
            )
        )
        .mappings()
        .one()
    )
    assertion_count = int(counts["assertion_count"] or 0)
    affected_entity_count = int(counts["affected_entity_count"] or 0)
    if assertion_count == 0:
        return {"assertions": 0, "entities": 0}

    session.execute(
        text(
            """
            UPDATE global_catalog_genre_assertions assertion
            SET invalidated_at = NOW()
            FROM crate_stale_genre_alias_assertions stale
            WHERE assertion.id = stale.assertion_id
              AND assertion.invalidated_at IS NULL
            """
        )
    )
    session.execute(
        text(
            """
            DELETE FROM global_catalog_entity_genres membership
            USING (
                SELECT DISTINCT entity_type, global_entity_uid
                FROM crate_stale_genre_alias_assertions
            ) affected
            WHERE membership.entity_type = affected.entity_type
              AND membership.global_entity_uid = affected.global_entity_uid
            """
        )
    )
    session.execute(
        text(
            """
            INSERT INTO global_catalog_entity_genres (
                entity_type,
                global_entity_uid,
                global_genre_uid,
                direct_score,
                aggregate_score,
                supporting_source_count,
                supporting_node_count,
                preferred_for_display,
                computed_at
            )
            SELECT
                source.entity_type,
                source.global_entity_uid,
                assertion.global_genre_uid,
                LEAST(
                    1.0,
                    SUM(
                        CASE WHEN assertion.is_direct
                            THEN assertion.weight * assertion.confidence
                            ELSE 0
                        END
                    )
                ) AS direct_score,
                LEAST(1.0, SUM(assertion.weight * assertion.confidence))
                    AS aggregate_score,
                COUNT(DISTINCT source.id)::integer AS supporting_source_count,
                COUNT(DISTINCT COALESCE(source.node_uid::text, 'local'))::integer
                    AS supporting_node_count,
                BOOL_OR(source.preferred_for_display) AS preferred_for_display,
                NOW()
            FROM global_catalog_genre_assertions assertion
            JOIN global_catalog_sources source ON source.id = assertion.source_id
            JOIN (
                SELECT DISTINCT entity_type, global_entity_uid
                FROM crate_stale_genre_alias_assertions
            ) affected
              ON affected.entity_type = source.entity_type
             AND affected.global_entity_uid = source.global_entity_uid
            WHERE assertion.invalidated_at IS NULL
              AND assertion.global_genre_uid IS NOT NULL
              AND source.source_deleted_at IS NULL
              AND NOT source.source_stale
            GROUP BY
                source.entity_type,
                source.global_entity_uid,
                assertion.global_genre_uid
            ON CONFLICT (entity_type, global_entity_uid, global_genre_uid)
            DO UPDATE SET
                direct_score = EXCLUDED.direct_score,
                aggregate_score = EXCLUDED.aggregate_score,
                supporting_source_count = EXCLUDED.supporting_source_count,
                supporting_node_count = EXCLUDED.supporting_node_count,
                preferred_for_display = EXCLUDED.preferred_for_display,
                computed_at = EXCLUDED.computed_at
            """
        )
    )
    return {
        "assertions": assertion_count,
        "entities": affected_entity_count,
    }


def refresh_global_catalog_genre_snapshots() -> None:
    """Publish matching taxonomy and global genre-list snapshots for Go reads.

    The snapshot outlives this process's hidden-peer memo, so it is built
    from the current leases, not from a set memoised before a transition.
    """
    from crate.db.queries.global_catalog import list_global_catalog_genres
    from crate.db.ui_snapshot_writes import upsert_ui_snapshot

    clear_hidden_peer_cache()
    descriptor = get_core_taxonomy_descriptor()
    taxonomy = {
        "id": descriptor["taxonomy_id"],
        "version": descriptor["version"],
        "digest": descriptor["digest"],
    }
    upsert_ui_snapshot(
        "global-catalog-taxonomy",
        CORE_TAXONOMY_ID,
        {"taxonomy": taxonomy},
        stale_after_seconds=300,
    )
    upsert_ui_snapshot(
        "global-catalog-genres",
        CORE_TAXONOMY_ID,
        {
            "taxonomy": taxonomy,
            "items": list_global_catalog_genres(),
        },
        stale_after_seconds=300,
    )


def _resolve_assertion(
    session,
    *,
    assertion: dict[str, Any],
    source_kind: str,
) -> dict[str, str | None]:
    descriptor = get_core_taxonomy_descriptor()
    declared_core = _is_matching_core_descriptor(assertion, descriptor)
    declared_uid = assertion["global_genre_uid"]
    if declared_core and declared_uid and _core_genre_exists(session, declared_uid):
        return {
            "global_genre_uid": declared_uid,
            "mapping_method": "declared_core",
        }

    mapped_uid = _lookup_local_core_genre(session, assertion["raw_label"])
    if mapped_uid:
        return {
            "global_genre_uid": mapped_uid,
            "mapping_method": (
                "local_alias" if source_kind == "local" else "receiver_mapping"
            ),
        }
    return {"global_genre_uid": None, "mapping_method": "unmapped"}


def _is_matching_core_descriptor(
    assertion: dict[str, Any], descriptor: dict[str, Any]
) -> bool:
    return (
        assertion["taxonomy_id"] == descriptor["taxonomy_id"]
        and assertion["taxonomy_version"] == descriptor["version"]
        and assertion["taxonomy_digest"] == descriptor["digest"]
    )


def _core_genre_exists(session, global_genre_uid: str) -> bool:
    return bool(
        session.execute(
            text(
                """
                SELECT 1
                FROM genre_taxonomy_nodes
                WHERE taxonomy_id = :taxonomy_id
                  AND global_genre_uid = CAST(:global_genre_uid AS uuid)
                """
            ),
            {
                "taxonomy_id": CORE_TAXONOMY_ID,
                "global_genre_uid": global_genre_uid,
            },
        ).first()
    )


def _lookup_local_core_genre(session, raw_label: str) -> str | None:
    normalized_slug = slugify_genre(raw_label)
    if not normalized_slug:
        return None
    row = (
        session.execute(
            text(
                """
                SELECT node.global_genre_uid::text AS global_genre_uid
                FROM genre_taxonomy_nodes node
                LEFT JOIN genre_taxonomy_aliases alias
                  ON alias.genre_id = node.id
                 AND alias.origin <> 'legacy'
                WHERE node.taxonomy_id = :taxonomy_id
                  AND (
                    node.slug = :normalized_slug
                    OR alias.alias_slug = :normalized_slug
                    OR alias.alias_name = :raw_label
                  )
                ORDER BY node.origin = 'core' DESC, node.id
                LIMIT 1
                """
            ),
            {
                "taxonomy_id": CORE_TAXONOMY_ID,
                "normalized_slug": normalized_slug,
                "raw_label": raw_label,
            },
        )
        .mappings()
        .first()
    )
    return str(row["global_genre_uid"]) if row else None


def _bounded(value: Any, *, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    return max(0.0, min(_MAX_ASSERTION_WEIGHT, parsed))
