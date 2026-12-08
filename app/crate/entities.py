"""Validation shared by entity writes, seed imports, and AI proposals."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from crate.genre_facets import slugify_facet

SCENE_KINDS = ("city", "region", "national", "collective", "translocal")
ENTITY_SOURCES = ("seed", "manual", "ai", "migrated")
ASSIGNMENT_SOURCES = ("seed", "manual", "ai")
SLUG_PATTERN = r"[a-z0-9]+(?:-[a-z0-9]+)*"


class EntityValidationError(ValueError):
    """The proposed attributes cannot describe a scene or label."""

    def __init__(self, *problems: str) -> None:
        self.problems = problems
        super().__init__("\n".join(problems))


class NewEntityProposal(BaseModel):
    """Structured draft reviewed before it can create an entity."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    kind: str | None = None
    place: str | None = None
    country: str | None = None
    genre: str | None = None
    first_year: int | None = None
    last_year: int | None = None
    aliases: list[str] = Field(default_factory=list, max_length=30)
    evidence: str = Field(min_length=1, max_length=2000)


def slugify_entity(name: str) -> str:
    return slugify_facet(name)


def _clean(value: str | None) -> str:
    return " ".join((value or "").split())


def _normalize_identity(
    attrs: Mapping[str, Any], problems: list[str]
) -> dict[str, Any]:
    name = _clean(attrs.get("name"))
    slug = attrs.get("slug") or slugify_entity(name)
    if not name or not slugify_entity(name):
        problems.append("name must produce a nonempty slug")
    if not re.fullmatch(SLUG_PATTERN, slug):
        problems.append("invalid slug")

    aliases: dict[str, str] = {}
    for value in attrs.get("aliases") or ():
        alias = _clean(value)
        alias_slug = slugify_entity(alias)
        if alias and not alias_slug:
            problems.append(f"invalid alias {alias!r}")
        elif alias_slug and alias_slug not in (slug, slugify_entity(name)):
            aliases.setdefault(alias_slug, alias)
    return {
        **attrs,
        "name": name,
        "slug": slug,
        "aliases": list(aliases.values()),
        "country": _clean(attrs.get("country")) or None,
    }


def _year(value: Any, field: str, problems: list[str]) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,4}", str(value).strip()):
        problems.append(f"{field} must be a year")
        return None
    year = int(value)
    if year < 1:
        problems.append(f"{field} must be a positive year")
    return year


def validate_scene(attrs: Mapping[str, Any]) -> dict[str, Any]:
    problems: list[str] = []
    scene = _normalize_identity(attrs, problems)
    kind = _clean(scene.get("kind")).lower()
    place = _clean(scene.get("place")) or None
    if kind not in SCENE_KINDS:
        problems.append("unknown scene kind")
    if kind == "city" and place is None:
        problems.append("a city scene requires a place")
    first = _year(scene.get("first_year"), "first_year", problems)
    last = _year(scene.get("last_year"), "last_year", problems)
    if first is not None and last is not None and first > last:
        problems.append("last_year cannot precede first_year")
    if problems:
        raise EntityValidationError(*problems)
    return {
        **scene,
        "kind": kind,
        "place": place,
        "first_year": first,
        "last_year": last,
    }


def validate_label(attrs: Mapping[str, Any]) -> dict[str, Any]:
    problems: list[str] = []
    label = _normalize_identity(attrs, problems)
    if problems:
        raise EntityValidationError(*problems)
    return label


def find_alias_conflicts(
    names_and_aliases: Mapping[str, Sequence[str]],
) -> list[tuple[str, str]]:
    owners = {slugify_entity(name): slugify_entity(name) for name in names_and_aliases}
    conflicts: dict[tuple[str, str], None] = {}
    for name, aliases in names_and_aliases.items():
        slug = slugify_entity(name)
        for alias in aliases:
            alias_slug = slugify_entity(alias)
            if alias_slug and owners.setdefault(alias_slug, slug) != slug:
                conflicts[(slug, alias_slug)] = None
    return list(conflicts)


__all__ = [
    "ASSIGNMENT_SOURCES",
    "ENTITY_SOURCES",
    "SCENE_KINDS",
    "SLUG_PATTERN",
    "EntityValidationError",
    "NewEntityProposal",
    "find_alias_conflicts",
    "slugify_entity",
    "validate_label",
    "validate_scene",
]
