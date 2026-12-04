"""Merge artist facet values while keeping historical spellings usable."""

from sqlalchemy import text

from crate.db.tx import optional_scope
from crate.genre_facets import GENRE_FACET_DIMENSIONS

_DIMENSIONS = GENRE_FACET_DIMENSIONS


class FacetValueMergeConflict(ValueError):
    """The selected facet values cannot be merged."""


def merge_artist_facet_values(
    dimension: str, source_slug: str, target_slug: str, *, session=None
) -> dict | None:
    dimension = str(dimension or "").strip().lower()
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

        return {
            "dimension": dimension,
            "source": {"slug": source_slug, "name": source["name"]},
            "target": {"slug": target_slug, "name": target["name"]},
        }


__all__ = ["FacetValueMergeConflict", "merge_artist_facet_values"]
