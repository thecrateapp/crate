"""Persistence for curator-approved, artist-specific facets."""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.queries.entities import EntityKind
from crate.db.repositories.catalog_facets import delete_values, reject
from crate.db.tx import optional_scope
from crate.genre_facets import (
    ENTITY_FACET_DIMENSIONS,
    MAX_ARTIST_FACETS,
    STORED_ARTIST_FACET_DIMENSIONS,
    require_stored_facet_dimension,
    slugify_facet,
)

_CONFIDENCE = frozenset({"high", "medium", "low"})


_PROVENANCE = frozenset({"manual", "ai_inference", "legacy"})


def replace_artist_facets(
    artist_id: int,
    facets: list[dict],
    *,
    provenance: str = "manual",
    provenance_model: str | None = None,
    session: Session | None = None,
) -> list[dict]:
    """Replace an artist's approved facets; an empty list clears them.

    ``provenance``/``provenance_model`` are defaults; a facet dict may carry its
    own ``provenance`` and ``provenance_model`` (e.g. AI-proposed values next
    to values the curator typed). A value the artist already has (same
    dimension and slug) is kept as it was approved: its stored name,
    confidence, rationale, provenance and model win over the ones given, so
    approving it again, from whatever origin, never rewrites how it was
    curated. Values left out are deleted.
    """
    normalized = []
    seen = set()
    for facet in facets:
        dimension = str(facet.get("type") or "").strip().lower()
        require_stored_facet_dimension(dimension)
        value = " ".join(str(facet.get("value") or "").lower().split())
        slug = slugify_facet(value)
        confidence = str(facet.get("confidence") or "medium").lower()
        rationale = " ".join(str(facet.get("rationale") or "").split())[:240]
        facet_provenance = str(facet.get("provenance") or provenance)
        facet_model = (
            facet.get("provenance_model")
            if "provenance_model" in facet
            else provenance_model
        )
        key = (dimension, slug)
        if (
            dimension not in STORED_ARTIST_FACET_DIMENSIONS
            or not value
            or len(value) > 100
            or not slug
        ):
            raise ValueError(
                "Invalid artist facet: values need at least one ASCII letter or digit"
            )
        if confidence not in _CONFIDENCE:
            raise ValueError("Invalid artist facet confidence")
        if facet_provenance not in _PROVENANCE:
            raise ValueError("Invalid artist facet provenance")
        if key not in seen:
            normalized.append(
                {
                    "dimension": dimension,
                    "slug": slug,
                    "name": value,
                    "confidence": confidence,
                    "rationale": rationale,
                    "provenance": facet_provenance,
                    "provenance_model": (
                        str(facet_model)[:200]
                        if facet_model and facet_provenance == "ai_inference"
                        else None
                    ),
                }
            )
            seen.add(key)
    if len(normalized) > MAX_ARTIST_FACETS:
        raise ValueError(f"Approve at most {MAX_ARTIST_FACETS} artist facets")

    with optional_scope(session) as current:
        artist_exists = current.execute(
            text("SELECT id FROM library_artists WHERE id = :artist_id FOR UPDATE"),
            {"artist_id": artist_id},
        ).scalar_one_or_none()
        if artist_exists is None:
            raise ValueError("Artist does not exist")
        stored = {
            (str(row["dimension"]), str(row["slug"])): row
            for row in current.execute(
                text("""
                    SELECT dimension, slug, name, confidence, rationale,
                           provenance, provenance_model
                    FROM library_artist_facets
                    WHERE artist_id = :artist_id
                """),
                {"artist_id": artist_id},
            ).mappings()
        }
        for facet in normalized:
            kept = stored.get((facet["dimension"], facet["slug"]))
            if kept is not None:
                facet.update(
                    name=kept["name"],
                    confidence=kept["confidence"],
                    rationale=kept["rationale"] or "",
                    provenance=kept["provenance"],
                    provenance_model=kept["provenance_model"],
                )
        current.execute(
            text("DELETE FROM library_artist_facets WHERE artist_id = :artist_id"),
            {"artist_id": artist_id},
        )
        if not normalized:
            return []
        current.execute(
            text("""
                INSERT INTO library_artist_facets
                    (artist_id, dimension, slug, name, confidence, rationale,
                     provenance, provenance_model)
                VALUES
                    (:artist_id, :dimension, :slug, :name, :confidence, :rationale,
                     :provenance, :provenance_model)
            """),
            [{"artist_id": artist_id, **facet} for facet in normalized],
        )
    return [
        {
            key: value
            for key, value in facet.items()
            if key not in {"provenance", "provenance_model"}
        }
        for facet in normalized
    ]


def approve_reviewed_artist_facets(
    artist_id: int,
    facets: list[dict],
    *,
    rejected: Sequence[tuple[str, str]] = (),
    entity_dimensions: Sequence[EntityKind] = (),
    replace_stored_facets: bool | None = None,
    reviewed_task_id: str | None = None,
    session: Session | None = None,
) -> list[dict]:
    """Save the reviewed values together, preserving membership sets outside the review."""
    from crate.db.jobs.entity_enrichment import mark_entity_suggestion_approved
    from crate.db.queries.entities import get_entity
    from crate.db.repositories.entities import (
        EntityNotFoundError,
        _lock,
        create_entity,
        get_or_create_label_by_mbid,
        replace_artist_assignments,
    )

    groups: dict[EntityKind, dict[str, dict]] = {
        dimension: {} for dimension in entity_dimensions
    }
    stored = [
        facet for facet in facets if facet["type"] in STORED_ARTIST_FACET_DIMENSIONS
    ]
    replace_stored = (
        bool(stored or (not facets and not entity_dimensions))
        if replace_stored_facets is None
        else replace_stored_facets
    )
    if stored and not replace_stored:
        raise ValueError(
            "Approval contains stored facets outside its replacement scope"
        )
    entity_facets = [
        facet for facet in facets if facet["type"] in ENTITY_FACET_DIMENSIONS
    ]
    if len(stored) + len(entity_facets) != len(facets):
        raise ValueError("Invalid artist facet dimension")

    with optional_scope(session) as current:
        _lock(current)
        found = current.execute(
            text("SELECT id FROM library_artists WHERE id = :id FOR UPDATE"),
            {"id": artist_id},
        ).scalar_one_or_none()
        if found is None:
            raise ValueError("Artist does not exist")
        catalog_keys = []
        approved_entities = []
        for facet in entity_facets:
            kind = facet["type"]
            value = facet["value"]
            draft = facet.get("new_entity")
            if draft:
                entity = create_entity(
                    kind, {**draft, "reviewed": False}, source="ai", session=current
                )
            elif mbid := facet.get("catalog_label_mbid"):
                entity = get_or_create_label_by_mbid(mbid, value, session=current)
                if ref := facet.get("entity_slug"):
                    selected = get_entity("label", ref, session=current)
                    if selected is None or selected["id"] != entity["id"]:
                        raise ValueError(
                            "Label must match the reviewed MusicBrainz identity"
                        )
            else:
                ref = facet.get("entity_slug") or value
                entity = get_entity(kind, ref, session=current)
                if entity is None:
                    raise EntityNotFoundError(f"Unknown {kind}: {ref}")
            slug = entity["slug"]
            source = (
                "ai" if draft or facet.get("provenance") == "ai_inference" else "manual"
            )
            assignments = groups.setdefault(kind, {})
            if slug not in assignments:
                assignments[slug] = {
                    "slug": slug,
                    "source": source,
                    "model": facet.get("provenance_model") if source == "ai" else None,
                    "role": facet.get("catalog_label_role"),
                    "evidence": (draft or {}).get("evidence")
                    or facet.get("rationale", ""),
                }
                approved_entities.append(
                    {
                        "dimension": kind,
                        "slug": slug,
                        "name": entity["name"],
                        "confidence": facet["confidence"],
                        "rationale": facet.get("rationale", ""),
                    }
                )
            if kind == "label":
                if mbid := facet.get("catalog_label_mbid"):
                    keys = current.execute(
                        text("""
                        SELECT slug FROM library_artist_catalog_facets
                        WHERE artist_id = :artist AND dimension = 'label'
                          AND lower(btrim(label_mbid)) = :mbid
                        """),
                        {"artist": artist_id, "mbid": mbid.strip().lower()},
                    ).scalars()
                    catalog_keys.extend(("label", key) for key in keys)
                else:
                    catalog_keys.extend(
                        (("label", slug), ("label", slugify_facet(value)))
                    )

        counts = (
            current.execute(
                text("""
            SELECT
                (SELECT count(*) FROM library_artist_facets WHERE artist_id = :id) AS stored,
                (SELECT count(*) FROM artist_scenes WHERE artist_id = :id) AS scene,
                (SELECT count(*) FROM artist_labels WHERE artist_id = :id) AS label
        """),
                {"id": artist_id},
            )
            .mappings()
            .one()
        )
        stored_count = (
            len({(f["type"], slugify_facet(f["value"])) for f in stored})
            if replace_stored
            else counts["stored"]
        )
        total = stored_count + sum(
            len(groups[kind]) if kind in groups else counts[kind]
            for kind in ENTITY_FACET_DIMENSIONS
        )
        if total > MAX_ARTIST_FACETS:
            raise ValueError(f"Approve at most {MAX_ARTIST_FACETS} artist facets")
        saved = (
            replace_artist_facets(artist_id, stored, session=current)
            if replace_stored
            else []
        )
        for kind, assignments in groups.items():
            replace_artist_assignments(
                kind, artist_id, list(assignments.values()), session=current
            )
        reject(
            artist_id, [key for key in rejected if key[0] != "scene"], session=current
        )
        delete_values(
            artist_id,
            list(
                dict.fromkeys(
                    [
                        *((facet["dimension"], facet["slug"]) for facet in saved),
                        *catalog_keys,
                    ]
                )
            ),
            session=current,
        )
        if reviewed_task_id:
            mark_entity_suggestion_approved(
                reviewed_task_id, artist_id, session=current
            )
    return saved + approved_entities


__all__ = [
    "MAX_ARTIST_FACETS",
    "approve_reviewed_artist_facets",
    "replace_artist_facets",
]
