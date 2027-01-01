"""MusicBrainz discography of an artist crossed with the local library."""

from __future__ import annotations

import musicbrainzngs

from crate.db.queries.missing_albums import (
    find_local_artist_name_by_mbid,
    get_artist_album_inventory,
)
from crate.db.repositories.library import get_album_quality_map
from crate.missing import match_release_groups_to_local
from crate.musicbrainz_client import MusicBrainzUnavailable, is_musicbrainz_unavailable
from crate.musicbrainz_ext import get_artist_releases

DEFAULT_SELECTED_TYPES = ("Album", "EP")


def build_discography_view(mbid: str, *, artist_name: str) -> dict:
    """Return the release groups of a MusicBrainz artist with library status.

    Raises ``MusicBrainzUnavailable`` when MusicBrainz could not be reached or
    returned nothing because it is in cooldown, so callers never cache or act on
    a false empty discography.
    """
    try:
        releases = get_artist_releases(mbid, raise_on_error=True)
    except musicbrainzngs.NetworkError as exc:
        raise MusicBrainzUnavailable("MusicBrainz is unavailable") from exc
    if not releases and is_musicbrainz_unavailable():
        raise MusicBrainzUnavailable("MusicBrainz is unavailable")

    local_artist_name = find_local_artist_name_by_mbid(mbid)
    inventory = get_artist_album_inventory(local_artist_name or artist_name)
    if inventory is None:
        local_artist_name = None
        local_albums: list[dict] = []
    else:
        local_artist_name = inventory["artist"]
        local_albums = inventory["local"]

    release_groups = [
        {
            "release_group_mbid": release.get("mbid", ""),
            "title": release.get("title", ""),
            "primary_type": release.get("type") or "",
            "secondary_types": list(release.get("secondary_types") or []),
            "first_release_date": release.get("first_release_date", ""),
            "year": release.get("year", ""),
        }
        for release in releases
    ]
    matches = match_release_groups_to_local(release_groups, local_albums)
    quality_map = (
        get_album_quality_map(list(set(matches.values())), include_format=True)
        if matches
        else {}
    )

    for group in release_groups:
        album_id = matches.get(group["release_group_mbid"])
        quality = quality_map.get(album_id) if album_id is not None else None
        in_library = album_id is not None
        group["in_library"] = in_library
        group["local_album_id"] = album_id
        group["local_quality"] = (
            {"format": quality.get("format"), "bit_depth": quality.get("bit_depth")}
            if quality
            else None
        )
        group["default_selected"] = (
            group["primary_type"] in DEFAULT_SELECTED_TYPES
            and not group["secondary_types"]
            and not in_library
        )

    return {
        "artist_mbid": mbid,
        "artist_name": artist_name,
        "local_artist_name": local_artist_name,
        "release_groups": release_groups,
    }


__all__ = ["build_discography_view"]
