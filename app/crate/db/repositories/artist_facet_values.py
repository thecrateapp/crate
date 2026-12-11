"""Merge artist facet values while keeping historical spellings usable."""

from collections.abc import Mapping

from sqlalchemy import text

from crate.db.repositories.catalog_facets import (
    apply_batch,
    create_batch,
    recompute_value_active,
)
from crate.db.tx import optional_scope
from crate.genre_facets import GENRE_FACET_DIMENSIONS, require_stored_facet_dimension

_DIMENSIONS = GENRE_FACET_DIMENSIONS


class FacetValueMergeConflict(ValueError):
    """The selected facet values cannot be merged."""


def _merge_catalog_values(
    current,
    dimension: str,
    source_slug: str,
    target_slug: str,
    target_name: str,
    active_by_dimension: Mapping[str, set[str]] | None,
) -> tuple[dict, int | None]:
    """Carry what the catalog wrote under ``source_slug`` over to ``target_slug``.

    Catalog rows keep the higher confidence when the artist already has the
    target; rejections move across; a suppression moves unless the target has
    one (then the target's stays). With ``active_by_dimension`` the target's rows
    are recomputed and the change is recorded as one ``policy`` batch. The
    catalog keeps publishing the old spelling, so the next sweep writes it under
    the alias: nothing here needs undoing.
    """
    params = {
        "dimension": dimension,
        "source_slug": source_slug,
        "target_slug": target_slug,
        "target_name": target_name,
    }
    rows = int(
        current.execute(
            text("""
                SELECT COUNT(*) FROM library_artist_catalog_facets
                WHERE dimension = :dimension AND slug = :source_slug
            """),
            params,
        ).scalar_one()
    )
    rejections = int(
        current.execute(
            text("""
                SELECT COUNT(*) FROM library_artist_catalog_rejections
                WHERE dimension = :dimension AND slug = :source_slug
            """),
            params,
        ).scalar_one()
    )
    current.execute(
        text("""
            INSERT INTO library_artist_catalog_facets
                (artist_id, dimension, slug, name, confidence, sources, role,
                 label_mbid, active, catalog_version, batch_id, updated_at)
            SELECT artist_id, dimension, :target_slug, :target_name, confidence,
                   sources, role, label_mbid, active, catalog_version, batch_id,
                   updated_at
            FROM library_artist_catalog_facets
            WHERE dimension = :dimension AND slug = :source_slug
            ON CONFLICT (artist_id, dimension, slug) DO UPDATE
            SET confidence = EXCLUDED.confidence,
                sources = EXCLUDED.sources,
                role = EXCLUDED.role,
                label_mbid = EXCLUDED.label_mbid,
                active = EXCLUDED.active,
                catalog_version = EXCLUDED.catalog_version,
                batch_id = EXCLUDED.batch_id,
                updated_at = NOW()
            WHERE CASE EXCLUDED.confidence
                      WHEN 'high' THEN 3 WHEN 'medium' THEN 2 ELSE 1 END
                > CASE library_artist_catalog_facets.confidence
                      WHEN 'high' THEN 3 WHEN 'medium' THEN 2 ELSE 1 END
        """),
        params,
    )
    current.execute(
        text("""
            DELETE FROM library_artist_catalog_facets
            WHERE dimension = :dimension AND slug = :source_slug
        """),
        params,
    )
    current.execute(
        text("""
            INSERT INTO library_artist_catalog_rejections
                (artist_id, dimension, slug, rejected_at)
            SELECT artist_id, dimension, :target_slug, rejected_at
            FROM library_artist_catalog_rejections
            WHERE dimension = :dimension AND slug = :source_slug
            ON CONFLICT DO NOTHING
        """),
        params,
    )
    current.execute(
        text("""
            DELETE FROM library_artist_catalog_rejections
            WHERE dimension = :dimension AND slug = :source_slug
        """),
        params,
    )

    suppression = "none"
    if current.execute(
        text("""
            SELECT 1 FROM catalog_facet_suppressions
            WHERE dimension = :dimension AND slug = :source_slug
            FOR UPDATE
        """),
        params,
    ).first():
        target_has_one = current.execute(
            text("""
                SELECT 1 FROM catalog_facet_suppressions
                WHERE dimension = :dimension AND slug = :target_slug
            """),
            params,
        ).first()
        if target_has_one:
            suppression = "target_kept"
        else:
            current.execute(
                text("""
                    INSERT INTO catalog_facet_suppressions
                        (dimension, slug, mode, min_confidence, reason, created_by,
                         created_at, batch_id)
                    SELECT dimension, :target_slug, mode, min_confidence, reason,
                           created_by, created_at, batch_id
                    FROM catalog_facet_suppressions
                    WHERE dimension = :dimension AND slug = :source_slug
                """),
                params,
            )
            suppression = "moved"
        current.execute(
            text("""
                DELETE FROM catalog_facet_suppressions
                WHERE dimension = :dimension AND slug = :source_slug
            """),
            params,
        )

    summary = {
        "catalog_rows": rows,
        "rejections": rejections,
        "suppression": suppression,
    }
    if active_by_dimension is not None and (
        rows or rejections or suppression != "none"
    ):
        turned = recompute_value_active(
            dimension, target_slug, active_by_dimension, session=current
        )
        version = current.execute(
            text(
                "SELECT catalog_version FROM catalog_facet_batches "
                "ORDER BY id DESC LIMIT 1"
            )
        ).scalar_one_or_none()
        batch_id = create_batch("policy", "auto", version or "unknown", session=current)
        apply_batch(
            batch_id,
            active_by_dimension=active_by_dimension,
            summary={
                "merge": {
                    "dimension": dimension,
                    "from": source_slug,
                    "to": target_slug,
                    **summary,
                },
                "turned_active": sum(1 for active in turned if active),
                "turned_inactive": sum(1 for active in turned if not active),
            },
            session=current,
        )
        return summary, batch_id
    return summary, None


def merge_artist_facet_values(
    dimension: str,
    source_slug: str,
    target_slug: str,
    *,
    session=None,
    active_by_dimension: Mapping[str, set[str]] | None = None,
) -> dict | None:
    dimension = str(dimension or "").strip().lower()
    require_stored_facet_dimension(dimension)
    source_slug = str(source_slug or "").strip().lower()
    target_slug = str(target_slug or "").strip().lower()
    if dimension not in _DIMENSIONS or not source_slug or not target_slug:
        raise FacetValueMergeConflict("Choose a valid facet dimension and values.")
    if source_slug == target_slug:
        raise FacetValueMergeConflict("Choose a different value to keep.")

    with optional_scope(session) as current:
        current.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('artist-facet-value-merge'))")
        )
        rows = {
            row["slug"]: row
            for row in current.execute(
                text("""
                    SELECT id, dimension, slug, name
                    FROM genre_taxonomy_facet_values
                    WHERE dimension = :dimension AND slug IN (:source, :target)
                    ORDER BY id FOR UPDATE
                """),
                {"dimension": dimension, "source": source_slug, "target": target_slug},
            ).mappings()
        }
        source = rows.get(source_slug)
        target = rows.get(target_slug)
        if source is None or target is None:
            return None

        params = {
            "dimension": dimension,
            "source_id": source["id"],
            "source_slug": source_slug,
            "source_name": source["name"],
            "target_id": target["id"],
            "target_slug": target_slug,
            "target_name": target["name"],
        }
        current.execute(
            text("""
            INSERT INTO library_artist_facets (
                artist_id, dimension, slug, name, confidence, rationale,
                provenance, provenance_model, updated_at
            )
            SELECT artist_id, dimension, :target_slug, :target_name,
                   confidence, rationale, provenance, provenance_model, NOW()
            FROM library_artist_facets
            WHERE dimension = :dimension AND slug = :source_slug
            ON CONFLICT (artist_id, dimension, slug) DO UPDATE SET
                confidence = CASE
                    WHEN library_artist_facets.confidence = 'high'
                      OR EXCLUDED.confidence = 'high' THEN 'high'
                    WHEN library_artist_facets.confidence = 'medium'
                      OR EXCLUDED.confidence = 'medium' THEN 'medium'
                    ELSE 'low'
                END,
                provenance = CASE
                    WHEN library_artist_facets.provenance = 'legacy'
                    THEN EXCLUDED.provenance
                    ELSE library_artist_facets.provenance
                END,
                provenance_model = COALESCE(
                    library_artist_facets.provenance_model,
                    EXCLUDED.provenance_model
                ),
                rationale = CASE
                    WHEN library_artist_facets.rationale = ''
                    THEN EXCLUDED.rationale
                    WHEN EXCLUDED.rationale = ''
                      OR library_artist_facets.rationale = EXCLUDED.rationale
                    THEN library_artist_facets.rationale
                    ELSE library_artist_facets.rationale || E'\\n' || EXCLUDED.rationale
                END,
                updated_at = NOW()
        """),
            params,
        )
        current.execute(
            text("""
            DELETE FROM library_artist_facets
            WHERE dimension = :dimension AND slug = :source_slug
        """),
            params,
        )

        for relation_table in (
            "genre_taxonomy_raw_tag_facets",
            "genre_taxonomy_node_facets",
        ):
            current.execute(
                text(f"""
                INSERT INTO {relation_table} (genre_id, facet_id)
                SELECT genre_id, :target_id
                FROM {relation_table}
                WHERE facet_id = :source_id
                ON CONFLICT DO NOTHING
            """),
                params,
            )
            current.execute(
                text(f"""
                DELETE FROM {relation_table} WHERE facet_id = :source_id
            """),
                params,
            )

        current.execute(
            text("""
            UPDATE genre_taxonomy_facet_aliases
            SET facet_id = :target_id
            WHERE facet_id = :source_id
        """),
            params,
        )
        alias_conflict = current.execute(
            text("""
            SELECT facet_id FROM genre_taxonomy_facet_aliases
            WHERE dimension = :dimension AND alias_slug = :source_slug
        """),
            params,
        ).scalar_one_or_none()
        if alias_conflict is not None and int(alias_conflict) != int(target["id"]):
            raise FacetValueMergeConflict(
                "This spelling already points to another canonical facet."
            )
        current.execute(
            text("""
            INSERT INTO genre_taxonomy_facet_aliases
                (dimension, alias_slug, alias_name, facet_id)
            VALUES (:dimension, :source_slug, :source_name, :target_id)
            ON CONFLICT (dimension, alias_slug) DO UPDATE
            SET facet_id = EXCLUDED.facet_id,
                alias_name = EXCLUDED.alias_name
        """),
            params,
        )
        current.execute(
            text("""
            DELETE FROM genre_taxonomy_facet_values WHERE id = :source_id
        """),
            params,
        )

        catalog, batch_id = _merge_catalog_values(
            current,
            dimension,
            source_slug,
            target_slug,
            target["name"],
            active_by_dimension,
        )
        return {
            "dimension": dimension,
            "source": {"slug": source_slug, "name": source["name"]},
            "target": {"slug": target_slug, "name": target["name"]},
            "catalog": catalog,
            "batch_id": batch_id,
        }


__all__ = ["FacetValueMergeConflict", "merge_artist_facet_values"]
