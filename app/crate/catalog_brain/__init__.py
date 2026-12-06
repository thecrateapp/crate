"""Client for crate-brain, the precomputed music catalog service.

Fetch and map only. The database is touched for the connection settings
(`catalog_brain_url` and `catalog_brain_timeout_seconds`, the fallbacks of the
environment variables; `connection.py` writes them) and the facet policy
(`policy.py`). Batch calls never come from an HTTP request handler, only from
background tasks (the maintenance sweeps and the per-artist facet inference);
requests only make the bounded health check (rulings P7 and P12).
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
