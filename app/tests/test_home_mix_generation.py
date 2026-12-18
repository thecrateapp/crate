from __future__ import annotations

from datetime import datetime, timezone

import crate.db.home_builder_mix_generation as mix_generation
from crate.db.home_debug import collect_home_debug


class _FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 6, 10, 12, 0, tzinfo=tz or timezone.utc)


def _row(
    track_id: int,
    *,
    artist: str,
    album_id: int | None = None,
    user_play_count: int = 0,
) -> dict:
    return {
        "track_id": track_id,
        "track_path": f"/music/{artist}/{track_id}.flac",
        "title": f"Track {track_id}",
        "artist": artist,
        "album": f"{artist} Album",
        "album_id": album_id or track_id,
        "user_play_count": user_play_count,
        "is_liked": False,
    }


def test_daily_discovery_uses_discovery_underplayed_then_comfort(monkeypatch):
    def fake_query_discovery_tracks(
        user_id: int,
        *,
        genres: list[str],
        excluded_artist_names: list[str],
        limit: int,
    ) -> list[dict]:
        if excluded_artist_names:
            return [_row(1, artist="Adjacent Artist")]
        return [_row(4, artist="Broad Adjacent")]

    def fake_fallback_recent_interest_tracks(
        user_id: int, interest_artists_lower: list[str], limit: int
    ) -> list[dict]:
        return [
            _row(2, artist="Underplayed Artist", user_play_count=1),
            _row(3, artist="Comfort Artist", user_play_count=3),
        ]

    monkeypatch.setattr(
        mix_generation, "_query_discovery_tracks", fake_query_discovery_tracks
    )
    monkeypatch.setattr(
        mix_generation,
        "_fallback_recent_interest_tracks",
        fake_fallback_recent_interest_tracks,
    )

    name, _description, tracks = mix_generation._build_mix_rows(
        7,
        interest_artists_lower=["known artist"],
        top_genres_lower=["post-hardcore"],
        mix_id="daily-discovery",
        limit=3,
    )

    assert name == "Daily Discovery"
    assert [row["recommendation_source"] for row in tracks] == [
        "discovery",
        "underplayed",
        "comfort",
    ]


def test_my_new_arrivals_uses_release_weeks_and_no_interest_fallback(monkeypatch):
    captured_album_ids: list[int] = []

    def fail_fallback(*_args, **_kwargs):
        raise AssertionError("New Arrivals must not use recent-interest fallback")

    def fake_track_candidates_for_album_ids(
        user_id: int, album_ids: list[int], limit: int
    ) -> list[dict]:
        captured_album_ids.extend(album_ids)
        return [
            _row(2, artist="Last Week Artist", album_id=20),
            _row(1, artist="Current Week Artist", album_id=10),
        ]

    monkeypatch.setattr(mix_generation, "datetime", _FixedDateTime)
    monkeypatch.setattr(
        mix_generation, "_fallback_recent_interest_tracks", fail_fallback
    )
    monkeypatch.setattr(
        mix_generation,
        "_track_candidates_for_album_ids",
        fake_track_candidates_for_album_ids,
    )

    with collect_home_debug() as debug:
        name, _description, tracks = mix_generation._build_mix_rows(
            7,
            interest_artists_lower=["current week artist", "last week artist"],
            top_genres_lower=[],
            mix_id="my-new-arrivals",
            limit=2,
            recent_releases=[
                {
                    "album_id": 20,
                    "album_title": "Last Week",
                    "release_date": "2026-06-04",
                },
                {
                    "album_id": 10,
                    "album_title": "Current Week",
                    "release_date": "2026-06-06",
                },
                {
                    "album_id": 30,
                    "album_title": "Future",
                    "release_date": "2026-06-12",
                },
            ],
        )

    assert name == "My New Arrivals"
    assert captured_album_ids == [10, 20]
    assert [row["album_id"] for row in tracks] == [10, 20]
    assert [row["release_week_label"] for row in tracks] == ["This week", "Last week"]
    assert debug["mixes"]["my-new-arrivals"]["release_week_buckets_used"] == [
        {
            "index": 0,
            "label": "This week",
            "release_week": "2026-06-05",
            "track_count": 1,
        },
        {
            "index": 1,
            "label": "Last week",
            "release_week": "2026-05-29",
            "track_count": 1,
        },
    ]


def test_my_new_arrivals_is_omitted_when_no_release_material(monkeypatch):
    def fail_fallback(*_args, **_kwargs):
        raise AssertionError("New Arrivals must not use recent-interest fallback")

    def fail_track_candidates(*_args, **_kwargs):
        raise AssertionError("No album ids should mean no track query")

    monkeypatch.setattr(mix_generation, "datetime", _FixedDateTime)
    monkeypatch.setattr(
        mix_generation, "_fallback_recent_interest_tracks", fail_fallback
    )
    monkeypatch.setattr(
        mix_generation,
        "_track_candidates_for_album_ids",
        fail_track_candidates,
    )

    assert mix_generation._build_mix_rows(
        7,
        interest_artists_lower=["known artist"],
        top_genres_lower=[],
        mix_id="my-new-arrivals",
        limit=8,
        recent_releases=[],
    ) == ("", "", [])


def test_genre_mix_ranks_direct_matches_before_related_backfill(monkeypatch):
    calls: list[list[str]] = []

    def fake_related_genre_terms(
        value: str, *, limit: int, max_depth: int
    ) -> list[str]:
        return ["screamo", "post-hardcore"]

    def fake_query_discovery_tracks(
        user_id: int,
        *,
        genres: list[str],
        excluded_artist_names: list[str],
        limit: int,
    ) -> list[dict]:
        calls.append(genres)
        if "post-hardcore" in genres:
            return [_row(3, artist="Related Artist", album_id=30)]
        return [
            _row(1, artist="Direct Artist A", album_id=10),
            _row(2, artist="Direct Artist B", album_id=20),
        ]

    monkeypatch.setattr(
        mix_generation, "get_genre_display_name", lambda _slug: "Screamo"
    )
    monkeypatch.setattr(
        mix_generation, "get_related_genre_terms", fake_related_genre_terms
    )
    monkeypatch.setattr(
        mix_generation, "_query_discovery_tracks", fake_query_discovery_tracks
    )

    name, _description, tracks = mix_generation._build_mix_rows(
        7,
        interest_artists_lower=[],
        top_genres_lower=[],
        mix_id="genre-screamo",
        limit=3,
    )

    assert name == "Screamo mix"
    assert calls == [["screamo", "Screamo"], ["post-hardcore"]]
    assert [row["recommendation_source"] for row in tracks] == [
        "direct_genre",
        "direct_genre",
        "related_genre",
    ]


def test_genre_mix_summary_respects_one_track_per_artist(monkeypatch):
    def fake_related_genre_terms(
        value: str, *, limit: int, max_depth: int
    ) -> list[str]:
        return ["screamo"]

    def fake_query_discovery_tracks(
        user_id: int,
        *,
        genres: list[str],
        excluded_artist_names: list[str],
        limit: int,
    ) -> list[dict]:
        if "Screamo" not in genres:
            return []
        return [
            _row(1, artist="Direct Artist A", album_id=10),
            _row(2, artist="Direct Artist A", album_id=20),
            _row(3, artist="Direct Artist B", album_id=30),
        ]

    monkeypatch.setattr(
        mix_generation, "get_genre_display_name", lambda _slug: "Screamo"
    )
    monkeypatch.setattr(
        mix_generation, "get_related_genre_terms", fake_related_genre_terms
    )
    monkeypatch.setattr(
        mix_generation, "_query_discovery_tracks", fake_query_discovery_tracks
    )

    _name, _description, tracks = mix_generation._build_mix_rows(
        7,
        interest_artists_lower=[],
        top_genres_lower=[],
        mix_id="genre-screamo",
        limit=2,
    )

    assert sorted(row["artist"] for row in tracks) == [
        "Direct Artist A",
        "Direct Artist B",
    ]


def test_facet_mix_uses_a_registered_tracklist_profile(monkeypatch):
    monkeypatch.setattr(
        mix_generation,
        "_query_facet_mix_tracks",
        lambda _user_id, _dimension, _slug, _limit: [
            _row(1, artist="French Artist A", album_id=10),
            _row(2, artist="French Artist B", album_id=20),
        ],
    )

    name, description, tracks = mix_generation._build_mix_rows(
        7,
        interest_artists_lower=[],
        top_genres_lower=[],
        mix_id="facet-origin-france",
        limit=2,
        facet_seeds=[{"dimension": "origin", "slug": "france", "name": "France"}],
    )

    assert name == "France mix"
    assert description == "Artists connected by the origin facet France."
    # The Home mix rotates its rows by day, so the order is not part of the contract.
    assert sorted(row["track_id"] for row in tracks) == [1, 2]


def _stub_summary_reads(monkeypatch, *, seeds=lambda _names, **_kwargs: []):
    monkeypatch.setattr(mix_generation, "_facet_mix_seeds", seeds)
    monkeypatch.setattr(mix_generation, "_global_rows_for_mix", lambda _id, _rows: [])


def _summaries():
    return mix_generation._build_custom_mix_summaries(
        7,
        mix_seed_genres=[{"slug": "punk"}],
        interest_artists_lower=[],
        top_genres_lower=[],
        mix_count=8,
    )


def test_a_failing_mix_is_skipped_and_logged(monkeypatch, caplog):
    _stub_summary_reads(monkeypatch)

    def build(_user_id, *, mix_id, **_kwargs):
        if mix_id == "daily-discovery":
            raise KeyError("missing_profile")
        return (mix_id, "description", [_row(1, artist="Artist", album_id=10)])

    monkeypatch.setattr(mix_generation, "_build_mix_rows", build)

    assert [mix["id"] for mix in _summaries()] == ["my-new-arrivals", "genre-punk"]
    assert "Home mix daily-discovery failed for user 7" in caplog.text


def test_home_mixes_survive_a_failing_facet_seed_read(monkeypatch, caplog):
    def seeds(_names, **_kwargs):
        raise RuntimeError("view unavailable")

    _stub_summary_reads(monkeypatch, seeds=seeds)
    monkeypatch.setattr(
        mix_generation,
        "_build_mix_rows",
        lambda _user_id, *, mix_id, **_kwargs: (
            mix_id,
            "description",
            [_row(1, artist="Artist", album_id=10)],
        ),
    )

    assert [mix["id"] for mix in _summaries()] == [
        "daily-discovery",
        "my-new-arrivals",
        "genre-punk",
    ]
    assert "building without facet mixes" in caplog.text


def test_a_failing_new_arrivals_mix_is_left_out(monkeypatch, caplog):
    from crate.db import home_personalized_discovery as discovery

    def build(*_args, **_kwargs):
        raise RuntimeError("releases unavailable")

    monkeypatch.setattr(discovery, "_build_mix_rows", build)

    assert (
        discovery._precomputed_new_arrivals_mix(
            7, interest_artists_lower=[], top_genres_lower=[], recent_releases=[]
        )
        == {}
    )
    assert "Home new arrivals mix failed for user 7" in caplog.text


def _facet(dimension: str, slug: str, name: str | None = None) -> dict:
    return {"dimension": dimension, "slug": slug, "name": name or slug}


def _stub_profiles(monkeypatch, profiles: dict[str, list[dict]]):
    monkeypatch.setattr(
        mix_generation, "get_artist_facets_by_names", lambda _names: profiles
    )


_SCENE_PROFILES = {
    "a1": [_facet("scene", "scene-a")],
    "a2": [_facet("scene", "scene-a")],
    "a3": [_facet("scene", "scene-a")],
    "b1": [_facet("scene", "scene-b")],
}


def test_facet_seed_prefers_the_scene_carrying_more_plays(monkeypatch):
    _stub_profiles(monkeypatch, _SCENE_PROFILES)
    plays = {"a1": 1, "a2": 1, "a3": 1, "b1": 500}

    seeds = mix_generation._facet_mix_seeds(
        ["a1", "a2", "a3", "b1"], plays_by_artist=plays
    )

    assert [seed["slug"] for seed in seeds] == ["scene-b", "scene-a"]
    assert seeds[0]["artist_count"] == 1
    assert seeds[1]["artist_count"] == 3
    assert all("weight" not in seed for seed in seeds)


def test_facet_seed_without_plays_matches_the_old_ordering(monkeypatch):
    _stub_profiles(monkeypatch, _SCENE_PROFILES)

    seeds = mix_generation._facet_mix_seeds(["a1", "a2", "a3", "b1"])

    assert [seed["slug"] for seed in seeds] == ["scene-a", "scene-b"]
    assert [seed["artist_count"] for seed in seeds] == [3, 1]


def test_facet_seed_counts_an_unplayed_artist_as_one_play(monkeypatch):
    _stub_profiles(monkeypatch, _SCENE_PROFILES)

    seeds = mix_generation._facet_mix_seeds(
        ["a1", "a2", "a3", "b1"], plays_by_artist={"b1": 2}
    )

    # a: three artists at the floor of 1 play each = 3; b: 2 plays.
    assert [seed["slug"] for seed in seeds] == ["scene-a", "scene-b"]


def test_facet_seed_keeps_limit_three(monkeypatch):
    _stub_profiles(
        monkeypatch,
        {f"artist-{index}": [_facet("scene", f"scene-{index}")] for index in range(6)},
    )
    plays = {f"artist-{index}": index * 10 for index in range(6)}

    seeds = mix_generation._facet_mix_seeds(list(plays), plays_by_artist=plays)

    assert [seed["slug"] for seed in seeds] == ["scene-5", "scene-4", "scene-3"]


def test_custom_mix_summaries_pass_the_plays_to_the_facet_seeds(monkeypatch):
    received: list[object] = []

    def seeds(_names, *, plays_by_artist=None):
        received.append(plays_by_artist)
        return []

    _stub_summary_reads(monkeypatch, seeds=seeds)
    monkeypatch.setattr(
        mix_generation,
        "_build_mix_rows",
        lambda _user_id, *, mix_id, **_kwargs: (mix_id, "d", []),
    )

    mix_generation._build_custom_mix_summaries(
        7,
        mix_seed_genres=[],
        interest_artists_lower=[],
        top_genres_lower=[],
        mix_count=8,
        plays_by_artist={"stereolab": 9},
    )

    assert received == [{"stereolab": 9}]


def test_facet_mix_detail_resolves_a_seed_chosen_by_play_weight(monkeypatch):
    from crate.db import home_personalized_collections as collections

    _stub_profiles(monkeypatch, _SCENE_PROFILES)
    context = {
        "interest_artists_lower": ["a1", "a2", "a3", "b1"],
        "top_genres_lower": [],
        "top_artists": [
            {"artist_name": "A1", "play_count": 1},
            {"artist_name": "A2", "play_count": 1},
            {"artist_name": "A3", "play_count": 1},
            {"artist_name": "B1", "play_count": 500},
        ],
        "followed": [],
    }
    monkeypatch.setattr(
        collections, "get_cached_home_context", lambda *_a, **_k: context
    )
    monkeypatch.setattr(collections, "recent_releases_from_context", lambda _c: [])
    monkeypatch.setattr(collections, "_global_home_track_rows", lambda *_a, **_k: [])
    resolved: list[object] = []

    def build(_user_id, *, mix_id, facet_seeds=None, **_kwargs):
        resolved.append(facet_seeds)
        return ("", "", [])

    monkeypatch.setattr(collections, "_build_mix_rows", build)

    collections.get_home_mix(7, "facet-scene-scene-b")

    assert [seed["slug"] for seed in resolved[-1]] == ["scene-b", "scene-a"]
