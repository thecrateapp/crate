"""Persistence for curator-approved, artist-specific facets."""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.repositories.catalog_facets import delete_values, reject
from crate.db.tx import optional_scope
from crate.genre_facets import (
    STORED_ARTIST_FACET_DIMENSIONS,
    require_stored_facet_dimension,
    slugify_facet,
)

_CONFIDENCE = frozenset({"high", "medium", "low"})


_PROVENANCE = frozenset({"manual", "ai_inference", "legacy"})
MAX_ARTIST_FACETS = 12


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
    session: Session | None = None,
) -> list[dict]:
    """Save a reviewed facet set in one transaction.

    Replaces the artist's approved facets (`replace_artist_facets`), remembers
    the catalog values the curator removed (`rejected`, as `(dimension, slug)`)
    so later sweeps and reviews leave them out, and deletes the artist's catalog
    rows for every value now approved, so the facet view never shows a value
    twice. Nothing is written when any step fails.
    """
    with optional_scope(session) as current:
        saved = replace_artist_facets(artist_id, facets, session=current)
        reject(artist_id, rejected, session=current)
        delete_values(
            artist_id,
            [(facet["dimension"], facet["slug"]) for facet in saved],
            session=current,
        )
    return saved


__all__ = [
    "MAX_ARTIST_FACETS",
    "approve_reviewed_artist_facets",
    "replace_artist_facets",
]
