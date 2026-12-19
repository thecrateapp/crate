"""HTTP contracts of scene and label AI refinement.

`POST /api/{scenes|labels}/{slug}/refine` queues a `refine_entity` task; its
result (read through the task events) is an `EntityRefinementResult`.
`POST /api/{scenes|labels}/{slug}/refine/approve` applies a selection of it.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from crate.entity_refinement import (
    EntityRefinementResult,
    RefinableField,
    RefinementAddition,
    RefinementAlias,
    RefinementChange,
    RefinementDerivedFinding,
    RefinementDrop,
    RefinementEntity,
    RefinementMembers,
    RefinementMetadata,
    RefinementRemoval,
)

_Alias = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class EntityRefinementApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(
        min_length=1,
        max_length=64,
        description=(
            "The completed refine task the curator reviewed. It must be this "
            "entity's newest completed refinement."
        ),
    )
    remove_artist_ids: list[int] = Field(
        default_factory=list,
        max_length=200,
        description=(
            "Artists of the proposal's `members.remove` to take out. Requires "
            "`library.metadata.write`. Only stored `ai`/`seed` rows are removed."
        ),
    )
    add_artist_ids: list[int] = Field(
        default_factory=list,
        max_length=200,
        description=(
            "Artists of the proposal's `members.add` to store as `ai` members. "
            "Requires `library.metadata.write`."
        ),
    )
    metadata_fields: list[RefinableField] = Field(
        default_factory=list,
        max_length=8,
        description=(
            "Fields of the proposal's `metadata.changes` to apply. Requires "
            "`curation.genres.write`. Selected scene fields must validate "
            "together (a city scene needs a place)."
        ),
    )
    aliases: list[_Alias] = Field(
        default_factory=list,
        max_length=20,
        description=(
            "Aliases of the proposal's `metadata.aliases` to add (matched by "
            "slug). Requires `curation.genres.write`."
        ),
    )


class EntityRefinementSkip(BaseModel):
    item: str = Field(
        description=(
            "`remove:<artist_id>`, `add:<artist_id>`, `field:<name>` or `alias:<text>`."
        )
    )
    why: str


class EntityRefinementApprovalOut(BaseModel):
    slug: str
    removed: list[int] = Field(default_factory=list)
    added: list[int] = Field(default_factory=list)
    metadata_applied: list[str] = Field(default_factory=list)
    aliases_added: list[str] = Field(default_factory=list)
    still_listed: list[int] = Field(
        default_factory=list,
        description=(
            "Removed artists that remain members through a tag or the catalog."
        ),
    )
    skipped: list[EntityRefinementSkip] = Field(
        default_factory=list,
        description="Selected items not applied, with the reason; a repeat lists all.",
    )


__all__ = [
    "EntityRefinementApprovalOut",
    "EntityRefinementApprovalRequest",
    "EntityRefinementResult",
    "EntityRefinementSkip",
    "RefinableField",
    "RefinementAddition",
    "RefinementAlias",
    "RefinementChange",
    "RefinementDerivedFinding",
    "RefinementDrop",
    "RefinementEntity",
    "RefinementMembers",
    "RefinementMetadata",
    "RefinementRemoval",
]
