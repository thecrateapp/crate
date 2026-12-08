"""Normalization rules for non-hierarchical genre descriptors."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Any

GENRE_FACET_DIMENSIONS = frozenset(
    {
        "era",
        "instrumentation",
        "language",
        "mood",
        "origin",
        "rhythm",
        "sound",
        "vocals",
    }
)

MAX_ARTIST_FACETS = 12
STORED_ARTIST_FACET_DIMENSIONS = ("era", "origin")
ENTITY_FACET_DIMENSIONS = ("scene", "label")
CATALOG_ARTIST_FACET_DIMENSIONS = (*STORED_ARTIST_FACET_DIMENSIONS, "label")

# Read compatibility and display order. Scenes and labels are served from
# entities and cannot be written through the artist facet repository.
ARTIST_FACET_DIMENSIONS: tuple[str, ...] = ("scene", "era", "origin", "label")


def require_stored_facet_dimension(dimension: str) -> None:
    if dimension in ENTITY_FACET_DIMENSIONS:
        raise ValueError(f"{dimension.capitalize()} writes moved to /api/{dimension}s")


def slugify_facet(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", (value or "").strip().lower())
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")


def normalize_genre_facets(
    facets: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, str]]:
    """Validate and deduplicate facet assignments using dimension + normalized name."""

    normalized: dict[tuple[str, str], dict[str, str]] = {}
    for facet in facets or []:
        dimension = str(facet.get("dimension") or "").strip().lower()
        name = re.sub(r"\s+", " ", str(facet.get("name") or "").strip())
        require_stored_facet_dimension(dimension)
        if dimension not in GENRE_FACET_DIMENSIONS:
            raise ValueError(f"Unsupported facet dimension: {dimension}")
        slug = slugify_facet(name)
        if not slug or len(name) > 64 or len(slug) > 64:
            raise ValueError("Genre facet names must be between 1 and 64 characters")
        normalized[(dimension, slug)] = {
            "dimension": dimension,
            "slug": slug,
            "name": name,
        }
    if len(normalized) > 32:
        raise ValueError("A source may have at most 32 facets")
    return sorted(
        normalized.values(), key=lambda item: (item["dimension"], item["slug"])
    )


def genre_facet_revision(facets: Sequence[Mapping[str, Any]]) -> str:
    """Version the set of normalized values independently of their display names."""
    keys = sorted((item["dimension"], item["slug"]) for item in facets)
    return sha256(json.dumps(keys).encode()).hexdigest()


__all__ = [
    "ARTIST_FACET_DIMENSIONS",
    "CATALOG_ARTIST_FACET_DIMENSIONS",
    "ENTITY_FACET_DIMENSIONS",
    "GENRE_FACET_DIMENSIONS",
    "STORED_ARTIST_FACET_DIMENSIONS",
    "genre_facet_revision",
    "normalize_genre_facets",
    "require_stored_facet_dimension",
    "slugify_facet",
]
