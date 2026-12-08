"""Queries and transactional updates for entity enrichment tasks."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.queries.entities import EntityKind, get_entity, get_entity_page
from crate.db.repositories.entities import _lock, assign_artist
from crate.db.tx import optional_scope, read_scope


def artist_ids_without_entities(
    *, limit: int, session: Session | None = None
) -> list[int]:
    def _impl(current: Session) -> list[int]:
        return list(
            current.execute(
                text("""
            SELECT artist.id FROM library_artists artist
            WHERE NOT EXISTS (SELECT 1 FROM artist_scene_assignments WHERE artist_id = artist.id)
              AND NOT EXISTS (SELECT 1 FROM artist_label_assignments WHERE artist_id = artist.id)
            ORDER BY artist.id LIMIT :limit
        """),
                {"limit": limit},
            ).scalars()
        )

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def has_new_artist_entity_task(
    artist_id: int, *, session: Session | None = None
) -> bool:
    def _impl(current: Session) -> bool:
        return current.execute(
            text("""
            SELECT EXISTS (
                SELECT 1 FROM tasks WHERE type = 'infer_entity_artist'
                AND dedup_key = :key AND params_json->>'trigger' = 'new_artist'
                AND status = 'completed'
            )
        """),
            {"key": f"artist-entities:{artist_id}"},
        ).scalar_one()

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def latest_entity_suggestion(
    artist_id: int, *, session: Session | None = None
) -> str | None:
    def _impl(current: Session) -> str | None:
        return current.execute(
            text("""
            SELECT id FROM tasks
            WHERE type = 'infer_entity_artist' AND dedup_key = :key AND status = 'completed'
              AND params_json->>'trigger' IN ('new_artist', 'sweep')
              AND result_json->>'saved' = 'false'
              AND COALESCE(result_json->>'approved', 'false') = 'false'
              AND result_json->>'status' IS DISTINCT FROM 'deferred'
              AND (result_json->'scenes' <> '[]'::jsonb OR result_json->'labels' <> '[]'::jsonb)
            ORDER BY updated_at DESC, id LIMIT 1
        """),
            {"key": f"artist-entities:{artist_id}"},
        ).scalar_one_or_none()

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def mark_entity_suggestion_approved(
    task_id: str, artist_id: int, *, session: Session | None = None
) -> None:
    with optional_scope(session) as current:
        current.execute(
            text("""
            UPDATE tasks SET result_json = result_json || '{"approved":true}'::jsonb
            WHERE id = :id AND type = 'infer_entity_artist' AND status = 'completed'
              AND params_json->>'artist_id' = :artist
        """),
            {"id": task_id, "artist": str(artist_id)},
        )


def apply_vocabulary_matches(
    artist_id: int,
    candidates: Sequence[dict],
    *,
    model: str,
    session: Session | None = None,
) -> int:
    with optional_scope(session) as current:
        _lock(current)
        found = current.execute(
            text("SELECT id FROM library_artists WHERE id = :id FOR UPDATE"),
            {"id": artist_id},
        ).scalar_one_or_none()
        if found is None:
            return 0
        applied = 0
        for candidate in candidates:
            kind, slug = candidate.get("type"), candidate.get("entity_slug")
            if (
                kind not in ("scene", "label")
                or not slug
                or candidate.get("new_entity")
                or candidate.get("origin") != "ai"
                or candidate.get("unsupported")
            ):
                continue
            entity = get_entity(kind, slug, session=current)
            if entity is None:
                continue
            assign_artist(
                kind,
                artist_id,
                entity["slug"],
                source="ai",
                model=model,
                evidence=candidate.get("rationale", ""),
                session=current,
            )
            applied += 1
        return applied


def get_entity_description_context(
    kind: EntityKind, slug: str, *, session: Session | None = None
) -> dict | None:
    def _impl(current: Session) -> dict | None:
        entity = get_entity_page(kind, slug, limit=12, session=current)
        if entity is None:
            return None
        members = {member["name"]: member for member in entity["members"]}
        rows = current.execute(
            text("""
            SELECT assignment.artist_name,
                   (array_agg(genre.name ORDER BY assignment.weight DESC, genre.name))[1:8] AS genres
            FROM artist_genres assignment JOIN genres genre ON genre.id = assignment.genre_id
            WHERE assignment.artist_name = ANY(:names)
            GROUP BY assignment.artist_name
        """),
            {"names": list(members)},
        ).mappings()
        for row in rows:
            members[row["artist_name"]]["genres"] = row["genres"]
        return entity

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = [
    "apply_vocabulary_matches",
    "artist_ids_without_entities",
    "get_entity_description_context",
    "has_new_artist_entity_task",
    "latest_entity_suggestion",
    "mark_entity_suggestion_approved",
]
