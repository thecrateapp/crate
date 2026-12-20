"""HTTP contracts for scenes, labels, and their members."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from crate.api.schemas.radio import RadioTrack
from crate.entity_covers import entity_cover_public_url

SceneKind = Literal["city", "region", "national", "collective", "translocal"]


class EntityRef(BaseModel):
    slug: str
    name: str


class EntityRelatedOut(EntityRef):
    """A related scene or label with what its context tile needs.

    Only the detail routes fill these; mutation responses keep the defaults.
    """

    artist_count: int = 0
    cover_url: str | None = None
    top_artist_ids: list[int] = Field(default_factory=list, max_length=4)


class EntityAlbumOut(EntityRef):
    id: int
    slug: str | None = None
    year: str | None = None


class EntityMemberOut(BaseModel):
    artist_id: int
    name: str
    slug: str | None = None
    source: str
    role: str | None = None
    model: str | None = None
    evidence: str = ""
    album_count: int | None = None
    top_albums: list[EntityAlbumOut] = Field(default_factory=list)


class _EntityOut(EntityRef):
    id: int
    entity_uid: UUID
    country: str | None = None
    description: str = ""
    description_source: str = ""
    description_model: str | None = None
    description_updated_at: datetime | None = None
    source: str
    reviewed: bool
    artist_count: int = 0
    aliases: list[str] = Field(default_factory=list)
    raw_tags: list[EntityRef] = Field(default_factory=list)
    members: list[EntityMemberOut] = Field(default_factory=list)
    cover_path: str | None = Field(default=None, exclude=True)


class SceneOut(_EntityOut):
    kind: SceneKind
    place: str | None = None
    genre_slug: str | None = None
    first_year: int | None = None
    last_year: int | None = None
    broader_id: int | None = None
    broader: EntityRelatedOut | None = None
    narrower: list[EntityRelatedOut] = Field(default_factory=list)
    anchors: list[EntityRelatedOut] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cover_url(self) -> str | None:
        return entity_cover_public_url("scene", self.slug) if self.cover_path else None


class LabelOut(_EntityOut):
    musicbrainz_mbid: str | None = None
    discogs_ids: list[int | str] = Field(default_factory=list)
    anchored_scenes: list[EntityRelatedOut] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cover_url(self) -> str | None:
        return entity_cover_public_url("label", self.slug) if self.cover_path else None


class EntityListOut(BaseModel):
    items: list[SceneOut | LabelOut]
    total: int


class EntityMemberListOut(BaseModel):
    items: list[EntityMemberOut]
    total: int


class EntityPlayTracksOut(BaseModel):
    """The queue Play starts on a scene or label page, in the radio track shape."""

    items: list[RadioTrack]


class DescriptionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str | None = Field(default=None, max_length=16000)
    ai_task_id: str | None = None


class _EntityUpdate(DescriptionPatch):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    country: str | None = Field(default=None, max_length=120)
    reviewed: bool | None = None


class SceneUpdate(_EntityUpdate):
    kind: SceneKind | None = None
    place: str | None = Field(default=None, max_length=200)
    genre_slug: str | None = None
    first_year: int | None = Field(default=None, ge=1, le=9999)
    last_year: int | None = Field(default=None, ge=1, le=9999)
    broader: str | None = None


class LabelUpdate(_EntityUpdate):
    musicbrainz_mbid: str | None = None
    discogs_ids: list[int | str] | None = Field(default=None, max_length=200)


class SceneCreate(SceneUpdate):
    # `default=...` keeps these required for pydantic and tells Pyright the
    # override has a default, as the optional base field does.
    name: str = Field(default=..., min_length=1, max_length=200)
    kind: SceneKind = Field(default=...)
    slug: str | None = Field(default=None, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    aliases: list[str] = Field(default_factory=list, max_length=100)


class LabelCreate(LabelUpdate):
    name: str = Field(default=..., min_length=1, max_length=200)
    slug: str | None = Field(default=None, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    aliases: list[str] = Field(default_factory=list, max_length=100)


class MergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    into: str = Field(min_length=1, max_length=200)


class AliasRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str = Field(min_length=1, max_length=200)


class AnchorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label_slugs: list[str] = Field(max_length=100)


class RawTagLinksRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    genre_slugs: list[str] = Field(max_length=100)


class EntityAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str | None = Field(default=None, max_length=100)
    evidence: str = Field(default="", max_length=2000)


class EntitySweepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=200)


class EntityCoverUpdateOut(BaseModel):
    ok: bool = True
    slug: str
    cover_url: str
    task_id: str


class EntityMutationOut(BaseModel):
    ok: bool
    slug: str
