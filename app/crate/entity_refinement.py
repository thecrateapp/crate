"""Reviewable AI refinement of a scene or label (scenes.refine, labels.refine).

A refinement task asks the model once and stores ONE proposal as its result:

- `members.remove`: stored members (source `ai` or `seed`) that probably do not
  belong. A manual membership is never proposed for removal.
- `members.derived`: members that only come from tags or the catalog. They are
  findings for the curator; nothing here can remove them.
- `members.add`: library artists that probably belong, picked only from the
  bounded candidate list the task built in SQL.
- `metadata.changes` and `metadata.aliases`: attribute and alias proposals,
  each checked with the entity validators against the current database.

Whatever fails a check is left out and listed in `dropped` with the reason, so
a partly wrong answer still yields a usable proposal. Nothing is saved until a
curator approves a selection (`reviewed_refinement_plan`).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from crate.entities import (
    SCENE_KINDS,
    EntityValidationError,
    slugify_entity,
    validate_scene,
)
from crate.llm.prompts.entity_refinement import (
    ENTITY_REFINEMENT_ACTIONS,
    REFINABLE_FIELDS,
    SYSTEM_PROMPT,
    EntityRefinementAnswer,
    build_entity_refinement_prompt,
)

EntityKind = Literal["scene", "label"]
Confidence = Literal["high", "medium", "low"]
DerivedVia = Literal["tag", "catalog"]
RefinableField = Literal[
    "kind",
    "place",
    "country",
    "first_year",
    "last_year",
    "genre_slug",
    "broader",
    "anchors",
]
FieldValue = int | str | list[str] | None

_MAX_PLACE = 200
_MAX_COUNTRY = 120
_MAX_ALIAS = 200
_EARLIEST_YEAR = 1000


# --- the stored proposal (the task's result) ---------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore")


class RefinementEntity(_Strict):
    kind: EntityKind
    slug: str
    name: str
    entity_uid: str


class RefinementRemoval(_Strict):
    artist_id: int
    name: str
    source: Literal["ai", "seed"]
    reason: str
    confidence: Confidence
    also_derived: list[DerivedVia] = Field(
        default_factory=list,
        description=(
            "Derived memberships the artist also has: after the stored row is "
            "removed the artist still appears through these."
        ),
    )


class RefinementAddition(_Strict):
    artist_id: int
    name: str
    reason: str
    confidence: Confidence


class RefinementDerivedFinding(_Strict):
    artist_id: int
    name: str
    via: list[DerivedVia]
    reason: str
    confidence: Confidence


class RefinementMembers(_Strict):
    remove: list[RefinementRemoval] = Field(default_factory=list)
    add: list[RefinementAddition] = Field(default_factory=list)
    derived: list[RefinementDerivedFinding] = Field(default_factory=list)


class RefinementChange(_Strict):
    field: RefinableField
    current: FieldValue = None
    proposed: FieldValue = None
    reason: str


class RefinementAlias(_Strict):
    alias: str
    reason: str


class RefinementMetadata(_Strict):
    changes: list[RefinementChange] = Field(default_factory=list)
    aliases: list[RefinementAlias] = Field(default_factory=list)


class RefinementDrop(_Strict):
    item: str
    why: str


class RefinementContextSummary(_Strict):
    members: int = 0
    member_total: int = 0
    candidates: int = 0
    truncated: bool = False


class EntityRefinementResult(_Strict):
    """The result of a `refine_entity` task: one reviewable proposal.

    `metadata.changes[].field == "anchors"` lists label slugs to ADD as anchors
    in `proposed` (and the anchors at proposal time in `current`); approving it
    never removes an anchor. `broader` holds scene slugs. `dropped` lists what
    the model proposed that failed validation, with the reason.
    """

    entity: RefinementEntity
    members: RefinementMembers = Field(default_factory=RefinementMembers)
    metadata: RefinementMetadata = Field(default_factory=RefinementMetadata)
    summary: str = ""
    dropped: list[RefinementDrop] = Field(default_factory=list)
    context: RefinementContextSummary = Field(default_factory=RefinementContextSummary)
    model: str | None = None
    saved: bool = False


class RefinementSelectionError(ValueError):
    """The reviewer selected something the proposal does not contain."""


# --- validation of the model's answer ----------------------------------------


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def current_value(kind: str, entity: Mapping[str, Any], field: str) -> FieldValue:
    """The entity's value for a refinable field, as a proposal stores it."""
    if field == "broader":
        broader = entity.get("broader")
        return broader.get("slug") if isinstance(broader, Mapping) else None
    if field == "anchors":
        return sorted(anchor["slug"] for anchor in entity.get("anchors") or [])
    value = entity.get(field)
    return value if value not in ("",) else None


def _year(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not str(value).strip().isdigit():
        raise EntityValidationError(f"{field} must be a year")
    year = int(str(value).strip())
    if year < _EARLIEST_YEAR or year > datetime.now(UTC).year:
        raise EntityValidationError(f"{field} must be a past year")
    return year


def _text(value: Any, limit: int, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise EntityValidationError(f"{field} must be text")
    cleaned = _clean(value)
    if len(cleaned) > limit:
        raise EntityValidationError(f"{field} is too long")
    return cleaned or None


def _normalize(
    field: str,
    value: Any,
    references: Mapping[str, Any],
    current: FieldValue,
) -> FieldValue:
    """One proposed value in stored form; raises EntityValidationError."""
    if field == "kind":
        kind = _clean(value).lower()
        if kind not in SCENE_KINDS:
            raise EntityValidationError("unknown scene kind")
        return kind
    if field in ("first_year", "last_year"):
        return _year(value, field)
    if field == "place":
        return _text(value, _MAX_PLACE, field)
    if field == "country":
        return _text(value, _MAX_COUNTRY, field)
    if field == "genre_slug":
        if value is None:
            return None
        slug = slugify_entity(_clean(value))
        if slug not in references.get("genres", ()):
            raise EntityValidationError("unknown genre taxonomy slug")
        return slug
    if field == "broader":
        if value is None:
            return None
        slug = slugify_entity(_clean(value))
        if slug not in references.get("scenes", {}):
            raise EntityValidationError("unknown scene")
        if slug in references.get("below", ()):
            raise EntityValidationError("a broader scene would create a cycle")
        return slug
    if field == "anchors":
        values = value if isinstance(value, list) else [value]
        existing = set(current) if isinstance(current, list) else set()
        slugs = []
        for item in values:
            slug = slugify_entity(_clean(item))
            if slug not in references.get("labels", {}):
                raise EntityValidationError(f"unknown label: {_clean(item)[:80]}")
            if slug not in existing and slug not in slugs:
                slugs.append(slug)
        if not slugs:
            raise EntityValidationError("no new anchor label")
        return sorted(slugs)
    raise EntityValidationError("field cannot be refined")


def _check_combined(
    kind: str,
    entity: Mapping[str, Any],
    changes: dict[str, dict[str, Any]],
    dropped: list[dict[str, str]],
) -> None:
    """Drop changes that only fail together with the rest of the scene."""
    if kind != "scene":
        return

    def effective(field: str) -> FieldValue:
        if field in changes:
            return changes[field]["proposed"]
        return current_value(kind, entity, field)

    first, last = effective("first_year"), effective("last_year")
    if isinstance(first, int) and isinstance(last, int) and first > last:
        for field in ("first_year", "last_year"):
            if field in changes:
                del changes[field]
                dropped.append(
                    {
                        "item": f"field:{field}",
                        "why": "last_year cannot precede first_year",
                    }
                )
    if effective("kind") == "city" and effective("place") is None:
        field = "kind" if "kind" in changes else "place"
        if field in changes:
            del changes[field]
            dropped.append(
                {"item": f"field:{field}", "why": "a city scene requires a place"}
            )


def _merged_scene(
    entity: Mapping[str, Any], changes: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    attrs = {
        field: entity.get(field)
        for field in (
            "name",
            "slug",
            "kind",
            "place",
            "country",
            "first_year",
            "last_year",
        )
    }
    for field, change in changes.items():
        if field in attrs:
            attrs[field] = change["proposed"]
    return attrs


def validate_refinement(
    kind: EntityKind,
    context: Mapping[str, Any],
    answer: EntityRefinementAnswer,
    references: Mapping[str, Any],
    *,
    shown_members: Sequence[Mapping[str, Any]],
    shown_candidates: Sequence[Mapping[str, Any]],
    model: str | None,
    truncated: bool = False,
) -> EntityRefinementResult:
    """Turn the model's answer into a proposal the curator can review.

    Artist ids must come from the rows the prompt showed; everything else is
    dropped with a reason. `references` is what
    `get_entity_refinement_references` returned for the slugs in the answer.
    """
    entity = context["entity"]
    # Items that failed their own constraints while the answer was parsed.
    dropped: list[dict[str, str]] = answer.rejected
    members = {row["artist_id"]: row for row in shown_members}
    candidates = {row["artist_id"]: row for row in shown_candidates}

    remove: list[dict[str, Any]] = []
    derived: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in answer.doubtful_members:
        if item.artist_id in seen:
            continue
        seen.add(item.artist_id)
        row = members.get(item.artist_id)
        if row is None:
            dropped.append(
                {"item": f"remove:{item.artist_id}", "why": "not a listed member"}
            )
            continue
        source = row.get("stored_source")
        via = [
            value for value in row.get("derived") or [] if value in ("tag", "catalog")
        ]
        if source == "manual":
            dropped.append(
                {
                    "item": f"remove:{item.artist_id}",
                    "why": "a manual membership is never proposed for removal",
                }
            )
        elif source in ("ai", "seed"):
            remove.append(
                {
                    "artist_id": item.artist_id,
                    "name": row["name"],
                    "source": source,
                    "reason": item.reason,
                    "confidence": item.confidence,
                    "also_derived": via,
                }
            )
        elif via:
            derived.append(
                {
                    "artist_id": item.artist_id,
                    "name": row["name"],
                    "via": via,
                    "reason": item.reason,
                    "confidence": item.confidence,
                }
            )
        else:
            dropped.append(
                {"item": f"remove:{item.artist_id}", "why": "not a stored member"}
            )

    add: list[dict[str, Any]] = []
    seen = set()
    for item in answer.missing_members:
        if item.artist_id in seen:
            continue
        seen.add(item.artist_id)
        row = candidates.get(item.artist_id)
        if row is None:
            dropped.append(
                {"item": f"add:{item.artist_id}", "why": "not a listed candidate"}
            )
            continue
        add.append(
            {
                "artist_id": item.artist_id,
                "name": row["name"],
                "reason": item.reason,
                "confidence": item.confidence,
            }
        )

    changes: dict[str, dict[str, Any]] = {}
    allowed = REFINABLE_FIELDS[kind]
    for change in answer.changes:
        field = _clean(change.field).lower()
        item = f"field:{field[:40]}"
        if field in changes:
            continue
        if field not in allowed:
            dropped.append({"item": item, "why": f"not a refinable {kind} field"})
            continue
        current = current_value(kind, entity, field)
        try:
            proposed = _normalize(field, change.value, references, current)
        except EntityValidationError as error:
            dropped.append({"item": item, "why": str(error)})
            continue
        if proposed == current:
            dropped.append({"item": item, "why": "same as the current value"})
            continue
        changes[field] = {
            "field": field,
            "current": current,
            "proposed": proposed,
            "reason": change.reason,
        }
    _check_combined(kind, entity, changes, dropped)
    if kind == "scene" and changes:
        try:
            validate_scene(_merged_scene(entity, changes))
        except EntityValidationError as error:
            for field in list(changes):
                dropped.append({"item": f"field:{field}", "why": str(error)})
            changes.clear()

    aliases: list[dict[str, str]] = []
    own = {
        entity.get("slug"),
        slugify_entity(str(entity.get("name") or "")),
        *references.get("own_aliases", ()),
    }
    taken = references.get("taken", set())
    proposed_slugs: set[str] = set()
    for suggestion in answer.aliases:
        alias = _clean(suggestion.alias)
        slug = slugify_entity(alias)
        item = f"alias:{alias[:80]}"
        if not slug:
            dropped.append({"item": item, "why": "alias must produce a slug"})
        elif len(alias) > _MAX_ALIAS:
            dropped.append({"item": item, "why": "alias is too long"})
        elif slug in own:
            dropped.append(
                {"item": item, "why": f"already a name or alias of this {kind}"}
            )
        elif slug in taken:
            dropped.append({"item": item, "why": f"name or alias of another {kind}"})
        elif slug not in proposed_slugs:
            proposed_slugs.add(slug)
            aliases.append({"alias": alias, "reason": suggestion.reason})

    return EntityRefinementResult.model_validate(
        {
            "entity": {
                "kind": kind,
                "slug": entity["slug"],
                "name": entity["name"],
                "entity_uid": str(entity["entity_uid"]),
            },
            "members": {"remove": remove, "add": add, "derived": derived},
            "metadata": {"changes": list(changes.values()), "aliases": aliases},
            "summary": answer.summary,
            "dropped": dropped,
            "context": {
                "members": len(shown_members),
                "member_total": context.get("member_total", len(shown_members)),
                "candidates": len(shown_candidates),
                "truncated": truncated,
            },
            "model": model,
            "saved": False,
        }
    )


def _referenced_slugs(answer: EntityRefinementAnswer) -> dict[str, set[str]]:
    """The genre, scene and label slugs an answer mentions, for one lookup."""
    slugs: dict[str, set[str]] = {"genre": set(), "scene": set(), "label": set()}
    target = {"genre_slug": "genre", "broader": "scene", "anchors": "label"}
    for change in answer.changes:
        kind = target.get(_clean(change.field).lower())
        if kind is None or change.value is None:
            continue
        values = change.value if isinstance(change.value, list) else [change.value]
        slugs[kind].update(slugify_entity(_clean(value)) for value in values)
    return slugs


def refine_entity(
    kind: EntityKind,
    context: Mapping[str, Any],
    *,
    ai_call: Mapping[str, Any] | None,
    load_references: Callable[
        [Collection[str], Collection[str], Collection[str]], Mapping[str, Any]
    ],
) -> dict[str, Any]:
    """Ask the model for one refinement of the entity; nothing is saved.

    `load_references(genre_slugs, scene_slugs, label_slugs)` reads what the
    answer's slugs and aliases are checked against.
    """
    from crate.llm import ask_structured

    prompt = build_entity_refinement_prompt(kind, context)
    answer = ask_structured(
        EntityRefinementAnswer,
        prompt.text,
        system=SYSTEM_PROMPT,
        action_id=ENTITY_REFINEMENT_ACTIONS[kind],
        private_response=True,
        **(ai_call or {}),
    )
    model = getattr(answer, "_ai_model_id", None)
    slugs = _referenced_slugs(answer)
    references = load_references(slugs["genre"], slugs["scene"], slugs["label"])
    return validate_refinement(
        kind,
        context,
        answer,
        references,
        shown_members=prompt.members,
        shown_candidates=prompt.candidates,
        model=str(model) if model else None,
        truncated=prompt.truncated,
    ).model_dump(mode="json")


# --- approval: the reviewer's selection against the stored proposal ----------


def parse_refinement_result(raw: Any) -> EntityRefinementResult:
    try:
        return EntityRefinementResult.model_validate(raw)
    except ValidationError as error:
        raise RefinementSelectionError(
            "The task result is not an entity refinement proposal"
        ) from error


def reviewed_refinement_plan(
    result: EntityRefinementResult,
    *,
    remove_artist_ids: Sequence[int] = (),
    add_artist_ids: Sequence[int] = (),
    metadata_fields: Sequence[str] = (),
    aliases: Sequence[str] = (),
) -> dict[str, Any]:
    """The selected items of a proposal, or RefinementSelectionError.

    Every selected item must be one the proposal offered; a derived finding is
    not removable and cannot be selected. Aliases match by slug.
    """
    removals = {item.artist_id: item for item in result.members.remove}
    additions = {item.artist_id: item for item in result.members.add}
    changes = {item.field: item for item in result.metadata.changes}
    offered = {slugify_entity(item.alias): item for item in result.metadata.aliases}
    derived = {item.artist_id for item in result.members.derived}

    def missing(kind: str, values: Collection[Any], known: Collection[Any]) -> None:
        unknown = [value for value in dict.fromkeys(values) if value not in known]
        if unknown:
            raise RefinementSelectionError(
                f"Not in the proposal ({kind}): "
                + ", ".join(str(value)[:80] for value in unknown[:10])
            )

    if derived & set(remove_artist_ids):
        raise RefinementSelectionError(
            "Derived memberships come from tags or the catalog and cannot be removed"
        )
    missing("remove_artist_ids", remove_artist_ids, removals)
    missing("add_artist_ids", add_artist_ids, additions)
    missing("metadata_fields", metadata_fields, changes)
    alias_slugs = [slugify_entity(_clean(alias)) for alias in aliases]
    missing("aliases", alias_slugs, offered)
    return {
        "model": result.model,
        "remove": [
            removals[artist_id].model_dump()
            for artist_id in dict.fromkeys(remove_artist_ids)
        ],
        "add": [
            additions[artist_id].model_dump()
            for artist_id in dict.fromkeys(add_artist_ids)
        ],
        "changes": [
            changes[field].model_dump() for field in dict.fromkeys(metadata_fields)
        ],
        "aliases": [offered[slug].model_dump() for slug in dict.fromkeys(alias_slugs)],
    }


__all__ = [
    "ENTITY_REFINEMENT_ACTIONS",
    "REFINABLE_FIELDS",
    "EntityRefinementResult",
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
    "RefinementSelectionError",
    "current_value",
    "parse_refinement_result",
    "refine_entity",
    "reviewed_refinement_plan",
    "validate_refinement",
]
