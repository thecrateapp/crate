import json
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from crate.config import load_config
from crate.db.repositories.library import (
    enrich_track_refs,
    get_library_album_by_entity_uid,
    get_library_album_by_id,
    get_library_artist_by_entity_uid,
    get_library_artist_by_id,
    get_library_artist_by_slug,
)

COVER_NAMES = [
    "cover.jpg",
    "cover.png",
    "folder.jpg",
    "folder.png",
    "front.jpg",
    "front.png",
    "album.jpg",
    "album.png",
]


class DateTimeEncoder(json.JSONEncoder):
    """JSON encoder that handles datetime/date from TIMESTAMPTZ columns."""

    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, date):
            return obj.isoformat()
        return super().default(obj)


def json_dumps(obj, **kwargs) -> str:
    """json.dumps with datetime support. Use instead of json.dumps for DB data."""
    return json.dumps(obj, cls=DateTimeEncoder, ensure_ascii=False, **kwargs)


def coerce_date(value) -> date | None:
    """Normalize a DB/date-ish value to a datetime.date, returning None on failure.

    Needed after the TIMESTAMPTZ migration: DATE columns return datetime.date
    and TIMESTAMPTZ columns return datetime.datetime from psycopg2. Legacy
    code that did str slicing or strptime on those values now crashes.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def get_config() -> dict:
    return load_config()


def library_path() -> Path:
    return Path(get_config()["library_path"])


def extensions() -> set[str]:
    return set(
        get_config().get("audio_extensions", [".flac", ".mp3", ".m4a", ".ogg", ".opus"])
    )


def exclude_dirs() -> set[str]:
    return set(get_config().get("exclude_dirs", ["music"]))


def safe_path(base: Path, user_path: str) -> Path | None:
    resolved = (base / user_path).resolve()
    # Compare path components: a string prefix check let a sibling such as
    # `<library>-private/` (or a symlink into it) pass as inside the library.
    if not resolved.is_relative_to(base.resolve()):
        return None
    return resolved


def library_relative_path(stored_path: str, base: Path) -> str:
    """Return a DB-stored library path relative to ``base``.

    Stored paths are absolute paths written by the workers. When the API runs
    with another library mount, paths under the default ``/music`` mount are
    also mapped onto ``base``. Any other value is returned unchanged so that
    ``safe_path`` can reject it.
    """
    candidate = PurePosixPath(stored_path)
    for root in (PurePosixPath(str(base)), PurePosixPath("/music")):
        if candidate.is_relative_to(root):
            return candidate.relative_to(root).as_posix()
    return stored_path


def album_library_dir(album: Mapping[str, Any] | None) -> tuple[Path, str] | None:
    """Resolve an album row to its folder inside the library.

    Uses the stored album path, so it works for the legacy ``Artist/Album``
    layout and for the managed ``<artist-uid>/<album-uid>`` layout. Returns the
    resolved folder and its path relative to the library root, or ``None`` when
    the folder is missing, is the library root or lies outside it.
    """
    if not album:
        return None
    stored_path = str(album.get("path") or "").strip()
    if not stored_path:
        return None
    base = library_path()
    relative = library_relative_path(stored_path, base)
    if relative in ("", "."):
        return None
    resolved = safe_path(base, relative)
    if resolved is None or resolved == base.resolve() or not resolved.is_dir():
        return None
    return resolved, relative


def enrich_radio_tracks(tracks: list[dict]) -> list[dict]:
    if not tracks:
        return []

    track_ids = [
        int(track_id)
        for track in tracks
        if (track_id := track.get("track_id")) is not None
    ]
    refs_by_track_id = enrich_track_refs(track_ids) if track_ids else {}

    enriched: list[dict] = []
    for track in tracks:
        current = dict(track)
        track_id = track.get("track_id")
        ref = refs_by_track_id.get(int(track_id)) if track_id is not None else None
        if ref:
            for key in (
                "track_path",
                "duration",
                "format",
                "bitrate",
                "sample_rate",
                "bit_depth",
                "bpm",
                "audio_key",
                "audio_scale",
            ):
                if current.get(key) is None:
                    current[key] = ref.get(key)
            current.setdefault("track_entity_uid", ref.get("track_entity_uid"))
            current.setdefault("track_slug", ref.get("track_slug"))
            current.setdefault("album_id", ref.get("album_id"))
            current.setdefault("album_entity_uid", ref.get("album_entity_uid"))
            current.setdefault("album_slug", ref.get("album_slug"))
            current.setdefault("artist_id", ref.get("artist_id"))
            current.setdefault("artist_entity_uid", ref.get("artist_entity_uid"))
            current.setdefault("artist_slug", ref.get("artist_slug"))
        enriched.append(current)
    return enriched


def artist_name_from_id(artist_id: int) -> str | None:
    artist = get_library_artist_by_id(artist_id)
    return artist["name"] if artist else None


def artist_name_from_entity_uid(artist_entity_uid: str) -> str | None:
    artist = get_library_artist_by_entity_uid(artist_entity_uid)
    return artist["name"] if artist else None


def artist_name_from_ref(artist_id: int, slug: str | None = None) -> str | None:
    artist = get_library_artist_by_id(artist_id)
    if artist:
        return artist["name"]
    if slug:
        artist = get_library_artist_by_slug(slug)
        if artist:
            return artist["name"]
    return None


def album_names_from_id(album_id: int) -> tuple[str, str] | None:
    album = get_library_album_by_id(album_id)
    if not album:
        return None
    return album["artist"], album["name"]


def album_names_from_entity_uid(album_entity_uid: str) -> tuple[str, str] | None:
    album = get_library_album_by_entity_uid(album_entity_uid)
    if not album:
        return None
    return album["artist"], album["name"]
