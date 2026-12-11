from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from crate.entities import NewEntityProposal

# Mirrors crate.genre_facets.ARTIST_FACET_DIMENSIONS (a test keeps them equal).
ArtistFacetDimension = Literal["scene", "era", "origin", "label"]
ArtistFacetOrigin = Literal["catalog", "ai", "manual"]


class ArtistFacetInferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refine: list[ArtistFacetDimension] | None = Field(
        default=None,
        min_length=1,
        max_length=4,
        description=(
            "Dimensions to refine with AI. Without it only the catalog is read "
            "and the model is never called. When specified, the model considers "
            "only the requested dimensions, with the catalog's values as data, "
            "and its entity picks are checked against the vocabulary."
        ),
    )


class ArtistFacetApproval(BaseModel):
    type: ArtistFacetDimension
    entity_slug: str | None = Field(default=None, max_length=200)
    new_entity: NewEntityProposal | None = None
    value: str = Field(min_length=1, max_length=100)
    confidence: Literal["high", "medium", "low"]
    rationale: str = Field(default="", max_length=240)
    origin: ArtistFacetOrigin = Field(
        default="manual",
        description=(
            "Where the reviewed value came from. Provenance is decided from the "
            "reviewed proposal (`task_id`): a value its catalog block offered is "
            "stored as manual with rationale `catalog:<version>`, a value its AI "
            "proposed as AI inference, anything else as manual. `catalog` and "
            "`ai` must match a value of that origin in the proposal (422 "
            "otherwise); `manual` is never checked."
        ),
    )


class ArtistFacetApprovalRequest(BaseModel):
    facets: list[ArtistFacetApproval] = Field(
        max_length=12,
        description=(
            "The artist's complete facet set; an empty list clears it. Facets "
            "the artist already has and that are left out are deleted, so a "
            "client lists the infer result's `curated` values it keeps. A "
            "value already curated keeps how it was approved (confidence, "
            "rationale, provenance), whatever its `origin` here."
        ),
    )
    entity_dimensions: list[Literal["scene", "label"]] | None = Field(
        default=None,
        max_length=2,
        description="Entity membership sets to replace, including any explicitly cleared sets.",
    )
    replace_stored_facets: bool | None = Field(
        default=None,
        description="Whether this approval replaces the stored eras and origins.",
    )
    task_id: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "The completed infer-facets task the curator reviewed. Values that "
            "match its AI proposal are stored as AI inference with the model; "
            "values that match its catalog block are stored as manual with "
            "rationale `catalog:<version>`, and the catalog values left out are "
            "remembered as rejected so they are not offered again (except "
            "`low_confidence` ones, which stay inactive catalog values); values "
            "the curator added or edited are stored as manual."
        ),
    )


class ArtistFacetApprovalResponse(BaseModel):
    facets: list[dict[str, str]]


__all__ = [
    "ArtistFacetApproval",
    "ArtistFacetApprovalRequest",
    "ArtistFacetApprovalResponse",
    "ArtistFacetDimension",
    "ArtistFacetInferRequest",
    "ArtistFacetOrigin",
    "NewEntityProposal",
]
