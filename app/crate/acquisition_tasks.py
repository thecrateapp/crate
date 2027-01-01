"""Helpers for acquisition-task identity and idempotent queueing."""

from __future__ import annotations

from urllib.parse import urlparse


def infer_tidal_entity_type(url: str, content_type: str | None = None) -> str:
    explicit = (content_type or "").strip().lower()
    if explicit in {"track", "album", "artist", "playlist"}:
        return explicit

    path = urlparse((url or "").strip()).path.lower()
    if "/artist/" in path:
        return "artist"
    if "/track/" in path:
        return "track"
    if "/playlist/" in path:
        return "playlist"
    return "album"


def build_tidal_download_params(
    *,
    url: str,
    quality: str,
    download_id: int | None = None,
    content_type: str | None = None,
    artist: str = "",
    album: str = "",
    cover_url: str = "",
    upgrade_album_id: int | None = None,
    new_release_id: int | None = None,
) -> dict:
    params: dict[str, object] = {
        "url": url.strip(),
        "quality": quality,
        "entity_type": infer_tidal_entity_type(url, content_type),
        "artist": artist.strip(),
        "album": album.strip(),
    }
    if download_id:
        params["download_id"] = download_id
    if cover_url:
        params["cover_url"] = cover_url
    if upgrade_album_id:
        params["upgrade_album_id"] = upgrade_album_id
    if new_release_id:
        params["new_release_id"] = new_release_id
    return params


def tidal_download_dedup_key(params: dict) -> str:
    entity_type = str(
        params.get("entity_type")
        or infer_tidal_entity_type(str(params.get("url") or ""))
    ).lower()
    url = str(params.get("url") or "").strip().lower()
    quality = str(params.get("quality") or "max").strip().lower()
    artist = str(params.get("artist") or "").strip().lower()
    album = str(params.get("album") or "").strip().lower()
    return f"tidal:{entity_type}:{url}:{quality}:{artist}:{album}"


def build_soulseek_download_params(
    *,
    username: str,
    artist: str,
    album: str,
    files: list[str],
    file_count: int,
    find_alternate: bool = False,
    upgrade_album_id: int | None = None,
) -> dict:
    params: dict[str, object] = {
        "username": (username or "unknown").strip(),
        "artist": artist.strip(),
        "album": album.strip(),
        "entity_type": "album",
        "files": list(files),
        "file_count": int(file_count),
        "find_alternate": bool(find_alternate),
    }
    if upgrade_album_id:
        params["upgrade_album_id"] = upgrade_album_id
    return params


def soulseek_download_dedup_key(params: dict) -> str:
    username = str(params.get("username") or "unknown").strip().lower()
    artist = str(params.get("artist") or "").strip().lower()
    album = str(params.get("album") or "").strip().lower()
    files = sorted(str(item).strip().lower() for item in (params.get("files") or []))
    return f"soulseek:album:{username}:{artist}:{album}:{'|'.join(files)}"


def discography_batch_dedup_key(batch_id: str) -> str:
    return f"soulseek_discography:{batch_id}"


def soulseek_discography_item_dedup_key(item_id: int) -> str:
    return f"soulseek:discography:{item_id}"


def build_soulseek_discography_download_params(
    batch: dict, item: dict
) -> tuple[dict, str]:
    """Build the ``soulseek_download`` params that start one discography item.

    ``candidates`` starts at the selected candidate and continues with the
    remaining ones in their saved order, so the download tries them in turn.
    """
    stored = list(item.get("candidates") or [])
    selected = item.get("selected_candidate")
    index = (
        int(selected)
        if isinstance(selected, int) and not isinstance(selected, bool)
        else 0
    )
    if not 0 <= index < len(stored):
        index = 0
    ordered = ([stored[index]] if stored else []) + [
        candidate for i, candidate in enumerate(stored) if i != index
    ]
    candidates = [
        {
            "username": candidate.get("username", ""),
            "folder": candidate.get("folder", ""),
            "files": [
                {"filename": f.get("filename", ""), "size": f.get("size", 0)}
                for f in candidate.get("files") or []
            ],
            "file_count": int(
                candidate.get("file_count") or len(candidate.get("files") or [])
            ),
            "expected_track_count": int(candidate.get("expected_track_count") or 0),
            "quality": str(candidate.get("quality") or ""),
        }
        for candidate in ordered
    ]
    first = candidates[0] if candidates else {}
    params: dict[str, object] = {
        "artist": str(batch.get("artist_name") or "").strip(),
        "album": str(item.get("title") or "").strip(),
        "entity_type": "album",
        "discography_batch_id": str(item.get("batch_id") or batch.get("id") or ""),
        "discography_item_id": item["id"],
        "candidates": candidates,
        "username": first.get("username") or "unknown",
        "files": [f["filename"] for f in first.get("files", [])],
        "file_count": first.get("file_count", 0),
        # Canonical MusicBrainz identity written to the imported files' tags.
        "release_group_mbid": str(item.get("release_group_mbid") or "").strip(),
        "artist_mbid": str(batch.get("artist_mbid") or "").strip(),
        # For the download's last-resort search, matched like the batch search.
        "edition_track_counts": [
            int(n) for n in item.get("edition_track_counts") or [] if n
        ],
    }
    if item.get("upgrade") and item.get("local_album_id"):
        params["upgrade_album_id"] = item["local_album_id"]
    return params, soulseek_discography_item_dedup_key(item["id"])
