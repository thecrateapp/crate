"""MusicBrainz artist search and per-edition track counts for discographies."""

from __future__ import annotations

import pytest

from crate import musicbrainz_ext
from crate.musicbrainz_client import MusicBrainzUnavailable


def test_search_artists_maps_candidates(monkeypatch):
    calls: list[dict] = []

    def fake_search(**kwargs):
        calls.append(kwargs)
        return {
            "artist-list": [
                {
                    "id": "artist-1",
                    "name": "Example Band",
                    "disambiguation": "UK rock band",
                    "country": "GB",
                    "life-span": {"begin": "1994", "end": "2010"},
                    "ext:score": "100",
                },
                {"id": "artist-2", "name": "Bare Minimum", "ext:score": "73"},
            ]
        }

    monkeypatch.setattr(musicbrainz_ext.musicbrainzngs, "search_artists", fake_search)

    results = musicbrainz_ext.search_artists("Example Band", limit=5)

    assert calls == [{"artist": "Example Band", "limit": 5}]
    assert results == [
        {
            "mbid": "artist-1",
            "name": "Example Band",
            "disambiguation": "UK rock band",
            "country": "GB",
            "begin": "1994",
            "end": "2010",
            "score": 100,
        },
        {
            "mbid": "artist-2",
            "name": "Bare Minimum",
            "disambiguation": "",
            "country": "",
            "begin": "",
            "end": "",
            "score": 73,
        },
    ]


def test_search_artists_propagates_unavailable(monkeypatch):
    def fake_search(**kwargs):
        raise MusicBrainzUnavailable("cooldown")

    monkeypatch.setattr(musicbrainz_ext.musicbrainzngs, "search_artists", fake_search)

    with pytest.raises(MusicBrainzUnavailable):
        musicbrainz_ext.search_artists("Example Band")


def _patch_cache(monkeypatch):
    stored: list[tuple[str, object, object]] = []
    monkeypatch.setattr(musicbrainz_ext, "get_cache", lambda key, **kw: None)
    monkeypatch.setattr(
        musicbrainz_ext,
        "set_cache",
        lambda key, value, ttl=None: stored.append((key, value, ttl)),
    )
    return stored


def test_track_counts_sum_all_media(monkeypatch):
    stored = _patch_cache(monkeypatch)
    calls: list[dict] = []

    def fake_browse(**kwargs):
        calls.append(kwargs)
        return {
            "release-list": [
                {"medium-list": [{"track-count": 10}]},
                {"medium-list": [{"track-count": 6}, {"track-count": 7}]},
                {"medium-list": [{"track-count": 10}]},
            ]
        }

    monkeypatch.setattr(musicbrainz_ext.musicbrainzngs, "browse_releases", fake_browse)

    assert musicbrainz_ext.get_release_group_track_counts("rg-1") == [10, 13]
    assert calls == [{"release_group": "rg-1", "includes": ["media"], "limit": 100}]
    assert stored == [("mb:release-group-track-counts:rg-1", [10, 13], 86400)]


def test_track_counts_do_not_cache_empty_results(monkeypatch):
    stored = _patch_cache(monkeypatch)
    monkeypatch.setattr(
        musicbrainz_ext.musicbrainzngs,
        "browse_releases",
        lambda **kwargs: {"release-list": [{"medium-list": []}]},
    )

    assert musicbrainz_ext.get_release_group_track_counts("rg-1") == []
    assert stored == []


def test_track_counts_use_cache_and_propagate_unavailable(monkeypatch):
    monkeypatch.setattr(musicbrainz_ext, "get_cache", lambda key, **kw: [9])
    assert musicbrainz_ext.get_release_group_track_counts("rg-1") == [9]

    monkeypatch.setattr(musicbrainz_ext, "get_cache", lambda key, **kw: None)

    def fake_browse(**kwargs):
        raise MusicBrainzUnavailable("cooldown")

    monkeypatch.setattr(musicbrainz_ext.musicbrainzngs, "browse_releases", fake_browse)
    with pytest.raises(MusicBrainzUnavailable):
        musicbrainz_ext.get_release_group_track_counts("rg-1")


def test_track_counts_blank_mbid_returns_empty():
    assert musicbrainz_ext.get_release_group_track_counts("  ") == []
