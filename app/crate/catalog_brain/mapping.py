"""Catalog facet values to the facet assignments Crate stores.

Pure: no database, no network. Which values are kept (confidence floor, cap per
artist, manual values winning) is decided where they are stored.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from crate.catalog_brain.client import FacetValue
from crate.genre_facets import CATALOG_ARTIST_FACET_DIMENSIONS, slugify_facet

# `version` facets describe an edition of a release, not an artist.
ARTIST_DIMENSIONS = frozenset(CATALOG_ARTIST_FACET_DIMENSIONS)


def artist_facets(values: Sequence[FacetValue]) -> list[dict[str, Any]]:
    """The artist facets among `values`, in their order.

    Names are lower case and slugs come from `slugify_facet`, not from the
    catalog. `version` values, other dimensions and names with no usable slug are
    dropped. `role` and `label_mbid` are kept for labels only.
    """
    facets: list[dict[str, Any]] = []
    for value in values:
        if value.dimension not in ARTIST_DIMENSIONS:
            continue
        name = " ".join(value.name.split()).lower()
        slug = slugify_facet(name)
        if not name or not slug:
            continue
        facet: dict[str, Any] = {
            "dimension": value.dimension,
            "name": name,
            "slug": slug,
            "confidence": value.confidence,
            "sources": list(value.sources),
        }
        if value.dimension == "label":
            facet["role"] = value.role
            facet["label_mbid"] = value.label_mbid
        facets.append(facet)
    return facets


__all__ = ["ARTIST_DIMENSIONS", "artist_facets"]
