"""Apply a reviewed scene or label refinement in one transaction.

Everything is re-checked against the database under the entity write lock
before the first write, so a selection either applies as reported or not at
all. Items that became moot since the proposal (an artist made manual, a field
edited, an alias taken, a change already applied) are skipped with the reason;
a repeated approval therefore applies nothing and reports why.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.jobs.user_listening_projections import (
    mark_artists_listeners_facets_stale,
)
from crate.db.queries.entities import EntityKind, _entity_table
from crate.db.repositories import entities as entity_writes
from crate.db.tx import optional_scope
from crate.entities import slugify_entity, validate_scene
from crate.entity_refinement import current_value
from crate.genre_facets import MAX_ARTIST_FACETS

# Plan fields a scene update takes directly; broader goes in as a slug.
_SCENE_ATTRS = ("kind", "place", "country", "first_year", "last_year", "genre_slug")


def _skip(skipped: list[dict[str, str]], item: str, why: str) -> None:
    skipped.append({"item": item, "why": why})


def _entity_slug(session: Session, kind: EntityKind, entity_uid: str) -> str:
    slug = session.execute(
        text(
            f"SELECT slug FROM {_entity_table(kind)} "
            "WHERE entity_uid = CAST(:uid AS uuid)"
        ),
        {"uid": entity_uid},
    ).scalar_one_or_none()
    if slug is None:
        raise entity_writes.EntityNotFoundError(f"Unknown {kind}: {entity_uid}")
    return slug


def _member_state(
    session: Session, kind: EntityKind, entity_id: int, artist_ids: list[int]
) -> tuple[set[int], dict[int, str], set[int]]:
    """Existing artists, their stored rows and who is derived, for the ids."""
    existing = set(
        session.execute(
            text("SELECT id FROM library_artists WHERE id = ANY(:ids)"),
            {"ids": artist_ids},
        ).scalars()
    )
    stored = dict(
        session.execute(
            text(f"""
            SELECT artist_id, source FROM artist_{kind}s
            WHERE {kind}_id = :entity AND artist_id = ANY(:ids)
            FOR UPDATE
        """),
            {"entity": entity_id, "ids": artist_ids},
        ).all()
    )
    derived = set(
        session.execute(
            text(f"""
            SELECT DISTINCT artist_id FROM artist_{kind}_assignments
            WHERE {kind}_id = :entity AND artist_id = ANY(:ids)
              AND source IN ('tag', 'catalog')
        """),
            {"entity": entity_id, "ids": artist_ids},
        ).scalars()
    )
    return existing, stored, derived


def _metadata_attrs(
    session: Session,
    kind: EntityKind,
    entity: Mapping[str, Any],
    changes: list[Mapping[str, Any]],
    skipped: list[dict[str, str]],
) -> tuple[dict[str, Any], list[str], list[str]]:
    """The update attributes, the applied field names and the anchors to add.

    Raises EntityValidationError when the selected fields, still valid one by
    one, do not describe a valid scene together (a city scene without a place).
    """
    attrs: dict[str, Any] = {}
    fields: list[str] = []
    anchors: list[str] = []
    for change in changes:
        field = change["field"]
        item = f"field:{field}"
        now = current_value(kind, entity, field)
        proposed = change["proposed"]
        if field == "anchors":
            labels = set(
                session.execute(
                    text("SELECT slug FROM labels WHERE slug = ANY(:slugs)"),
                    {"slugs": list(proposed or [])},
                ).scalars()
            )
            new = [
                slug for slug in proposed or [] if slug in labels and slug not in now
            ]
            if not new:
                _skip(skipped, item, "already applied or the labels no longer exist")
                continue
            anchors = new
            fields.append(field)
            continue
        if now == proposed:
            _skip(skipped, item, "already applied")
            continue
        if now != change["current"]:
            _skip(skipped, item, "changed since the proposal")
            continue
        if field == "genre_slug" and proposed is not None:
            found = session.execute(
                text("SELECT 1 FROM genre_taxonomy_nodes WHERE slug = :slug"),
                {"slug": proposed},
            ).first()
            if found is None:
                _skip(skipped, item, "the genre no longer exists")
                continue
        if field == "broader" and proposed is not None:
            broader = session.execute(
                text("SELECT id FROM scenes WHERE slug = :slug"), {"slug": proposed}
            ).scalar_one_or_none()
            if broader is None:
                _skip(skipped, item, "the broader scene no longer exists")
                continue
            if entity_writes._below(session, broader, entity["id"]):
                _skip(skipped, item, "a broader scene would create a cycle")
                continue
        attrs[field] = proposed
        fields.append(field)
    if kind == "scene" and any(field in attrs for field in _SCENE_ATTRS):
        merged = {
            "name": entity["name"],
            "slug": entity["slug"],
            **{field: entity.get(field) for field in _SCENE_ATTRS},
            **{field: attrs[field] for field in _SCENE_ATTRS if field in attrs},
        }
        validate_scene(merged)
    return attrs, fields, anchors


def apply_entity_refinement(
    kind: EntityKind,
    entity_uid: str,
    plan: Mapping[str, Any],
    *,
    session: Session | None = None,
) -> dict[str, Any]:
    """Apply the selected items of a refinement proposal; all or nothing.

    Removals delete only stored `ai`/`seed` rows; additions store `ai` rows with
    the proposal's model and the reason as evidence and never replace a stored
    row. Membership writes are set-based (one statement each, not one per
    artist) and reset the listeners' facet rollups as any membership edit does.
    """
    with optional_scope(session) as current:
        entity_writes._lock(current)
        slug = _entity_slug(current, kind, entity_uid)
        entity = entity_writes._require(current, kind, slug)
        skipped: list[dict[str, str]] = []
        removals = list(plan.get("remove") or [])
        additions = list(plan.get("add") or [])
        ids = sorted(
            {item["artist_id"] for item in removals}
            | {item["artist_id"] for item in additions}
        )
        existing, stored, derived = _member_state(current, kind, entity["id"], ids)

        to_remove: list[int] = []
        for item in removals:
            artist_id = item["artist_id"]
            source = stored.get(artist_id)
            label = f"remove:{artist_id}"
            if artist_id not in existing:
                _skip(skipped, label, "the artist no longer exists")
            elif source is None:
                _skip(skipped, label, "not a stored member (already removed)")
            elif source == "manual":
                _skip(skipped, label, "now a manual membership")
            else:
                to_remove.append(artist_id)

        # One capacity read for every addition that is not a member yet.
        full = entity_writes._artists_without_room(
            current,
            [
                item["artist_id"]
                for item in additions
                if item["artist_id"] in existing and item["artist_id"] not in stored
            ],
        )
        to_add: list[Mapping[str, Any]] = []
        for item in additions:
            artist_id = item["artist_id"]
            label = f"add:{artist_id}"
            if artist_id not in existing:
                _skip(skipped, label, "the artist no longer exists")
            elif artist_id in stored:
                _skip(skipped, label, "already a member")
            elif artist_id in full:
                _skip(
                    skipped,
                    label,
                    f"Assign at most {MAX_ARTIST_FACETS} artist facets",
                )
            else:
                to_add.append(item)

        attrs, fields, anchors = _metadata_attrs(
            current, kind, entity, list(plan.get("changes") or []), skipped
        )

        aliases: list[str] = []
        own = {entity["slug"], slugify_entity(entity["name"])} | {
            slugify_entity(alias) for alias in entity.get("aliases") or []
        }
        for item in plan.get("aliases") or []:
            alias = item["alias"]
            label = f"alias:{alias[:80]}"
            alias_slug = slugify_entity(alias)
            if alias_slug in own:
                _skip(skipped, label, "already applied")
                continue
            try:
                entity_writes._check_names(current, kind, [alias], entity["id"])
            except entity_writes.EntityConflictError:
                _skip(skipped, label, f"name or alias of another {kind}")
                continue
            own.add(alias_slug)
            aliases.append(alias)

        # Every check passed: write. A failure from here rolls everything back.
        # Membership writes are set-based: one DELETE, one INSERT and one
        # listener reset, whatever the number of selected artists.
        changed = entity_writes._remove_stored_members(
            current, kind, entity["id"], to_remove
        )
        changed += entity_writes._add_stored_members(
            current,
            kind,
            entity["id"],
            [(item["artist_id"], item.get("reason") or "") for item in to_add],
            source="ai",
            model=plan.get("model"),
        )
        mark_artists_listeners_facets_stale(current, changed)
        before_broader = current_value(kind, entity, "broader")
        if attrs:
            entity_writes.update_entity(kind, slug, attrs, session=current)
        if anchors:
            existing = [anchor["slug"] for anchor in entity.get("anchors") or []]
            entity_writes.set_anchors(
                slug, sorted({*existing, *anchors}), session=current
            )
        for alias in aliases:
            entity_writes.add_alias(kind, slug, alias, session=current)

        touched: list[str] = []
        if "broader" in attrs:
            touched += [
                f"scene:{value}"
                for value in (before_broader, attrs["broader"])
                if isinstance(value, str)
            ]
        touched += [f"label:{label_slug}" for label_slug in anchors]
        return {
            "slug": slug,
            "removed": to_remove,
            "added": [item["artist_id"] for item in to_add],
            "metadata_applied": fields,
            "aliases_added": aliases,
            "still_listed": [
                artist_id for artist_id in to_remove if artist_id in derived
            ],
            "skipped": skipped,
            "touched": touched,
        }


__all__ = ["apply_entity_refinement"]
