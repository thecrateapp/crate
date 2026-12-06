"""Client for crate-brain, the precomputed music catalog service.

Fetch and map only: nothing here touches the database except reading the
`catalog_brain_url` setting. Never call it from an HTTP request handler; only
background tasks do (the maintenance sweeps and the per-artist facet inference).
"""

from __future__ import annotations

from crate.catalog_brain.client import (
    ArtistResult,
    BatchResult,
    BrainClient,
    BrainError,
    FacetValue,
    brain_client,
)

__all__ = [
    "ArtistResult",
    "BatchResult",
    "BrainClient",
    "BrainError",
    "FacetValue",
    "brain_client",
]
