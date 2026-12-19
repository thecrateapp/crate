"""Transactional scene and label writes."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from hashlib import md5
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from crate.db.jobs.user_listening_projections import (
    mark_artist_listeners_facets_stale,
    mark_entity_listeners_facets_stale,
)
from crate.db.queries.entities import EntityKind, _entity_table, get_entity
from crate.db.tx import optional_scope
from crate.entities import (
    ASSIGNMENT_SOURCES,
    ENTITY_SOURCES,
    EntityValidationError,
    slugify_entity,
    validate_label,
    validate_scene,
)
from crate.genre_facets import MAX_ARTIST_FACETS

_FIELDS = {
    "scene": (
        "name",
        "country",
        "kind",
        "place",
        "genre_slug",
        "first_year",
        "last_year",
        "broader_id",
        "reviewed",
    ),
    "label": ("name", "country", "musicbrainz_mbid", "discogs_ids", "reviewed"),
}


class EntityConflictError(ValueError):
    """The proposed change conflicts with an existing entity."""


class EntityInUseError(EntityConflictError):
    """The entity still has members."""


class EntityNotFoundError(LookupError):
    """An entity or artist does not exist."""


class EntityAssignmentLimitError(EntityValidationError):
    """The artist has no room for an additional direct membership."""


def _lock(session: Session) -> None:
    # Operations can write both namespaces in a single transaction. One lock
    # protects cross-table alias checks and keeps lock acquisition ordered.
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('entities:write'))"))


def _require(session: Session, kind: EntityKind, slug: str) -> dict:
    entity = get_entity(kind, slug, session=session)
    if entity is None:
        raise EntityNotFoundError(f"Unknown {kind}: {slug}")
    return entity


def _check_names(
    session: Session, kind: EntityKind, values: Sequence[str], entity_id: int = 0
) -> None:
    table = _entity_table(kind)
    slugs = {slugify_entity(value) for value in values}
    rows = session.execute(
        text(f"""
        SELECT id, slug, name FROM {table}
        UNION ALL
        SELECT {kind}_id, alias_slug, alias_name FROM {kind}_aliases
    """)
    ).all()
    for owner, slug, name in rows:
        if owner != entity_id and (slug in slugs or slugify_entity(name) in slugs):
            raise EntityConflictError(f"Name or alias already in use: {name}")


def _below(session: Session, child: int, ancestor: int) -> bool:
    return session.execute(
        text("""
            WITH RECURSIVE lineage AS (
                SELECT id, broader_id FROM scenes WHERE id = :child
                UNION
                SELECT scene.id, scene.broader_id FROM scenes scene
                JOIN lineage ON scene.id = lineage.broader_id
            )
            SELECT EXISTS (SELECT 1 FROM lineage WHERE id = :ancestor)
        """),
        {"child": child, "ancestor": ancestor},
    ).scalar_one()


def _prepare(session: Session, kind: EntityKind, attrs: Mapping[str, Any]) -> dict:
    entity = validate_scene(attrs) if kind == "scene" else validate_label(attrs)
    entity.setdefault("reviewed", False)
    if kind == "scene":
        if "broader" in attrs:
            broader_slug = attrs["broader"]
            entity["broader_id"] = (
                _require(session, "scene", broader_slug)["id"] if broader_slug else None
            )
        if genre := entity.get("genre_slug") or entity.get("genre"):
            entity["genre_slug"] = slugify_entity(genre)
        else:
            entity["genre_slug"] = None
    else:
        entity["discogs_ids"] = json.dumps(entity.get("discogs_ids") or [])
        mbid = (entity.get("musicbrainz_mbid") or "").strip().lower()
        entity["musicbrainz_mbid"] = mbid or None
    return entity


def _field_parameter(field: str) -> str:
    return f"CAST(:{field} AS jsonb)" if field == "discogs_ids" else f":{field}"


def _add_alias(session: Session, kind: EntityKind, entity: Mapping, alias: str) -> None:
    alias = " ".join(alias.split())
    slug = slugify_entity(alias)
    if not slug:
        raise EntityValidationError("alias must produce a nonempty slug")
    if slug in (entity["slug"], slugify_entity(entity["name"])):
        return
    _check_names(session, kind, [alias], entity["id"])
    session.execute(
        text(f"""
            INSERT INTO {kind}_aliases (alias_slug, alias_name, {kind}_id)
            VALUES (:slug, :name, :id) ON CONFLICT DO NOTHING
        """),
        {"slug": slug, "name": alias, "id": entity["id"]},
    )


def _check_mbid(session: Session, mbid: str | None, entity_id: int = 0) -> None:
    if (
        mbid is not None
        and session.execute(
            text(
                "SELECT label_id FROM entity_label_mbids WHERE musicbrainz_mbid = :mbid AND label_id <> :id"
            ),
            {"mbid": mbid, "id": entity_id},
        ).first()
        is not None
    ):
        raise EntityConflictError("MusicBrainz MBID already in use")


def create_entity(
    kind: EntityKind,
    attrs: Mapping[str, Any],
    *,
    source: str,
    session: Session | None = None,
) -> dict:
    table = _entity_table(kind)
    if source not in ENTITY_SOURCES:
        raise EntityValidationError("unknown entity source")
    with optional_scope(session) as current:
        _lock(current)
        entity = _prepare(current, kind, attrs)
        _check_names(
            current, kind, [entity["name"], entity["slug"], *entity["aliases"]]
        )
        if kind == "label":
            _check_mbid(current, entity["musicbrainz_mbid"])
        fields = ("slug", "source", *_FIELDS[kind])
        params = {field: entity.get(field) for field in fields} | {"source": source}
        try:
            with current.begin_nested():
                current.execute(
                    text(f"""
                    INSERT INTO {table} ({", ".join(fields)})
                    VALUES ({", ".join(map(_field_parameter, fields))})
                """),
                    params,
                )
        except IntegrityError as error:
            _write_error(error)
        saved = _require(current, kind, entity["slug"])
        for alias in entity["aliases"]:
            _add_alias(current, kind, saved, alias)
        _save_description_attrs(current, kind, entity["slug"], attrs)
        return _require(current, kind, entity["slug"])


def _write_error(error: IntegrityError) -> None:
    code = getattr(error.orig, "pgcode", None)
    if code == "23505":
        raise EntityConflictError("Entity name, slug or MBID already in use") from error
    if code in ("23503", "23514"):
        raise EntityValidationError(
            "Invalid entity reference or field value"
        ) from error
    raise error


def update_entity(
    kind: EntityKind,
    slug: str,
    attrs: Mapping[str, Any],
    *,
    session: Session | None = None,
) -> dict:
    table = _entity_table(kind)
    with optional_scope(session) as current:
        _lock(current)
        before = _require(current, kind, slug)
        entity = _prepare(
            current,
            kind,
            {
                **{field: before[field] for field in _FIELDS[kind]},
                **attrs,
                "slug": before["slug"],
                "aliases": attrs.get("aliases", ()),
            },
        )
        _check_names(current, kind, [entity["name"], *entity["aliases"]], before["id"])
        if (
            kind == "scene"
            and entity["broader_id"]
            and _below(current, entity["broader_id"], before["id"])
        ):
            raise EntityConflictError("A broader scene would create a cycle")
        if kind == "label":
            _check_mbid(current, entity["musicbrainz_mbid"], before["id"])
        fields = _FIELDS[kind]
        try:
            with current.begin_nested():
                current.execute(
                    text(f"""
                    UPDATE {table}
                    SET {", ".join(f"{field} = {_field_parameter(field)}" for field in fields)}
                    WHERE id = :id
                """),
                    {field: entity.get(field) for field in fields}
                    | {"id": before["id"]},
                )
        except IntegrityError as error:
            _write_error(error)
        for alias in entity["aliases"]:
            _add_alias(current, kind, before, alias)
        _save_description_attrs(current, kind, before["slug"], attrs)
        return _require(current, kind, before["slug"])


def _save_description_attrs(
    session: Session, kind: EntityKind, slug: str, attrs: Mapping[str, Any]
) -> None:
    if attrs.get("description") is not None:
        set_description(
            kind,
            slug,
            attrs["description"],
            source=attrs.get("description_source", "manual"),
            model=attrs.get("description_model"),
            session=session,
        )


def delete_entity(
    kind: EntityKind, slug: str, *, session: Session | None = None
) -> None:
    table = _entity_table(kind)
    with optional_scope(session) as current:
        _lock(current)
        entity = _require(current, kind, slug)
        if entity["artist_count"]:
            raise EntityInUseError(f"{kind.capitalize()} still has members")
        current.execute(
            text(f"DELETE FROM {table} WHERE id = :id"), {"id": entity["id"]}
        )


def add_alias(
    kind: EntityKind, slug: str, alias: str, *, session: Session | None = None
) -> dict:
    with optional_scope(session) as current:
        _lock(current)
        entity = _require(current, kind, slug)
        _add_alias(current, kind, entity, alias)
        return _require(current, kind, slug)


def remove_alias(
    kind: EntityKind, slug: str, alias: str, *, session: Session | None = None
) -> dict:
    with optional_scope(session) as current:
        _lock(current)
        entity = _require(current, kind, slug)
        current.execute(
            text(
                f"DELETE FROM {kind}_aliases WHERE {kind}_id = :id AND alias_slug = :alias"
            ),
            {"id": entity["id"], "alias": slugify_entity(alias)},
        )
        return _require(current, kind, entity["slug"])


def merge_entities(
    kind: EntityKind,
    source_slug: str,
    target_slug: str,
    *,
    session: Session | None = None,
) -> dict:
    table = _entity_table(kind)
    with optional_scope(session) as current:
        _lock(current)
        source = _require(current, kind, source_slug)
        target = _require(current, kind, target_slug)
        ids = {"source": source["id"], "target": target["id"]}
        if source["id"] == target["id"]:
            raise EntityConflictError("Choose a different destination")
        # Before the source is deleted: its rollup rows name its listeners.
        mark_entity_listeners_facets_stale(current, kind, source["id"])
        role = ", role" if kind == "label" else ""
        current.execute(
            text(f"""
            INSERT INTO artist_{kind}s (artist_id, {kind}_id, source, model, evidence, created_at{role})
            SELECT artist_id, :target, source, model, evidence, created_at{role}
            FROM artist_{kind}s WHERE {kind}_id = :source
            ON CONFLICT DO NOTHING
        """),
            ids,
        )
        other = "label_id" if kind == "scene" else "scene_id"
        current.execute(
            text(f"""
            INSERT INTO scene_labels ({kind}_id, {other})
            SELECT :target, {other} FROM scene_labels WHERE {kind}_id = :source
            ON CONFLICT DO NOTHING
        """),
            ids,
        )
        current.execute(
            text(f"""
            INSERT INTO genre_raw_tag_entities (genre_id, {kind}_id)
            SELECT genre_id, :target FROM genre_raw_tag_entities WHERE {kind}_id = :source
            ON CONFLICT DO NOTHING
        """),
            ids,
        )
        if kind == "scene":
            if _below(current, target["id"], source["id"]):
                current.execute(
                    text("""
                    UPDATE scenes SET broader_id = :parent WHERE id = :target
                """),
                    {**ids, "parent": source["broader_id"]},
                )
            current.execute(
                text("""
                UPDATE scenes SET broader_id = :target WHERE broader_id = :source
            """),
                ids,
            )
        else:
            _move_label_mbids(current, source, target)
        current.execute(
            text(
                f"UPDATE {kind}_aliases SET {kind}_id = :target WHERE {kind}_id = :source"
            ),
            ids,
        )
        current.execute(text(f"DELETE FROM {table} WHERE id = :source"), ids)
        current.execute(
            text(f"""
            INSERT INTO {kind}_aliases (alias_slug, alias_name, {kind}_id)
            VALUES (:slug, :name, :target) ON CONFLICT DO NOTHING
        """),
            {**ids, "slug": source["slug"], "name": source["name"]},
        )
        _add_alias(current, kind, target, source["name"])
        return _require(current, kind, target["slug"])


def _move_label_mbids(session: Session, source: dict, target: dict) -> None:
    ids = {"source": source["id"], "target": target["id"]}
    session.execute(
        text("""
        UPDATE label_mbid_aliases SET label_id = :target WHERE label_id = :source
    """),
        ids,
    )
    if mbid := source["musicbrainz_mbid"]:
        session.execute(
            text("""
            INSERT INTO label_mbid_aliases (musicbrainz_mbid, label_id)
            VALUES (:mbid, :target) ON CONFLICT DO NOTHING
        """),
            {**ids, "mbid": mbid},
        )


# Per-user scene/label rollups (user_scene_stats, user_label_stats) are built
# from the membership at refresh time. A stored membership change (assign,
# unassign, replace, merge) resets ``facet_stats_version`` for the users who
# heard the affected artists, and the bounded backfill sweep rebuilds them.
# Deleting an entity needs nothing: it must have no members, and its rollup
# rows go by FK cascade. Out of scope: tag-derived membership
# (set_raw_tag_links, artist tag changes) and catalog-derived membership do
# not reset anything; those users catch up on their next refresh.
def _assign(
    session: Session, kind: EntityKind, artist_id: int, entity: dict, options: Mapping
) -> bool:
    """Upsert one stored membership; ``True`` when the row is new."""
    if options["source"] not in ASSIGNMENT_SOURCES:
        raise EntityValidationError("unknown assignment source")
    role_cols = ", role" if kind == "label" else ""
    role_values = ", :role" if kind == "label" else ""
    role_update = ", role = EXCLUDED.role" if kind == "label" else ""
    inserted = session.execute(
        text(f"""
        INSERT INTO artist_{kind}s (artist_id, {kind}_id, source, model, evidence{role_cols})
        VALUES (:artist, :entity, :source, :model, :evidence{role_values})
        ON CONFLICT (artist_id, {kind}_id) DO UPDATE SET
            source = EXCLUDED.source, model = EXCLUDED.model, evidence = EXCLUDED.evidence
            {role_update}
        WHERE artist_{kind}s.source <> 'manual' OR EXCLUDED.source = 'manual'
        RETURNING (xmax = 0) AS inserted
    """),
        {
            "artist": artist_id,
            "entity": entity["id"],
            "source": options["source"],
            "model": options.get("model"),
            "evidence": options.get("evidence") or "",
            "role": options.get("role"),
        },
    ).scalar_one_or_none()
    return bool(inserted)


def _require_artist(session: Session, artist_id: int) -> None:
    found = session.execute(
        text("SELECT id FROM library_artists WHERE id = :id"),
        {"id": artist_id},
    ).first()
    if found is None:
        raise EntityNotFoundError(f"Unknown artist: {artist_id}")


def _check_assignment_capacity(
    session: Session, kind: EntityKind, artist_id: int, entity_id: int
) -> None:
    has_capacity = session.execute(
        text(f"""
        SELECT EXISTS (
            SELECT 1 FROM artist_{kind}s WHERE artist_id = :artist AND {kind}_id = :entity
        ) OR (
            (SELECT count(*) FROM library_artist_facets WHERE artist_id = :artist)
            + (SELECT count(*) FROM artist_scenes WHERE artist_id = :artist)
            + (SELECT count(*) FROM artist_labels WHERE artist_id = :artist)
        ) < :cap
        """),
        {"artist": artist_id, "entity": entity_id, "cap": MAX_ARTIST_FACETS},
    ).scalar_one()
    if not has_capacity:
        raise EntityAssignmentLimitError(
            f"Assign at most {MAX_ARTIST_FACETS} artist facets"
        )


def _artists_without_room(session: Session, artist_ids: Sequence[int]) -> set[int]:
    """The artists whose direct facet memberships already reach the cap.

    The set form of `_check_assignment_capacity` for artists that are not yet
    members of the entity; the caller holds `_lock`.
    """
    if not artist_ids:
        return set()
    return set(
        session.execute(
            text("""
            SELECT artist_id FROM (
                SELECT artist_id FROM library_artist_facets WHERE artist_id = ANY(:ids)
                UNION ALL
                SELECT artist_id FROM artist_scenes WHERE artist_id = ANY(:ids)
                UNION ALL
                SELECT artist_id FROM artist_labels WHERE artist_id = ANY(:ids)
            ) used
            GROUP BY artist_id HAVING count(*) >= :cap
            """),
            {"ids": sorted(set(artist_ids)), "cap": MAX_ARTIST_FACETS},
        ).scalars()
    )


def _remove_stored_members(
    session: Session, kind: EntityKind, entity_id: int, artist_ids: Sequence[int]
) -> list[int]:
    """Delete the stored non-manual memberships of the artists in one statement.

    A manual row is never removed. Returns the artists whose row went; the
    caller holds `_lock` and resets their listeners' facet rollups.
    """
    if not artist_ids:
        return []
    return list(
        session.execute(
            text(f"""
            DELETE FROM artist_{kind}s
            WHERE {kind}_id = :entity AND artist_id = ANY(:ids) AND source <> 'manual'
            RETURNING artist_id
            """),
            {"entity": entity_id, "ids": sorted(set(artist_ids))},
        ).scalars()
    )


def _add_stored_members(
    session: Session,
    kind: EntityKind,
    entity_id: int,
    items: Sequence[tuple[int, str]],
    *,
    source: str,
    model: str | None,
) -> list[int]:
    """Insert new memberships, `(artist_id, evidence)` each, in one statement.

    An existing row (manual or not) is never replaced. Returns the artists that
    got a new row; the caller holds `_lock`, has checked capacity and resets
    their listeners' facet rollups.
    """
    if source not in ASSIGNMENT_SOURCES:
        raise EntityValidationError("unknown assignment source")
    if not items:
        return []
    return list(
        session.execute(
            text(f"""
            INSERT INTO artist_{kind}s (artist_id, {kind}_id, source, model, evidence)
            SELECT item.artist_id, :entity, :source, :model, item.evidence
            FROM unnest(CAST(:ids AS integer[]), CAST(:evidence AS text[]))
                AS item(artist_id, evidence)
            ON CONFLICT (artist_id, {kind}_id) DO NOTHING
            RETURNING artist_id
            """),
            {
                "entity": entity_id,
                "source": source,
                "model": model,
                "ids": [artist_id for artist_id, _evidence in items],
                "evidence": [evidence or "" for _artist_id, evidence in items],
            },
        ).scalars()
    )


def assign_artist(
    kind: EntityKind,
    artist_id: int,
    slug: str,
    *,
    source: str,
    model: str | None = None,
    evidence: str = "",
    role: str | None = None,
    session: Session | None = None,
) -> None:
    with optional_scope(session) as current:
        _lock(current)
        _require_artist(current, artist_id)
        entity = _require(current, kind, slug)
        if source != "seed":
            _check_assignment_capacity(current, kind, artist_id, entity["id"])
        if _assign(
            current,
            kind,
            artist_id,
            entity,
            {"source": source, "model": model, "evidence": evidence, "role": role},
        ):
            mark_artist_listeners_facets_stale(current, artist_id)


def unassign_artist(
    kind: EntityKind, artist_id: int, slug: str, *, session: Session | None = None
) -> None:
    with optional_scope(session) as current:
        _lock(current)
        _require_artist(current, artist_id)
        entity = _require(current, kind, slug)
        result = current.execute(
            text(
                f"DELETE FROM artist_{kind}s WHERE artist_id = :artist AND {kind}_id = :entity"
            ),
            {"artist": artist_id, "entity": entity["id"]},
        )
        removed = cast(CursorResult, result).rowcount
        if removed:
            mark_artist_listeners_facets_stale(current, artist_id)


def replace_artist_assignments(
    kind: EntityKind,
    artist_id: int,
    items: Sequence[Mapping],
    *,
    session: Session | None = None,
) -> None:
    with optional_scope(session) as current:
        _lock(current)
        _require_artist(current, artist_id)
        resolved = [(_require(current, kind, item["slug"]), item) for item in items]
        existing = set(
            current.execute(
                text(f"SELECT {kind}_id FROM artist_{kind}s WHERE artist_id = :artist"),
                {"artist": artist_id},
            ).scalars()
        )
        changed = False
        for entity, item in resolved:
            if entity["id"] not in existing:
                changed |= _assign(current, kind, artist_id, entity, item)
        result = current.execute(
            text(f"""
            DELETE FROM artist_{kind}s WHERE artist_id = :artist AND NOT ({kind}_id = ANY(:ids))
        """),
            {
                "artist": artist_id,
                "ids": [entity["id"] for entity, _item in resolved],
            },
        )
        changed |= bool(cast(CursorResult, result).rowcount)
        if changed:
            mark_artist_listeners_facets_stale(current, artist_id)


def set_description(
    kind: EntityKind,
    slug: str,
    description: str,
    *,
    source: str,
    model: str | None = None,
    session: Session | None = None,
) -> dict:
    table = _entity_table(kind)
    if source not in ("seed", "manual", "ai"):
        raise EntityValidationError("unknown description source")
    with optional_scope(session) as current:
        _lock(current)
        entity = _require(current, kind, slug)
        current.execute(
            text(f"""
            UPDATE {table} SET description = :description, description_source = :source,
                description_model = :model, description_updated_at = now()
            WHERE id = :id
        """),
            {
                "description": description,
                "source": source,
                "model": model,
                "id": entity["id"],
            },
        )
        return _require(current, kind, entity["slug"])


def set_cover_path(
    kind: EntityKind,
    slug: str,
    cover_path: str | None,
    *,
    session: Session | None = None,
) -> dict:
    table = _entity_table(kind)
    with optional_scope(session) as current:
        _lock(current)
        entity = _require(current, kind, slug)
        current.execute(
            text(f"UPDATE {table} SET cover_path = :cover_path WHERE id = :id"),
            {"cover_path": cover_path, "id": entity["id"]},
        )
        return _require(current, kind, entity["slug"])


def set_anchors(
    scene_slug: str, label_slugs: Sequence[str], *, session: Session | None = None
) -> dict:
    with optional_scope(session) as current:
        _lock(current)
        scene = _require(current, "scene", scene_slug)
        labels = sorted(
            {_require(current, "label", slug)["id"] for slug in label_slugs}
        )
        current.execute(
            text(
                "DELETE FROM scene_labels WHERE scene_id = :scene AND NOT (label_id = ANY(:ids))"
            ),
            {"scene": scene["id"], "ids": labels},
        )
        if labels:
            current.execute(
                text("""
                INSERT INTO scene_labels (scene_id, label_id)
                SELECT :scene, unnest(CAST(:ids AS integer[])) ON CONFLICT DO NOTHING
            """),
                {"scene": scene["id"], "ids": labels},
            )
        return _require(current, "scene", scene["slug"])


def set_raw_tag_links(
    kind: EntityKind,
    slug: str,
    genre_slugs: Sequence[str],
    *,
    session: Session | None = None,
) -> dict:
    with optional_scope(session) as current:
        _lock(current)
        entity = _require(current, kind, slug)
        slugs = set(genre_slugs)
        linked_tags = {
            row.slug: row.id
            for row in current.execute(
                text("""
                SELECT genre.slug, genre.id
                FROM genres genre
                JOIN genre_taxonomy_raw_tag_classifications classification
                  ON classification.genre_id = genre.id
                WHERE genre.slug = ANY(:slugs) AND classification.classification = 'hybrid'
                FOR SHARE OF classification
                """),
                {"slugs": sorted(slugs)},
            ).all()
        }
        if missing := slugs - linked_tags.keys():
            raise EntityValidationError(
                f"Raw tags must be classified as hybrid: {', '.join(sorted(missing))}"
            )
        parameters = {"entity": entity["id"], "ids": sorted(linked_tags.values())}
        current.execute(
            text(f"""
            DELETE FROM genre_raw_tag_entities
            WHERE {kind}_id = :entity AND NOT (genre_id = ANY(:ids))
            """),
            parameters,
        )
        if linked_tags:
            current.execute(
                text(f"""
                INSERT INTO genre_raw_tag_entities (genre_id, {kind}_id)
                SELECT unnest(CAST(:ids AS integer[])), :entity ON CONFLICT DO NOTHING
                """),
                parameters,
            )
        return _require(current, kind, entity["slug"])


def get_or_create_label_by_mbid(
    mbid: str, name: str, *, session: Session | None = None
) -> dict:
    mbid = mbid.strip().lower()
    if not mbid:
        raise EntityValidationError("MusicBrainz MBID is required")
    with optional_scope(session) as current:
        _lock(current)
        canonical = current.execute(
            text("""
            SELECT label.slug FROM entity_label_mbids identity
            JOIN labels label ON label.id = identity.label_id
            WHERE identity.musicbrainz_mbid = :mbid
        """),
            {"mbid": mbid},
        ).scalar_one_or_none()
        if canonical:
            return _require(current, "label", canonical)
        same_name = get_entity("label", name, session=current)
        if same_name and not same_name["musicbrainz_mbid"]:
            return update_entity(
                "label", same_name["slug"], {"musicbrainz_mbid": mbid}, session=current
            )
        base = slugify_entity(name)
        attrs = {"name": name, "musicbrainz_mbid": mbid}
        try:
            return create_entity("label", attrs, source="migrated", session=current)
        except EntityConflictError:
            suffix = md5(mbid.encode(), usedforsecurity=False).hexdigest()
            return create_entity(
                "label",
                {**attrs, "name": f"{name} ({mbid})", "slug": f"{base}-{suffix}"},
                source="migrated",
                session=current,
            )


__all__ = [
    "EntityAssignmentLimitError",
    "EntityConflictError",
    "EntityInUseError",
    "EntityNotFoundError",
    "add_alias",
    "assign_artist",
    "create_entity",
    "delete_entity",
    "get_or_create_label_by_mbid",
    "merge_entities",
    "remove_alias",
    "replace_artist_assignments",
    "set_anchors",
    "set_cover_path",
    "set_description",
    "set_raw_tag_links",
    "unassign_artist",
    "update_entity",
]
