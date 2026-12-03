from typing import Literal

from pydantic import BaseModel, Field

# Mirrors crate.genre_facets.ARTIST_FACET_DIMENSIONS (a test keeps them equal).
ArtistFacetDimension = Literal["scene", "era", "origin", "label"]


class ArtistFacetApproval(BaseModel):
    type: ArtistFacetDimension
    value: str = Field(min_length=1, max_length=100)
    confidence: Literal["high", "medium", "low"]
    rationale: str = Field(default="", max_length=240)


class ArtistFacetApprovalRequest(BaseModel):
    facets: list[ArtistFacetApproval] = Field(
        max_length=12,
        description="The artist's complete facet set; an empty list clears it.",
    )
    task_id: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "The completed infer-facets task the curator reviewed. Values that "
            "match its proposal are stored as AI inference with the model; "
            "values the curator added or edited are stored as manual."
        ),
    )


class ArtistFacetApprovalResponse(BaseModel):
    facets: list[dict[str, str]]


__all__ = [
    "ArtistFacetApproval",
    "ArtistFacetApprovalRequest",
    "ArtistFacetApprovalResponse",
    "ArtistFacetDimension",
]
