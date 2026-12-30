"""Discography view: MusicBrainz release groups crossed with the local library."""

from __future__ import annotations

import pytest

import musicbrainzngs

from crate import soulseek_discography_view as view
from crate.musicbrainz_client import MusicBrainzUnavailable


def _rg(
    mbid: str, title: str, rg_type: str = "Album", secondary=None, date="2001-05-01"
):
    return {
        "mbid": mbid,
        "title": title,
        "type": rg_type,
        "secondary_types": secondary or [],
        "first_release_date": date,
        "year": date[:4],
    }


def _patch(monkeypatch, *, releases, by_mbid=None, inventory=None, quality=None):
    monkeypatch.setattr(view, "get_artist_releases", lambda mbid, **kw: releases)
    monkeypatch.setattr(view, "find_local_artist_name_by_mbid", lambda mbid: by_mbid)
    seen: list[str] = []

    def fake_inventory(name):
        seen.append(name)
        return inventory

    monkeypatch.setattr(view, "get_artist_album_inventory", fake_inventory)
    monkeypatch.setattr(
        view,
        "get_album_quality_map",
        lambda ids, include_format=False: quality or {},
    )
    return seen


def test_view_marks_owned_albums_and_default_selection(monkeypatch):
    releases = [
        _rg("a", "Studio Album"),
        _rg("b", "Short EP", "EP"),
        _rg("c", "Greatest Hits", "Album", ["Compilation"]),
        _rg("d", "A Single", "Single"),
        _rg("e", "Live Somewhere", "Album", ["Live"]),
        _rg("f", "Owned Record"),
    ]
    inventory = {
        "artist": "Example Band",
        "local": [
            {"album_id": 42, "name": "Owned Record", "album_tag": "", "mbid": "f"}
        ],
    }
    _patch(
        monkeypatch,
        releases=releases,
        inventory=inventory,
        quality={42: {"format": "mp3", "bit_depth": None, "sample_rate": 44100}},
    )

    result = view.build_discography_view("artist-mbid", artist_name="Example Band")

    assert result["artist_mbid"] == "artist-mbid"
    assert result["artist_name"] == "Example Band"
    assert result["local_artist_name"] == "Example Band"
    by_mbid = {rg["release_group_mbid"]: rg for rg in result["release_groups"]}
    assert [rg["release_group_mbid"] for rg in result["release_groups"]] == list(
        "abcdef"
    )
    assert by_mbid["a"]["default_selected"] is True
    assert by_mbid["b"]["default_selected"] is True
    assert by_mbid["c"]["default_selected"] is False
    assert by_mbid["d"]["default_selected"] is False
    assert by_mbid["e"]["default_selected"] is False
    owned = by_mbid["f"]
    assert owned["in_library"] is True
    assert owned["local_album_id"] == 42
    assert owned["local_quality"] == {"format": "mp3", "bit_depth": None}
    assert owned["default_selected"] is False
    assert by_mbid["a"]["in_library"] is False
    assert by_mbid["a"]["local_album_id"] is None
    assert by_mbid["a"]["local_quality"] is None
    assert by_mbid["a"]["primary_type"] == "Album"
    assert by_mbid["c"]["secondary_types"] == ["Compilation"]
    assert by_mbid["a"]["year"] == "2001"
    assert by_mbid["a"]["first_release_date"] == "2001-05-01"
    assert by_mbid["a"]["title"] == "Studio Album"


def test_view_prefers_local_artist_by_mbid(monkeypatch):
    seen = _patch(
        monkeypatch,
        releases=[_rg("a", "Studio Album")],
        by_mbid="Canonical Name",
        inventory={"artist": "Canonical Name", "local": []},
    )

    result = view.build_discography_view("artist-mbid", artist_name="Typed Name")

    assert seen == ["Canonical Name"]
    assert result["local_artist_name"] == "Canonical Name"
    assert result["artist_name"] == "Typed Name"


def test_view_without_local_artist_has_no_library_matches(monkeypatch):
    seen = _patch(monkeypatch, releases=[_rg("a", "Studio Album")], inventory=None)

    result = view.build_discography_view("artist-mbid", artist_name="Typed Name")

    assert seen == ["Typed Name"]
    assert result["local_artist_name"] is None
    assert result["release_groups"][0]["in_library"] is False


def test_view_raises_when_musicbrainz_unavailable_and_empty(monkeypatch):
    _patch(monkeypatch, releases=[])
    monkeypatch.setattr(view, "is_musicbrainz_unavailable", lambda: True)

    with pytest.raises(MusicBrainzUnavailable):
        view.build_discography_view("artist-mbid", artist_name="Example Band")


def test_view_returns_empty_list_when_musicbrainz_is_up(monkeypatch):
    _patch(monkeypatch, releases=[])
    monkeypatch.setattr(view, "is_musicbrainz_unavailable", lambda: False)

    result = view.build_discography_view("artist-mbid", artist_name="Example Band")

    assert result["release_groups"] == []


def test_view_asks_musicbrainz_to_raise_network_errors(monkeypatch):
    _patch(monkeypatch, releases=[])
    seen: list[dict] = []

    def fake_releases(mbid, **kwargs):
        seen.append(kwargs)
        return []

    monkeypatch.setattr(view, "get_artist_releases", fake_releases)
    monkeypatch.setattr(view, "is_musicbrainz_unavailable", lambda: False)

    view.build_discography_view("artist-mbid", artist_name="Example Band")

    assert seen == [{"raise_on_error": True}]


def test_view_raises_unavailable_on_musicbrainz_network_error(monkeypatch):
    _patch(monkeypatch, releases=[])

    def fake_releases(mbid, **kwargs):
        raise musicbrainzngs.NetworkError("connection reset")

    monkeypatch.setattr(view, "get_artist_releases", fake_releases)
    monkeypatch.setattr(view, "is_musicbrainz_unavailable", lambda: False)

    with pytest.raises(MusicBrainzUnavailable):
        view.build_discography_view("artist-mbid", artist_name="Example Band")


def test_match_release_groups_to_local_uses_each_album_once():
    from crate.missing import match_release_groups_to_local

    release_groups = [
        {"release_group_mbid": "rg-mbid", "title": "Renamed Record"},
        {"release_group_mbid": "rg-1", "title": "Twin Album"},
        {"release_group_mbid": "rg-2", "title": "Twin Album"},
        {"release_group_mbid": "rg-3", "title": "Unrelated"},
    ]
    local_albums = [
        {"album_id": 1, "name": "Folder", "album_tag": "Old Title", "mbid": "rg-mbid"},
        {"album_id": 2, "name": "Twin Album (Deluxe)", "album_tag": "", "mbid": None},
    ]

    assert match_release_groups_to_local(release_groups, local_albums) == {
        "rg-mbid": 1,
        "rg-1": 2,
    }


def test_match_release_groups_to_local_returns_empty_when_nothing_matches():
    from crate.missing import match_release_groups_to_local

    assert (
        match_release_groups_to_local(
            [{"release_group_mbid": "x", "title": "Zed"}],
            [{"album_id": 1, "name": "Other", "album_tag": "", "mbid": None}],
        )
        == {}
    )


def test_match_release_groups_to_local_matches_fuzzy_titles_only():
    from crate.missing import match_release_groups_to_local

    assert match_release_groups_to_local(
        [{"release_group_mbid": "x", "title": "Second Record"}],
        [
            {
                "album_id": 7,
                "name": "Second Record Deluxe Remaster",
                "album_tag": "",
                "mbid": None,
            }
        ],
    ) == {"x": 7}
