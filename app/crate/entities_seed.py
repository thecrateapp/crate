"""Load and validate scene and label seed CSV files."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Set
from dataclasses import asdict, dataclass, field
from io import StringIO
from pathlib import Path
from typing import Any

from crate.entities import (
    EntityValidationError,
    find_alias_conflicts,
    slugify_entity,
    validate_label,
    validate_scene,
)
from crate.genre_taxonomy import get_core_taxonomy_descriptor

DEFAULT_VOCABULARY_DIR = Path(__file__).with_name("seeds") / "entities"
VOCABULARY = ("scenes", "labels", "genres")
MEMBERSHIPS = ("artist_scenes", "artist_labels", "artist_genres")


@dataclass
class SeedReport:
    scenes: int = 0
    labels: int = 0
    genres: int = 0
    artist_scenes: int = 0
    artist_labels: int = 0
    artist_genres: int = 0
    unresolved_artists: list[str] = field(default_factory=list)


@dataclass
class EntitySeed:
    scenes: dict
    labels: dict
    genres: dict
    memberships: dict[str, list[dict]]
    problems: list[str]


def _files(directory: Path) -> dict[str, str]:
    if not directory.is_dir():
        raise EntityValidationError(f"Not a seed directory: {directory}")
    files = {}
    packaged = not any((directory / f"{name}.csv").exists() for name in VOCABULARY)
    for name in (*VOCABULARY, *MEMBERSHIPS):
        folder = (
            DEFAULT_VOCABULARY_DIR if packaged and name in VOCABULARY else directory
        )
        file = folder / f"{name}.csv"
        if file.is_file():
            files[name] = file.read_text(encoding="utf-8-sig")
    return files


def _rows(
    files: dict[str, str], name: str, required: tuple[str, ...], problems: list[str]
) -> list[dict]:
    if name not in files:
        if name in VOCABULARY:
            problems.append(f"missing {name}.csv")
        return []
    reader = csv.DictReader(StringIO(files[name]), strict=True)
    try:
        if not set(required).issubset(reader.fieldnames or ()):
            problems.append(f"{name}.csv requires columns {', '.join(required)}")
            return []
        rows = []
        for row in reader:
            if None in row or None in row.values():
                problems.append(f"{name}.csv:{reader.line_num}: wrong column count")
                continue
            rows.append({key: value.strip() for key, value in row.items()})
        return rows
    except csv.Error as error:
        problems.append(f"{name}.csv:{reader.line_num}: {error}")
        return []


def core_genre_slugs() -> dict[str, str]:
    return {
        slugify_entity(name): row["slug"]
        for row in get_core_taxonomy_descriptor(include_release=False)["genres"]
        for name in (row["slug"], row["name"], *row["aliases"])
    }


def _parse(files: dict[str, str], local_genres: Set[str] = frozenset()) -> EntitySeed:
    problems: list[str] = []
    seed = EntitySeed({}, {}, {}, {}, problems)
    for row in _rows(files, "genres", ("name", "kind"), problems):
        slug = slugify_entity(row["name"])
        if not slug or slug in seed.genres:
            problems.append(f"invalid or duplicate genre slug: {slug!r}")
            continue
        seed.genres[slug] = row["name"]

    known_genres = set(core_genre_slugs()) | set(seed.genres) | local_genres
    for name, validate, output in (
        ("scenes", validate_scene, seed.scenes),
        ("labels", validate_label, seed.labels),
    ):
        for row in _rows(files, name, ("slug", "name"), problems):
            slug = row["slug"]
            if not slug or slug in output:
                problems.append(f"invalid or duplicate {name} slug: {slug!r}")
                continue
            try:
                entry = validate({**row, "aliases": row.get("aliases", "").split("|")})
            except EntityValidationError as error:
                problems.extend(f"{slug}: {problem}" for problem in error.problems)
                continue
            genre = slugify_entity(row.get("genre_slug") or row.get("genre") or "")
            if genre and genre not in known_genres:
                problems.append(f"{slug}: unknown genre {genre}")
            entry["genre_slug"] = genre or None
            output[slug] = entry
        for slug, alias in find_alias_conflicts(
            {key: (*row["aliases"], row["name"]) for key, row in output.items()}
        ):
            problems.append(f"{name}: {slug} has a conflicting alias or name {alias}")

    for slug, row in seed.scenes.items():
        ancestors = {slug}
        broader = row.get("broader")
        while broader:
            if broader not in seed.scenes:
                problems.append(f"{slug}: missing broader scene {broader}")
                break
            if broader in ancestors:
                problems.append(f"{slug}: broader scene cycle")
                break
            ancestors.add(broader)
            broader = seed.scenes[broader].get("broader")

    for name, key, known in (
        ("artist_scenes", "scene_slug", seed.scenes),
        ("artist_labels", "label_slug", seed.labels),
        ("artist_genres", "genre", known_genres),
    ):
        rows = _rows(files, name, ("artist_id", "artist_name", key), problems)
        for row in rows:
            value = slugify_entity(row[key]) if key == "genre" else row[key]
            if value not in known:
                problems.append(f"{name}: unknown {key} {value}")
        seed.memberships[name] = rows
    return seed


def validate_seed(directory: Path) -> list[str]:
    try:
        return _parse(_files(directory)).problems
    except (OSError, UnicodeError, EntityValidationError) as error:
        return [str(error)]


def import_seed(
    directory: Path, *, dry_run: bool = False, session: Any = None
) -> SeedReport:
    return _import_files(_files(directory), dry_run=dry_run, session=session)


def _import_files(
    files: dict[str, str], *, dry_run: bool, session: Any = None
) -> SeedReport:
    from crate.db.repositories.entities_seed import import_seed_files

    return import_seed_files(files, dry_run=dry_run, session=session)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crate entities import-seed")
    parser.add_argument(
        "directory", nargs="?", type=Path, default=DEFAULT_VOCABULARY_DIR
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--stdin", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        files = json.load(sys.stdin) if args.stdin else _files(args.directory)
        report = _import_files(files, dry_run=args.dry_run)
    except (OSError, ValueError, LookupError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(asdict(report), indent=2, ensure_ascii=False))
    return 0


__all__ = ["DEFAULT_VOCABULARY_DIR", "SeedReport", "import_seed", "validate_seed"]


if __name__ == "__main__":
    sys.exit(main())
