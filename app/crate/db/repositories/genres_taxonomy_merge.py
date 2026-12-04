"""Merge a local taxonomy genre into an existing canonical node."""

from sqlalchemy import text

from crate.db.domain_events import append_domain_event
from crate.db.jobs.genre_taxonomy import assign_genre_alias_in_session
from crate.db.jobs.global_catalog_genres import remap_catalog_genre_assertions
from crate.db.tx import optional_scope
from crate.genre_taxonomy import invalidate_runtime_taxonomy_cache_after_commit


class GenreTaxonomyMergeConflict(ValueError):
    """The selected genres cannot be merged."""


def merge_genre_taxonomy_nodes(
    source_slug: str, target_slug: str, *, session=None
) -> dict | None:
    if source_slug == target_slug:
        raise GenreTaxonomyMergeConflict("Choose a different genre as the destination.")

    with optional_scope(session) as current:
        current.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('genre-taxonomy-merge'))")
        )
        nodes = {
            row["slug"]: row
            for row in current.execute(
                text(
                    """
                    SELECT * FROM genre_taxonomy_nodes
                    WHERE slug IN (:source_slug, :target_slug)
                    ORDER BY id FOR UPDATE
                    """
                ),
                {"source_slug": source_slug, "target_slug": target_slug},
            ).mappings()
        }
        source = nodes.get(source_slug)
        target = nodes.get(target_slug)
        if target is None:
            return None

        result = {"ok": True, "source_slug": source_slug, "target_slug": target_slug}
        if source is None:
            already_merged = current.execute(
                text(
                    """
                    SELECT 1 FROM genre_taxonomy_aliases
                    WHERE alias_slug = :source_slug AND genre_id = :target_id
                      AND origin = 'manual'
                    """
                ),
                {"source_slug": source_slug, "target_id": target["id"]},
            ).scalar_one_or_none()
            return result if already_merged else None
        if source["origin"] != "overlay":
            raise GenreTaxonomyMergeConflict(
                "A core taxonomy genre cannot be merged into another genre."
            )

        ids = {"source_id": source["id"], "target_id": target["id"]}
        _move_genre_relations(current, ids)
        current.execute(
            text(
                """
                UPDATE genre_taxonomy_aliases SET genre_id = :target_id
                WHERE genre_id = :source_id
                """
            ),
            ids,
        )
        assign_genre_alias_in_session(
            current, source_slug.replace("-", " "), target_slug, confidence=1.0
        )
        current.execute(
            text(
                """
                UPDATE entity_identity_keys
                SET entity_uid = :target_uid, is_primary = FALSE
                WHERE entity_type = 'genre_taxonomy' AND entity_uid = :source_uid
                """
            ),
            {
                "source_uid": source["entity_uid"],
                "target_uid": target["entity_uid"] or target["global_genre_uid"],
            },
        )
        _move_node_facets(current, ids)
        current.execute(
            text("DELETE FROM genre_taxonomy_nodes WHERE id = :source_id"), ids
        )
        _fill_target_metadata(current, source, target["id"])
        remap_catalog_genre_assertions(
            current, source["global_genre_uid"], target["global_genre_uid"]
        )
        append_domain_event(
            "genre.taxonomy.merged",
            {"source_slug": source_slug, "target_slug": target_slug},
            scope="global_catalog",
            subject_key=target_slug,
            session=current,
        )
        invalidate_runtime_taxonomy_cache_after_commit(current)
        return result


def _move_genre_relations(session, ids: dict) -> None:
    session.execute(
        text(
            """
            WITH moved AS (
                DELETE FROM genre_taxonomy_edges
                WHERE source_genre_id = :source_id OR target_genre_id = :source_id
                RETURNING
                    CASE WHEN source_genre_id = :source_id
                         THEN :target_id ELSE source_genre_id END AS source_id,
                    CASE WHEN target_genre_id = :source_id
                         THEN :target_id ELSE target_genre_id END AS target_id,
                    relation_type, weight, source, confidence, evidence_json,
                    created_by, locked, updated_at
            )
            INSERT INTO genre_taxonomy_edges (
                source_genre_id, target_genre_id, relation_type, weight, source,
                confidence, evidence_json, created_by, locked, updated_at
            )
            SELECT source_id, target_id, relation_type, weight, source,
                   confidence, evidence_json, created_by, locked, updated_at
            FROM moved
            WHERE source_id <> target_id
            ON CONFLICT DO NOTHING
            """
        ),
        ids,
    )
    creates_parent_cycle = session.execute(
        text(
            """
            WITH RECURSIVE parents(id) AS (
                SELECT target_genre_id FROM genre_taxonomy_edges
                WHERE source_genre_id = :target_id AND relation_type = 'parent'
                UNION
                SELECT edge.target_genre_id
                FROM parents JOIN genre_taxonomy_edges edge
                  ON edge.source_genre_id = parents.id
                WHERE edge.relation_type = 'parent'
            )
            SELECT EXISTS (SELECT 1 FROM parents WHERE id = :target_id)
            """
        ),
        ids,
    ).scalar_one()
    if creates_parent_cycle:
        raise GenreTaxonomyMergeConflict(
            "This merge would create a cycle in the parent genre hierarchy."
        )


def _move_node_facets(session, ids: dict) -> None:
    """Keep the source's facets; deleting the node cascades its facet rows."""
    session.execute(
        text(
            """
            INSERT INTO genre_taxonomy_node_facets (genre_id, facet_id)
            SELECT :target_id, facet_id
            FROM genre_taxonomy_node_facets
            WHERE genre_id = :source_id
            ON CONFLICT DO NOTHING
            """
        ),
        ids,
    )


def _fill_target_metadata(session, source, target_id: int) -> None:
    session.execute(
        text(
            """
            UPDATE genre_taxonomy_nodes
            SET description = COALESCE(NULLIF(description, ''), :description),
                external_description_source =
                    CASE WHEN external_description = ''
                         THEN :external_description_source ELSE external_description_source END,
                external_description = COALESCE(NULLIF(external_description, ''), :external_description),
                musicbrainz_mbid = COALESCE(musicbrainz_mbid, :musicbrainz_mbid),
                wikidata_entity_id = COALESCE(wikidata_entity_id, :wikidata_entity_id),
                wikidata_url = COALESCE(wikidata_url, :wikidata_url),
                cover_path = COALESCE(cover_path, :cover_path),
                eq_reasoning = CASE WHEN eq_gains IS NULL
                                    AND CAST(:eq_gains AS double precision[]) IS NOT NULL
                                    THEN :eq_reasoning ELSE eq_reasoning END,
                eq_gains = COALESCE(eq_gains, :eq_gains)
            WHERE id = :target_id
            """
        ),
        {
            key: source[key]
            for key in (
                "description",
                "external_description",
                "external_description_source",
                "musicbrainz_mbid",
                "wikidata_entity_id",
                "wikidata_url",
                "cover_path",
                "eq_gains",
                "eq_reasoning",
            )
        }
        | {"target_id": target_id},
    )


__all__ = ["GenreTaxonomyMergeConflict", "merge_genre_taxonomy_nodes"]
