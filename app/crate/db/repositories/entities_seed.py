"""Import validated entity seed data using one transaction."""

from __future__ import annotations

from collections import defaultdict
from typing import cast

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.init_db import _MIGRATION_LOCK_ID
from crate.db.queries.entities import EntityKind, get_entity
from crate.db.repositories.entities import (
    _lock,
    assign_artist,
    create_entity,
    set_description,
    update_entity,
)
from crate.db.repositories.genres_assignments import set_artist_genres
from crate.db.repositories.genres_taxonomy_nodes import upsert_genre_taxonomy_node
from crate.db.schema_sections.entities_v183 import create_entity_tables_v183
from crate.db.tx import optional_scope
from crate.entities import EntityValidationError, slugify_entity
from crate.entities_seed import EntitySeed, SeedReport, _parse, core_genre_slugs


class _SectionExecutor:
    def __init__(self, session: Session) -> None:
        self.session = session

    def execute(self, statement: str) -> None:
        self.session.execute(text(statement))


def _artists(current: Session, seed: EntitySeed):
    rows = [row for entries in seed.memberships.values() for row in entries]
    ids = {
        int(row["artist_id"]) for row in rows if row["artist_id"].lstrip("-").isdigit()
    }
    names = {row["artist_name"] for row in rows if row["artist_name"]}
    artists = current.execute(
        text(
            "SELECT id, name FROM library_artists WHERE id = ANY(:ids) OR name = ANY(:names)"
        ),
        {"ids": list(ids), "names": list(names)},
    ).all()
    return {row.id: row for row in artists}, {row.name: row for row in artists}


def _prepare_entities(current: Session) -> None:
    revision = current.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar_one()
    if revision == "182":
        current.execute(
            text("SELECT pg_advisory_xact_lock(:id)"), {"id": _MIGRATION_LOCK_ID}
        )
        create_entity_tables_v183(_SectionExecutor(current))
        # Query helpers need assignment views during the pre-migration import.
        from crate.db.schema_sections.entities_v183 import (
            create_entity_assignment_views_v183,
        )

        create_entity_assignment_views_v183(_SectionExecutor(current))
    _lock(current)


def _upsert_entities(
    current: Session, seed: EntitySeed, genres: dict[str, str]
) -> None:
    for entity_kind, entries in (("scene", seed.scenes), ("label", seed.labels)):
        kind = cast(EntityKind, entity_kind)
        for slug, row in entries.items():
            existing = get_entity(kind, slug, session=current)
            attributes = {
                key: value
                for key, value in row.items()
                if key not in {"broader", "description"}
            }
            attributes["reviewed"] = True
            if genre := row.get("genre_slug"):
                attributes["genre_slug"] = genres[genre]
            if existing is None:
                saved = create_entity(kind, attributes, source="seed", session=current)
            elif existing["source"] in ("seed", "migrated"):
                if kind == "label":
                    attributes["musicbrainz_mbid"] = existing["musicbrainz_mbid"]
                    attributes["discogs_ids"] = existing["discogs_ids"]
                saved = update_entity(kind, slug, attributes, session=current)
            else:
                continue
            if row.get("description") and not saved["description"]:
                set_description(
                    kind,
                    saved["slug"],
                    row["description"],
                    source="seed",
                    session=current,
                )

    for slug, row in seed.scenes.items():
        if broader := row.get("broader"):
            existing = get_entity("scene", slug, session=current)
            if existing and existing["source"] in ("seed", "migrated"):
                update_entity("scene", slug, {"broader": broader}, session=current)


def import_seed_files(
    files: dict[str, str], *, dry_run: bool = False, session: Session | None = None
) -> SeedReport:
    with optional_scope(session) as current:
        genre_rows = current.execute(
            text("""
            SELECT slug, slug AS ref FROM genre_taxonomy_nodes
            UNION ALL
            SELECT node.slug, alias.alias_slug AS ref FROM genre_taxonomy_aliases alias
            JOIN genre_taxonomy_nodes node ON node.id = alias.genre_id
        """)
        ).all()
        canonical = core_genre_slugs()
        canonical.update({row.ref: row.slug for row in genre_rows})
        seed = _parse(files, set(canonical))
        if seed.problems:
            raise EntityValidationError(*seed.problems)
        report = SeedReport(len(seed.scenes), len(seed.labels), len(seed.genres))
        for slug in seed.genres:
            canonical.setdefault(slug, slug)
        if not dry_run:
            _prepare_entities(current)
            for slug, name in seed.genres.items():
                upsert_genre_taxonomy_node(canonical[slug], name=name, session=current)
            _upsert_entities(current, seed, canonical)

        by_id, by_name = _artists(current, seed)
        genres_by_artist = defaultdict(set)
        unresolved = set()
        for collection, entries in seed.memberships.items():
            for row in entries:
                raw_id, name = row["artist_id"], row["artist_name"]
                artist = (
                    by_id.get(int(raw_id)) if raw_id.lstrip("-").isdigit() else None
                )
                artist = artist or by_name.get(name)
                if artist is None:
                    unresolved.add(f"{raw_id} {name}".strip())
                    continue
                setattr(report, collection, getattr(report, collection) + 1)
                if collection == "artist_genres":
                    genres_by_artist[artist.name].add(
                        canonical[slugify_entity(row["genre"])]
                    )
                elif not dry_run:
                    kind = "scene" if collection == "artist_scenes" else "label"
                    assign_artist(
                        kind,
                        artist.id,
                        row[f"{kind}_slug"],
                        source="seed",
                        evidence=row.get("evidence", ""),
                        role=row.get("role"),
                        session=current,
                    )
        if genres_by_artist and not dry_run:
            _apply_genre_links(current, genres_by_artist)
        report.unresolved_artists = sorted(unresolved)
        return report


def _apply_genre_links(current: Session, genres_by_artist: dict[str, set[str]]) -> None:
    existing = current.execute(
        text("""
            SELECT assignment.artist_name, genre.name
            FROM artist_genres assignment JOIN genres genre ON genre.id = assignment.genre_id
            WHERE assignment.source = 'seed' AND assignment.artist_name = ANY(:artists)
        """),
        {"artists": list(genres_by_artist)},
    ).all()
    names_by_artist = defaultdict(set)
    for row in existing:
        names_by_artist[row.artist_name].add(row.name)
    slugs = sorted(set().union(*genres_by_artist.values()))
    names = dict(
        current.execute(
            text(
                "SELECT slug, name FROM genre_taxonomy_nodes WHERE slug = ANY(:slugs)"
            ),
            {"slugs": slugs},
        ).all()
    )
    for artist, assignments in genres_by_artist.items():
        all_names = names_by_artist[artist] | {names[slug] for slug in assignments}
        set_artist_genres(
            artist, [(name, 1.0, "seed") for name in sorted(all_names)], session=current
        )


__all__ = ["import_seed_files"]
