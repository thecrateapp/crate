from __future__ import annotations

import json

from sqlalchemy import text

from crate.db.repositories.genre_facet_values import (
    FacetAssignmentConflict,
    require_facet_revision,
    select_assigned_facets,
)
from crate.db.jobs.genre_taxonomy import assign_genre_alias_in_session
from crate.db.tx import optional_scope
from crate.genre_facets import normalize_genre_facets
from crate.genre_taxonomy import invalidate_runtime_taxonomy_cache_after_commit


def update_raw_genre_classification(
    slug: str,
    classification: str,
    facets: list[dict] | None = None,
    *,
    expected_revision: str | None = None,
    session=None,
) -> dict | None:
    """Classify an unmapped library tag without changing its genre assignments."""

    canonical_slug = (slug or "").strip().lower()
    normalized_classification = (classification or "").strip().lower()
    if normalized_classification not in {"genre", "facet", "hybrid", "ignore"}:
        raise ValueError("Unsupported raw genre classification")
    normalized_facets = normalize_genre_facets(facets)
    if normalized_classification not in {"facet", "hybrid"} and normalized_facets:
        raise ValueError("Only facet and hybrid classifications can have facet values")
    if normalized_classification in {"facet", "hybrid"} and not normalized_facets:
        raise ValueError("Facet and hybrid classifications require at least one facet")
    if not canonical_slug:
        return None

    with optional_scope(session) as current:
        row = (
            current.execute(
                text(
                    """
                SELECT
                    g.id,
                    EXISTS (
                        SELECT 1 FROM genre_taxonomy_aliases alias
                        WHERE alias.alias_slug = g.slug
                           OR LOWER(TRIM(alias.alias_name)) = LOWER(TRIM(g.name))
                    ) AS is_mapped
                FROM genres g
                WHERE LOWER(g.slug) = :slug
                FOR UPDATE OF g
                """
                ),
                {"slug": canonical_slug},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        if row["is_mapped"] and normalized_classification != "hybrid":
            raise ValueError("Mapped raw genres can only use hybrid classification")
        if not row["is_mapped"] and normalized_classification == "hybrid":
            raise ValueError("Hybrid raw genres require a canonical genre alias")

        genre_id = int(row["id"])
        if expected_revision is not None:
            current_class = current.execute(
                text(
                    "SELECT classification FROM genre_taxonomy_raw_tag_classifications WHERE genre_id = :id"
                ),
                {"id": genre_id},
            ).scalar_one_or_none()
            if current_class != "hybrid":
                raise FacetAssignmentConflict(
                    "This tag is no longer classified as hybrid."
                )
            require_facet_revision(current, genre_id, expected_revision, hybrid=True)
        current.execute(
            text(
                """
                INSERT INTO genre_taxonomy_raw_tag_classifications (
                    genre_id, classification, updated_at
                ) VALUES (:genre_id, :classification, NOW())
                ON CONFLICT (genre_id) DO UPDATE
                SET classification = EXCLUDED.classification,
                    updated_at = NOW()
                """
            ),
            {"genre_id": genre_id, "classification": normalized_classification},
        )

        facets_json = json.dumps(normalized_facets, separators=(",", ":"))
        if normalized_facets:
            current.execute(
                text(
                    """
                    INSERT INTO genre_taxonomy_facet_values (dimension, slug, name)
                    SELECT incoming.dimension, incoming.slug, incoming.name
                    FROM jsonb_to_recordset(CAST(:facets AS JSONB))
                        AS incoming(dimension TEXT, slug TEXT, name TEXT)
                    ON CONFLICT (dimension, slug) DO NOTHING
                    """
                ),
                {"facets": facets_json},
            )
        current.execute(
            text(
                "DELETE FROM genre_taxonomy_raw_tag_facets WHERE genre_id = :genre_id"
            ),
            {"genre_id": genre_id},
        )
        if normalized_facets:
            current.execute(
                text(
                    """
                    INSERT INTO genre_taxonomy_raw_tag_facets (genre_id, facet_id)
                    SELECT :genre_id, value.id
                    FROM jsonb_to_recordset(CAST(:facets AS JSONB))
                        AS incoming(dimension TEXT, slug TEXT, name TEXT)
                    JOIN genre_taxonomy_facet_values value
                      ON value.dimension = incoming.dimension
                     AND value.slug = incoming.slug
                    ON CONFLICT (genre_id, facet_id) DO NOTHING
                    """
                ),
                {"genre_id": genre_id, "facets": facets_json},
            )
        saved_facets = select_assigned_facets(current, genre_id, hybrid=True)
        invalidate_runtime_taxonomy_cache_after_commit(current)

    return {
        "slug": canonical_slug,
        "classification": normalized_classification,
        "facets": saved_facets,
    }


def clear_raw_genre_classification(slug: str, *, session=None) -> None:
    """Remove facet classification after the raw tag becomes a genre alias."""

    canonical_slug = (slug or "").strip().lower()
    if not canonical_slug:
        return
    with optional_scope(session) as current:
        current.execute(
            text(
                """
                WITH locked_tag AS (
                    SELECT id FROM genres WHERE LOWER(slug) = :slug FOR UPDATE
                )
                DELETE FROM genre_taxonomy_raw_tag_classifications classification
                USING locked_tag
                WHERE classification.genre_id = locked_tag.id
                """
            ),
            {"slug": canonical_slug},
        )


def apply_hybrid_tag_mapping(
    slug: str,
    canonical_slug: str,
    aliases: list[str],
    facets: list[dict],
    *,
    session=None,
) -> dict:
    """Apply a hybrid tag's aliases and facets atomically."""
    with optional_scope(session) as current:
        applied_aliases: list[str] = []
        skipped_aliases: list[str] = []
        for alias in aliases:
            if assign_genre_alias_in_session(current, alias, canonical_slug):
                applied_aliases.append(alias)
            else:
                skipped_aliases.append(alias)
        if not applied_aliases:
            raise ValueError("No raw tag alias was applied")
        result = update_raw_genre_classification(
            slug, "hybrid", facets, session=current
        )
        if result is None:
            raise ValueError("Raw genre tag not found")
        return {
            **result,
            "applied_aliases": applied_aliases,
            "skipped_aliases": skipped_aliases,
        }


__all__ = [
    "apply_hybrid_tag_mapping",
    "clear_raw_genre_classification",
    "update_raw_genre_classification",
]
