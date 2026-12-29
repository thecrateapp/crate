"""Coherence and repeat handling in the scene planner (`crate.db.paths_scene`)."""

from collections import Counter

import pytest

from crate.artist_coherence import CoherenceContext, PathCoherence
from crate.db.paths_scene import (
    _adjacent_route_genres,
    _recent_artist_keys,
    _select_track_for_genre,
    build_artist_scene_path_from_candidates,
    build_scene_path_from_candidates,
)


def _track(track_id, *, title, artist, genre, popularity=0.5, **extra):
    return {
        "id": track_id,
        "entity_uid": None,
        "title": title,
        "artist": artist,
        "album": f"Album {track_id}",
        "album_id": track_id + 1000,
        "album_entity_uid": None,
        "artist_entity_uid": None,
        "duration": 180,
        "year": 2000,
        "bpm": 120.0,
        "audio_key": "C",
        "audio_scale": "minor",
        "energy": 0.75,
        "danceability": 0.4,
        "valence": 0.35,
        "bliss_vector": [0.1] * 20,
        "distance": 0.1,
        "genre_slug": genre,
        "membership_score": 1.0,
        "artist_popularity_score": popularity,
        "artist_listeners": int(popularity * 100_000),
        "track_popularity_score": 0.5,
        "lastfm_playcount": 1000,
        "user_play_count": 0,
        "is_liked": False,
        "artist_relation_score": 0.0,
        "artist_country": None,
        "artist_area": None,
        "artist_formed": None,
        "artist_genre_slugs": [genre],
        **extra,
    }


def _rows(**dimensions):
    return [
        {"dimension": dimension, "slug": slug}
        for dimension, slugs in dimensions.items()
        for slug in slugs
    ]


def _context():
    genre_map = {
        "agnostic front": {"hardcore": 1.0, "nyhc": 0.8},
        "gorilla biscuits": {"hardcore": 1.0, "nyhc": 0.9},
        "mogwai": {"hardcore": 0.4, "post-rock": 1.0},
    }
    facet_rows = {
        "agnostic front": _rows(scene=["new-york-hardcore"], era=["1980s"]),
        "gorilla biscuits": _rows(scene=["new-york-hardcore"], era=["1980s"]),
        "mogwai": _rows(scene=["glasgow-post-rock"], era=["1990s"]),
    }
    return CoherenceContext(genre_map=genre_map, facet_rows=facet_rows)


def _select(rows, coherence):
    return _select_track_for_genre(
        "hardcore",
        rows,
        used_ids=set(),
        used_artists={},
        is_anchor=False,
        previous_track=_track(
            1, title="Gang Green", artist="Agnostic Front", genre="hardcore"
        ),
        coherence=coherence,
        recent_artists=["Agnostic Front"],
    )


def _scene_mate_and_famous_stranger():
    return [
        _track(
            2, title="Mate", artist="Gorilla Biscuits", genre="hardcore", popularity=0.3
        ),
        _track(3, title="Famous", artist="Mogwai", genre="hardcore", popularity=0.95),
    ]


def test_a_scene_mate_beats_a_more_popular_stranger():
    coherence = PathCoherence(_context(), origin=("Agnostic Front",), destination=())

    chosen = _select(_scene_mate_and_famous_stranger(), coherence)

    assert chosen["artist"] == "Gorilla Biscuits"


def test_without_a_coherence_context_popularity_still_decides():
    chosen = _select(_scene_mate_and_famous_stranger(), None)

    assert chosen["artist"] == "Mogwai"


def _punk_route_candidates():
    origin = _track(1, title="Origin", artist="Origin Act", genre="punk")
    destination = _track(10, title="Dest", artist="Dest Act", genre="post-hardcore")
    pools = {
        "punk": [
            _track(2, title="P1", artist="Punk One", genre="punk"),
            _track(3, title="P2", artist="Punk Two", genre="punk"),
            _track(4, title="P1b", artist="Punk One", genre="punk"),
            _track(5, title="P2b", artist="Punk Two", genre="punk"),
        ],
        "post-hardcore": [
            _track(6, title="H1", artist="Post One", genre="post-hardcore"),
            _track(7, title="H2", artist="Post Two", genre="post-hardcore"),
            _track(8, title="H3", artist="Post Three", genre="post-hardcore"),
            _track(9, title="H4", artist="Post Four", genre="post-hardcore"),
        ],
    }
    return origin, destination, pools


def test_the_artist_path_takes_a_new_artist_from_a_neighbouring_genre_before_a_repeat():
    origin, destination, pools = _punk_route_candidates()

    path = build_artist_scene_path_from_candidates(
        ["punk", "post-hardcore"],
        {"origin": [origin], "destination": [destination]},
        pools,
        step_count=8,
    )
    artists = [track["artist"] for track in path]

    # Six middle slots, six unused artists across the two genres: nobody returns.
    assert len(artists) == 8
    assert len(set(artists)) == 8


def test_the_artist_path_still_fills_every_slot_when_artists_run_out():
    origin, destination, pools = _punk_route_candidates()
    # Three artists with two tracks each fill the six middle slots only by repeating.
    pools["post-hardcore"] = [
        pools["post-hardcore"][0],
        _track(11, title="H1b", artist="Post One", genre="post-hardcore"),
    ]

    path = build_artist_scene_path_from_candidates(
        ["punk", "post-hardcore"],
        {"origin": [origin], "destination": [destination]},
        pools,
        step_count=8,
    )
    artists = [track["artist"] for track in path]
    counts = Counter(artists)

    assert len(artists) == 8
    assert all(left != right for left, right in zip(artists, artists[1:]))
    assert max(counts.values()) == 2
    assert counts["Origin Act"] == counts["Dest Act"] == 1


def test_the_genre_path_does_not_repeat_artists_while_the_pool_has_others():
    _origin, _destination, pools = _punk_route_candidates()
    # Punk One is the most popular, so a plain popularity ranking would use it twice.
    pools["punk"][0]["artist_popularity_score"] = 0.99
    pools["punk"][2]["artist_popularity_score"] = 0.99

    path = build_scene_path_from_candidates(
        ["punk", "post-hardcore"], pools, step_count=6
    )
    artists = [track["artist"] for track in path]

    assert len(artists) == 6
    assert len(set(artists)) == 6


def test_the_genre_path_repeats_only_when_the_pool_is_exhausted():
    pools = {
        "punk": [
            _track(2, title="P1", artist="Punk One", genre="punk"),
            _track(3, title="P2", artist="Punk Two", genre="punk"),
            _track(4, title="P1b", artist="Punk One", genre="punk"),
            _track(5, title="P2b", artist="Punk Two", genre="punk"),
        ]
    }

    path = build_scene_path_from_candidates(["punk"], pools, step_count=4)
    artists = [track["artist"] for track in path]

    assert len(artists) == 4
    assert all(left != right for left, right in zip(artists, artists[1:]))


@pytest.mark.parametrize(
    ("route", "genre", "expected"),
    [
        (["a", "b", "c"], "b", ["a", "c"]),
        (["a", "b", "c"], "a", ["b"]),
        (["a", "b", "c"], "c", ["b"]),
        (["a", "b", "c"], "missing", []),
        (["a"], "a", []),
    ],
)
def test_adjacent_route_genres_lists_both_neighbours(route, genre, expected):
    assert _adjacent_route_genres(route, genre) == expected


def test_recent_artist_keys_only_covers_the_cooldown_window():
    path = [{"artist": f"Act {index}"} for index in range(10)]

    recent = _recent_artist_keys(path, window=3)

    assert recent == {"act 7", "act 8", "act 9"}


def test_the_artist_path_keeps_its_length_when_only_an_album_limit_blocks_the_slot():
    origin = _track(1, title="O", artist="Origin Act", genre="punk")
    destination = _track(2, title="D", artist="Dest Act", genre="post-hardcore")
    # A split LP: three punk bands share one album, and the limit is two per album.
    split = {"album_id": 500, "album": "Split LP"}
    pools = {
        "punk": [
            _track(
                10, title="A1", artist="Band A", genre="punk", popularity=0.9, **split
            ),
            _track(
                11, title="B1", artist="Band B", genre="punk", popularity=0.8, **split
            ),
            _track(
                12, title="C1", artist="Band C", genre="punk", popularity=0.7, **split
            ),
        ],
        "post-hardcore": [],
    }

    path = build_artist_scene_path_from_candidates(
        ["punk", "post-hardcore"],
        {"origin": [origin], "destination": [destination]},
        pools,
        step_count=5,
    )
    artists = [track["artist"] for track in path]

    assert len(artists) == 5
    assert len(set(artists)) == 5


class _SpyContext(CoherenceContext):
    """Records the names a path builder scores, to check they are principal artists."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scored: list[str] = []
        self.recent: list[tuple[str, ...]] = []
        self.origins: set[tuple[str, ...]] = set()
        self.destinations: set[tuple[str, ...]] = set()
        self.prefetched: set[str] = set()

    def prefetch(self, artists):
        names = list(artists)
        self.prefetched.update(names)
        super().prefetch(names)

    def score_toward(self, artist, recent_artists, *, origin, destination, progress):
        self.scored.append(artist)
        self.recent.append(tuple(recent_artists))
        self.origins.add(tuple(origin))
        self.destinations.add(tuple(destination))
        return super().score_toward(
            artist,
            recent_artists,
            origin=origin,
            destination=destination,
            progress=progress,
        )


def _credited(track_id, *, principal, guests, genre, **extra):
    """A track credited to its owner and some guests, as collaborations are."""
    return _track(
        track_id,
        title=f"Collab {track_id}",
        artist=", ".join([principal, *guests]),
        genre=genre,
        principal_artist=principal,
        **extra,
    )


def test_a_collaboration_credit_is_scored_as_its_principal_artist():
    mate = _credited(
        2,
        principal="Gorilla Biscuits",
        guests=["Some Guest"],
        genre="hardcore",
        popularity=0.3,
    )
    famous = _track(
        3, title="Famous", artist="Mogwai", genre="hardcore", popularity=0.95
    )
    coherence = PathCoherence(_context(), origin=("Agnostic Front",), destination=())

    chosen = _select([mate, famous], coherence)

    assert chosen["artist"] == "Gorilla Biscuits, Some Guest"


def test_the_artist_path_scores_endpoints_and_recent_steps_as_principal_artists():
    origin = _credited(1, principal="Origin Act", guests=["Guest"], genre="punk")
    destination = _credited(
        10, principal="Dest Act", guests=["Other Guest"], genre="post-hardcore"
    )
    pools = {
        "punk": [
            _credited(2, principal="Punk One", guests=["G1"], genre="punk"),
            _credited(3, principal="Punk Two", guests=["G2"], genre="punk"),
        ],
        "post-hardcore": [
            _credited(6, principal="Post One", guests=["G3"], genre="post-hardcore"),
            _credited(7, principal="Post Two", guests=["G4"], genre="post-hardcore"),
        ],
    }
    spy = _SpyContext(genre_map={}, facet_rows={})

    build_artist_scene_path_from_candidates(
        ["punk", "post-hardcore"],
        {"origin": [origin], "destination": [destination]},
        pools,
        step_count=6,
        coherence_context=spy,
    )

    assert spy.origins == {("origin act",)}
    assert spy.destinations == {("dest act",)}
    assert spy.scored
    assert not any("," in name for name in spy.scored)
    assert not any("," in name for names in spy.recent for name in names)
    assert not any("," in name for name in spy.prefetched)


def test_the_genre_path_scores_candidates_and_recent_steps_as_principal_artists():
    pool = [
        _credited(index, principal=f"Band {index}", guests=["Guest"], genre="punk")
        for index in range(2, 8)
    ]
    spy = _SpyContext(genre_map={}, facet_rows={})

    build_scene_path_from_candidates(
        ["punk"],
        {"punk": pool},
        step_count=4,
        coherence_context=spy,
    )

    assert spy.scored
    assert not any("," in name for name in spy.scored)
    assert not any("," in name for names in spy.recent for name in names)
    assert not any("," in name for name in spy.prefetched)
