"""Missing albums: cross-reference local library with MusicBrainz discography."""

import logging
from pathlib import Path

import musicbrainzngs

from crate.audio import get_audio_files, read_tags

log = logging.getLogger(__name__)


def find_missing_albums(
    artist_dir: Path,
    extensions: set[str],
    *,
    artist_name: str | None = None,
) -> dict:
    """Compare local albums with MusicBrainz discography for an artist."""
    canonical_artist_name = artist_name or artist_dir.name
    local_albums = []
    for sub in sorted(artist_dir.iterdir()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        # Check if this is an album dir (has audio) or a year dir (has subdirs)
        tracks = get_audio_files(sub, extensions)
        if tracks:
            tags = read_tags(tracks[0])
            local_albums.append(
                {
                    "name": sub.name,
                    "album_tag": tags.get("album", ""),
                    "mbid": tags.get("musicbrainz_albumid"),
                    "track_count": len(tracks),
                }
            )
        else:
            # Year subdirectory — check album dirs inside
            for album_dir in sorted(sub.iterdir()):
                if not album_dir.is_dir() or album_dir.name.startswith("."):
                    continue
                tracks = get_audio_files(album_dir, extensions)
                if tracks:
                    tags = read_tags(tracks[0])
                    local_albums.append(
                        {
                            "name": album_dir.name,
                            "album_tag": tags.get("album", ""),
                            "mbid": tags.get("musicbrainz_albumid"),
                            "track_count": len(tracks),
                        }
                    )

    return compare_missing_albums(canonical_artist_name, local_albums)


def compare_missing_albums(artist_name: str, local_albums: list[dict]) -> dict:
    """Compare an album inventory with MusicBrainz without reading audio files."""
    if not local_albums:
        return {
            "artist": artist_name,
            "local": [],
            "missing": [],
            "error": "No local albums",
        }

    # Try to find artist on MusicBrainz
    mb_artist = _find_mb_artist(artist_name)
    if not mb_artist:
        return {
            "artist": artist_name,
            "local": local_albums,
            "missing": [],
            "error": "Artist not found on MB",
        }

    # Get discography
    mb_albums = _get_discography(mb_artist["id"])

    # Match local vs MB
    local_names = {
        normalize_album_title(a["album_tag"] or a["name"]) for a in local_albums
    }

    missing = []
    for mb_album in mb_albums:
        mb_name_norm = normalize_album_title(mb_album["title"])
        # Skip if we have it by MBID or by name
        if mb_album.get("release_group_id") and any(
            a.get("mbid") == mb_album.get("release_group_id") for a in local_albums
        ):
            continue
        if mb_name_norm in local_names:
            continue
        # Fuzzy name check
        if any(albums_similar(mb_name_norm, ln) for ln in local_names):
            continue

        missing.append(mb_album)

    return {
        "artist": artist_name,
        "mb_artist_id": mb_artist["id"],
        "mb_artist_name": mb_artist["name"],
        "local_count": len(local_albums),
        "mb_count": len(mb_albums),
        "missing_count": len(missing),
        "local": local_albums,
        "missing": missing,
    }


def match_release_groups_to_local(
    release_groups: list[dict], local_albums: list[dict]
) -> dict[str, int]:
    """Map release group MBIDs to local ``album_id`` values.

    Uses the same criteria as ``compare_missing_albums`` (MBID, normalized title,
    ``albums_similar``), applied in that order across all release groups, so a
    fuzzy match never steals an album another release group matches exactly.
    Every local album is used at most once.
    """
    candidates = [
        {
            "album_id": album["album_id"],
            "mbid": album.get("mbid"),
            "name": normalize_album_title(
                album.get("album_tag") or album.get("name") or ""
            ),
        }
        for album in local_albums
        if album.get("album_id") is not None
    ]
    groups = []
    for group in release_groups:
        mbid = group.get("release_group_mbid") or group.get("release_group_id") or ""
        if mbid:
            groups.append((mbid, normalize_album_title(group.get("title") or "")))

    matches: dict[str, int] = {}
    used: set[int] = set()

    def _assign(predicate) -> None:
        for mbid, title in groups:
            if mbid in matches:
                continue
            for candidate in candidates:
                if candidate["album_id"] in used:
                    continue
                if predicate(mbid, title, candidate):
                    matches[mbid] = candidate["album_id"]
                    used.add(candidate["album_id"])
                    break

    _assign(lambda mbid, title, c: c["mbid"] == mbid)
    _assign(lambda mbid, title, c: bool(title) and title == c["name"])
    _assign(
        lambda mbid, title, c: (
            bool(title) and any(albums_similar(title, name) for name in c["names"])
        )
    )
    return matches


def _find_mb_artist(name: str) -> dict | None:
    try:
        result = musicbrainzngs.search_artists(artist=name, limit=5)
        for a in result.get("artist-list", []):
            score = int(a.get("ext:score", 0))
            if score >= 90:
                return {"id": a["id"], "name": a["name"]}
        # Fallback: first result with score >= 70
        for a in result.get("artist-list", []):
            if int(a.get("ext:score", 0)) >= 70:
                return {"id": a["id"], "name": a["name"]}
    except Exception as e:
        log.error("MB artist search failed for %s: %s", name, e)
    return None


def _get_discography(artist_id: str) -> list[dict]:
    """Get official album release groups for an artist."""
    albums = []
    try:
        offset = 0
        while True:
            result = musicbrainzngs.browse_release_groups(
                artist=artist_id,
                release_type=["album"],
                limit=100,
                offset=offset,
            )
            groups = result.get("release-group-list", [])
            if not groups:
                break

            for rg in groups:
                # Only official albums (skip compilations, singles, etc)
                primary = rg.get("primary-type", "")
                secondary = rg.get("secondary-type-list", [])
                if primary != "Album" or secondary:
                    continue

                albums.append(
                    {
                        "release_group_id": rg["id"],
                        "title": rg["title"],
                        "type": primary,
                        "first_release_date": rg.get("first-release-date", ""),
                    }
                )

            offset += len(groups)
            if offset >= int(result.get("release-group-count", 0)):
                break
    except Exception as e:
        log.error("MB discography fetch failed for %s: %s", artist_id, e)

    return sorted(albums, key=lambda x: x.get("first_release_date", ""))


def normalize_album_title(name: str) -> str:
    import re

    name = name.lower().strip()
    name = re.sub(r"\s*\(.*?\)\s*", "", name)  # Remove parenthetical
    name = re.sub(r"\s*\[.*?\]\s*", "", name)  # Remove brackets
    name = re.sub(r"[^a-z0-9\s]", "", name)  # Remove non-alphanumeric
    name = re.sub(r"\s+", " ", name).strip()
    return name


def albums_similar(a: str, b: str) -> bool:
    """Quick similarity check without importing thefuzz for speed."""
    if a == b:
        return True
    if not a or not b:
        return False
    # Check if one contains the other
    if a in b or b in a:
        return True
    # Simple Jaccard on words
    words_a = set(a.split())
    words_b = set(b.split())
    if not words_a or not words_b:
        return False
    intersection = words_a & words_b
    union = words_a | words_b
    return len(intersection) / len(union) > 0.6
