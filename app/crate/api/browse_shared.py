from collections.abc import Callable, Iterable
from pathlib import Path

import mutagen

from crate.api._deps import (
    COVER_NAMES,
    exclude_dirs,
    extensions,
    library_path,
    safe_path,
)
from crate.audio import get_audio_files, read_tags
from crate.db.repositories.library import get_library_album
from crate.db.repositories.library_stats_reads import has_library_catalog_data
from crate.genre_facets import ARTIST_FACET_DIMENSIONS
from crate.genre_taxonomy import slugify_genre

import re as _re

ARTIST_PHOTO_NAMES = ["artist.jpg", "artist.png", "photo.jpg"]
_YEAR_PREFIX_RE = _re.compile(r"^\d{4}\s*[-–]\s*")


def display_name(folder_name: str) -> str:
    """Strip year prefix from album folder name for display."""
    return _YEAR_PREFIX_RE.sub("", folder_name)


def build_genre_profile(
    items: list[dict] | list[str], limit: int | None = None
) -> list[dict]:
    prepared: list[dict] = []

    for item in items:
        if isinstance(item, str):
            name = item.strip()
            if not name:
                continue
            prepared.append({"name": name, "slug": None, "weight": 1.0})
            continue

        name = str(item.get("name") or "").strip()
        if not name:
            continue
        weight = float(item.get("weight") or 0.0)
        prepared.append(
            {
                "name": name,
                "slug": item.get("slug"),
                "source": item.get("source"),
                "weight": max(weight, 0.0),
            }
        )

    if limit is not None:
        prepared = prepared[:limit]
    if not prepared:
        return []

    total_weight = sum(item["weight"] for item in prepared)
    if total_weight <= 0:
        total_weight = float(len(prepared))
        for item in prepared:
            item["weight"] = 1.0

    max_weight = max(item["weight"] for item in prepared)
    if max_weight <= 0:
        max_weight = 1.0

    result: list[dict] = []
    for item in prepared:
        share = item["weight"] / total_weight if total_weight else 0.0
        relative_percent = (
            int(round((item["weight"] / max_weight) * 100)) if max_weight else 0
        )
        result.append(
            {
                "name": item["name"],
                "slug": item.get("slug"),
                "source": item.get("source"),
                "weight": round(item["weight"], 4),
                "share": round(share, 4),
                "percent": max(1, relative_percent) if item["weight"] > 0 else 0,
            }
        )
    return result


def _hybrid_for_tag(
    slug: str,
    catalog: dict[str, dict],
    resolve_slug: Callable[[str], str | None],
) -> tuple[str, dict, dict] | None:
    canonical_slug = resolve_slug(slug) or slug
    node = catalog.get(canonical_slug, {})
    for raw_tag in node.get("raw_tags") or []:
        if raw_tag.get("slug") == slug:
            return canonical_slug, node, raw_tag
    return None


def build_artist_genre_profile(
    genre_rows: list[dict],
    catalog: dict[str, dict],
    resolve_slug: Callable[[str], str | None],
    *,
    artist_tags: list[str],
    limit: int,
) -> list[dict]:
    """Project hybrid tags to their canonical genre while keeping the raw rows intact."""
    indexed_slugs = {row.get("slug") for row in genre_rows}
    rows_by_slug: dict[str, dict] = {}

    def add_row(row: dict, hybrid: tuple[str, dict, dict] | None) -> None:
        if hybrid:
            slug, node, _ = hybrid
            row = {**row, "slug": slug, "name": node["name"]}
        else:
            source_slug = row.get("slug")
            canonical_slug = resolve_slug(source_slug) if source_slug else None
            canonical_node = catalog.get(canonical_slug or "")
            if canonical_slug and canonical_node and canonical_slug != source_slug:
                row = {
                    **row,
                    "slug": canonical_slug,
                    "name": canonical_node.get("name") or row["name"],
                }
        key = row.get("slug") or slugify_genre(row["name"])
        previous = rows_by_slug.get(key)
        if previous is None:
            rows_by_slug[key] = row
            return
        strongest = max((previous, row), key=lambda item: item.get("weight") or 0)
        is_manual = previous.get("source") == "manual" or row.get("source") == "manual"
        rows_by_slug[key] = {
            **strongest,
            "name": catalog.get(key, {}).get("name") or strongest["name"],
            "source": "manual" if is_manual else strongest.get("source"),
        }

    for row in genre_rows:
        slug = row.get("slug") or ""
        add_row(row, _hybrid_for_tag(slug, catalog, resolve_slug) if slug else None)

    # Enrichment metadata can arrive before the corresponding index row.
    for position, name in enumerate(artist_tags):
        slug = slugify_genre(name)
        if not slug or slug in indexed_slugs:
            continue
        hybrid = _hybrid_for_tag(slug, catalog, resolve_slug)
        if hybrid:
            add_row(
                {
                    "name": name,
                    "slug": slug,
                    "source": "enrichment",
                    "weight": max(0.1, 1.0 - position * 0.12),
                },
                hybrid,
            )
            indexed_slugs.add(slug)

    rows = sorted(
        rows_by_slug.values(), key=lambda row: row.get("weight") or 0, reverse=True
    )
    return build_genre_profile(rows, limit=limit)


def build_genre_facet_profile(
    catalog: dict[str, dict],
    resolve_slug: Callable[[str], str | None],
    *,
    artist_tags: Iterable[str],
    artist_facets: Iterable[dict] = (),
) -> list[dict]:
    """Combine approved artist facets with decompositions of the artist's original tags."""

    candidates = []
    for slug in dict.fromkeys(map(slugify_genre, artist_tags)):
        hybrid = _hybrid_for_tag(slug, catalog, resolve_slug) if slug else None
        if hybrid:
            candidates.extend(hybrid[2].get("facets") or [])

    candidates.extend(artist_facets)

    facets: dict[tuple[str, str], dict] = {}
    for facet in candidates:
        dimension = str(facet.get("dimension") or "").strip().lower()
        facet_slug = str(facet.get("slug") or "").strip().lower()
        name = str(facet.get("name") or "").strip()
        if dimension and facet_slug and name:
            facets.setdefault(
                (dimension, facet_slug),
                {"dimension": dimension, "slug": facet_slug, "name": name},
            )
    # Display priority, not alphabet: the hero shows only the first few facets,
    # and an approved scene used to sort last of all and fall off the end.
    priority = {
        dimension: position
        for position, dimension in enumerate(ARTIST_FACET_DIMENSIONS)
    }
    return sorted(
        facets.values(),
        key=lambda item: (
            priority.get(item["dimension"], len(priority)),
            item["dimension"],
            item["name"].casefold(),
        ),
    )


def has_library_data() -> bool:
    return has_library_catalog_data()


def fs_build_artists_list() -> list[dict]:
    lib = library_path()
    exts = extensions()
    excluded = exclude_dirs()
    artists = []

    for artist_dir in sorted(lib.iterdir()):
        if (
            not artist_dir.is_dir()
            or artist_dir.name.startswith(".")
            or artist_dir.name.startswith("_")
            or artist_dir.name in excluded
        ):
            continue
        album_count = 0
        track_count = 0
        total_size = 0
        fmt_counts: dict[str, int] = {}
        for album_dir in artist_dir.iterdir():
            if not album_dir.is_dir() or album_dir.name.startswith("."):
                continue
            album_count += 1
            for file_path in album_dir.iterdir():
                if file_path.is_file() and file_path.suffix.lower() in exts:
                    track_count += 1
                    ext = file_path.suffix.lower()
                    fmt_counts[ext] = fmt_counts.get(ext, 0) + 1
                    total_size += file_path.stat().st_size
        primary_format = (
            max(fmt_counts, key=lambda key: fmt_counts[key]) if fmt_counts else None
        )
        has_photo = any(
            (artist_dir / photo_name).exists() for photo_name in ARTIST_PHOTO_NAMES
        )
        artists.append(
            {
                "name": artist_dir.name,
                "albums": album_count,
                "tracks": track_count,
                "total_size_mb": round(total_size / (1024**2)),
                "formats": list(fmt_counts.keys()),
                "primary_format": primary_format,
                "has_photo": has_photo,
            }
        )
    return artists


def fs_artist_detail(name: str) -> dict | None:
    lib = library_path()
    artist_dir = safe_path(lib, name)
    if not artist_dir or not artist_dir.is_dir():
        return None

    exts = extensions()
    albums = []
    total_tracks = 0
    total_size = 0
    all_fmt_counts: dict[str, int] = {}
    genre_counts: dict[str, int] = {}

    for album_dir in sorted(artist_dir.iterdir()):
        if not album_dir.is_dir() or album_dir.name.startswith("."):
            continue
        tracks = get_audio_files(album_dir, exts)
        formats = list({track.suffix.lower() for track in tracks})
        album_size = sum(track.stat().st_size for track in tracks)
        has_cover = any((album_dir / cover_name).exists() for cover_name in COVER_NAMES)
        total_tracks += len(tracks)
        total_size += album_size
        for track in tracks:
            ext = track.suffix.lower()
            all_fmt_counts[ext] = all_fmt_counts.get(ext, 0) + 1
        year = ""
        if tracks:
            tags = read_tags(tracks[0])
            year = tags.get("date", "")[:4]
            genre = tags.get("genre", "")
            if genre:
                genre_counts[genre] = genre_counts.get(genre, 0) + 1
        albums.append(
            {
                "name": album_dir.name,
                "tracks": len(tracks),
                "formats": formats,
                "size_mb": round(album_size / (1024**2)),
                "year": year,
                "has_cover": has_cover,
            }
        )

    primary_format = (
        max(all_fmt_counts, key=lambda key: all_fmt_counts[key])
        if all_fmt_counts
        else None
    )
    top_genres = [
        genre
        for genre, _count in sorted(
            genre_counts.items(), key=lambda item: item[1], reverse=True
        )[:5]
    ]
    genre_profile = build_genre_profile(top_genres, limit=5)

    return {
        "name": name,
        "albums": albums,
        "total_tracks": total_tracks,
        "total_size_mb": round(total_size / (1024**2)),
        "primary_format": primary_format,
        "genres": top_genres,
        "genre_profile": genre_profile,
    }


def fs_album_detail(artist: str, album: str) -> dict | None:
    lib = library_path()
    album_dir = find_album_dir(lib, artist, album)
    if not album_dir:
        return None

    exts = extensions()
    tracks = get_audio_files(album_dir, exts)
    has_cover = any((album_dir / cover_name).exists() for cover_name in COVER_NAMES)
    cover_file = None
    for cover_name in COVER_NAMES:
        if (album_dir / cover_name).exists():
            cover_file = cover_name
            break

    track_list = []
    album_tags = {}
    for track in tracks:
        tags = read_tags(track)
        info = getattr(mutagen, "File")(track)
        audio_info = getattr(info, "info", None)
        bitrate = getattr(audio_info, "bitrate", 0)
        length = getattr(audio_info, "length", 0)
        track_list.append(
            {
                "filename": track.name,
                "format": track.suffix.lower(),
                "size_mb": round(track.stat().st_size / (1024**2), 1),
                "bitrate": bitrate // 1000 if bitrate else None,
                "length_sec": round(length) if length else 0,
                "tags": tags,
                "path": str(track.relative_to(lib)),
            }
        )
        if not album_tags and tags.get("album"):
            album_tags = {
                "artist": tags.get("albumartist") or tags.get("artist", ""),
                "album": tags.get("album", ""),
                "year": tags.get("date", "")[:4],
                "genre": tags.get("genre", "") if "genre" in tags else "",
                "musicbrainz_albumid": tags.get("musicbrainz_albumid"),
            }

    total_size = sum(track.stat().st_size for track in tracks)
    total_length = sum(track["length_sec"] for track in track_list)

    album_genres = []
    if album_tags.get("genre"):
        album_genres = [
            genre.strip() for genre in album_tags["genre"].split(",") if genre.strip()
        ]

    return {
        "artist": artist,
        "name": album,
        "path": str(album_dir),
        "track_count": len(tracks),
        "total_size_mb": round(total_size / (1024**2)),
        "total_length_sec": total_length,
        "has_cover": has_cover,
        "cover_file": cover_file,
        "tracks": track_list,
        "album_tags": album_tags,
        "genres": album_genres,
        "genre_profile": build_genre_profile(album_genres, limit=6),
    }


def fs_search(q: str) -> dict:
    lib = library_path()
    excluded = exclude_dirs()
    artists = []
    albums = []
    q_lower = q.lower().strip()

    for artist_dir in sorted(lib.iterdir()):
        if (
            not artist_dir.is_dir()
            or artist_dir.name.startswith(".")
            or artist_dir.name.startswith("_")
            or artist_dir.name in excluded
        ):
            continue
        if q_lower in artist_dir.name.lower():
            artists.append({"name": artist_dir.name})
        for album_dir in artist_dir.iterdir():
            if not album_dir.is_dir() or album_dir.name.startswith("."):
                continue
            if q_lower in album_dir.name.lower() or q_lower in artist_dir.name.lower():
                albums.append({"artist": artist_dir.name, "name": album_dir.name})
        if len(artists) > 20 and len(albums) > 50:
            break

    return {"artists": artists[:20], "albums": albums[:50]}


# find_album_row is imported from crate.db.queries.browse and re-exported
# for backward compatibility with other modules that import from browse_shared.


def find_album_dir(lib: Path, artist: str, album: str) -> Path | None:
    """Find album directory, supporting both 2-level and 3-level structures.
    Tries multiple album name variants (e.g. '...' → '.') for resilient matching.

    Prefers the canonical path stored in library_albums when available; this
    avoids picking a stale loose folder at /Artist/Album when the DB already
    tracks /Artist/YYYY/Album.
    """
    import re

    album_variants = [album]
    normalized = re.sub(r"\.{2,}", ".", album)
    if normalized != album:
        album_variants.append(normalized)

    # 1) Trust the DB first: if the album is indexed, its stored path is the
    # canonical location and takes precedence over anything on disk.
    for name in album_variants:
        album_data = get_library_album(artist, name)
        if album_data and album_data.get("path"):
            path = Path(album_data["path"])
            if path.is_dir():
                return path

    # 2) Year-subdir layout /Artist/YYYY/Album — the standard organized shape.
    artist_dir = safe_path(lib, artist)
    if artist_dir and artist_dir.is_dir():
        for subdir in artist_dir.iterdir():
            if subdir.is_dir() and subdir.name.isdigit() and len(subdir.name) == 4:
                for name in album_variants:
                    candidate = subdir / name
                    if candidate.is_dir():
                        return candidate

    # 3) Flat layout /Artist/Album — legacy / loose fallback.
    for name in album_variants:
        direct = safe_path(lib, f"{artist}/{name}")
        if direct and direct.is_dir():
            return direct

    return None
