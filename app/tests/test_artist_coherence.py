"""Artist-to-artist coherence: genre, scene, era, origin and label."""

import pytest

from crate.artist_coherence import (
    DIMENSION_WEIGHTS,
    EMPTY_PROFILE,
    EMPTY_PROFILE_COHERENCE,
    UNKNOWN_MATCH,
    ArtistProfile,
    build_profile,
    coherence,
    era_similarity,
    genre_similarity,
)


def _rows(**dimensions):
    return [
        {"dimension": dimension, "slug": slug}
        for dimension, slugs in dimensions.items()
        for slug in slugs
    ]


AGNOSTIC_FRONT = build_profile(
    {"hardcore": 1.0, "hardcore punk": 0.88, "nyhc": 0.76, "punk": 0.64},
    _rows(
        scene=["new-york-hardcore"],
        era=["1980s", "1990s"],
        origin=["new-york", "united-states"],
        label=["roadrunner", "epitaph"],
    ),
)
SAME_SCENE = build_profile(
    {"hardcore": 1.0, "nyhc": 0.9, "hardcore punk": 0.7, "punk": 0.5},
    _rows(
        scene=["new-york-hardcore"],
        era=["1980s", "1990s"],
        origin=["new-york", "united-states"],
        label=["roadrunner"],
    ),
)
SOUNDS_ALIKE = build_profile(
    {"post-rock": 1.0, "ambient": 0.6},
    _rows(
        scene=["glasgow-post-rock"],
        era=["2000s"],
        origin=["glasgow", "united-kingdom"],
    ),
)


def test_weights_sum_to_one_and_genre_weighs_most():
    assert sum(DIMENSION_WEIGHTS.values()) == pytest.approx(1.0)
    assert DIMENSION_WEIGHTS["genre"] == max(DIMENSION_WEIGHTS.values())


def test_same_scene_era_and_label_beats_a_stranger():
    assert coherence(AGNOSTIC_FRONT, SAME_SCENE) > 0.9
    assert coherence(AGNOSTIC_FRONT, SOUNDS_ALIKE) < 0.1


def test_coherence_is_symmetric_and_bounded():
    forward = coherence(AGNOSTIC_FRONT, SAME_SCENE)
    assert forward == pytest.approx(coherence(SAME_SCENE, AGNOSTIC_FRONT))
    assert 0.0 <= coherence(SOUNDS_ALIKE, AGNOSTIC_FRONT) <= forward <= 1.0


def test_missing_facets_rank_between_a_match_and_a_mismatch():
    genres = {"hardcore": 1.0, "hardcore punk": 0.8}
    facets = dict(scene=["new-york-hardcore"], era=["1980s"], origin=["new-york"])
    anchor = build_profile(genres, _rows(**facets))
    match = build_profile(genres, _rows(**facets))
    no_facets = build_profile(genres, [])
    mismatch = build_profile(
        genres, _rows(scene=["boston-hardcore"], era=["2010s"], origin=["boston"])
    )
    assert (
        coherence(anchor, match)
        > coherence(anchor, no_facets)
        > coherence(anchor, mismatch)
    )


def test_an_artist_with_no_data_is_capped_below_a_neutral_gap():
    assert coherence(AGNOSTIC_FRONT, EMPTY_PROFILE) == EMPTY_PROFILE_COHERENCE
    assert coherence(EMPTY_PROFILE, AGNOSTIC_FRONT) == EMPTY_PROFILE_COHERENCE
    assert coherence(EMPTY_PROFILE, EMPTY_PROFILE) == EMPTY_PROFILE_COHERENCE
    assert EMPTY_PROFILE_COHERENCE < UNKNOWN_MATCH


def test_an_artist_with_genres_but_no_facets_is_still_a_partial_match():
    genres_only = build_profile({"hardcore": 1.0, "nyhc": 0.9}, [])

    assert coherence(AGNOSTIC_FRONT, genres_only) > EMPTY_PROFILE_COHERENCE
    assert coherence(AGNOSTIC_FRONT, genres_only) > coherence(
        AGNOSTIC_FRONT, EMPTY_PROFILE
    )


def test_an_artist_with_facets_but_no_genres_is_not_empty():
    facets_only = build_profile({}, _rows(scene=["new-york-hardcore"]))

    assert coherence(AGNOSTIC_FRONT, facets_only) > EMPTY_PROFILE_COHERENCE


def test_adjacent_decades_count_partially():
    same = era_similarity(frozenset({"1980s"}), frozenset({"1980s"}))
    next_decade = era_similarity(frozenset({"1980s"}), frozenset({"1990s"}))
    far = era_similarity(frozenset({"1980s"}), frozenset({"2010s"}))
    assert same == pytest.approx(1.0)
    assert 0.0 < next_decade < same
    assert far == pytest.approx(0.0)


def test_a_long_career_matches_a_single_decade_band_less_than_an_exact_era():
    long_career = frozenset({"1980s", "1990s", "2000s", "2010s"})
    one_decade = frozenset({"1980s"})
    assert era_similarity(long_career, one_decade) < era_similarity(
        one_decade, one_decade
    )


def test_era_ignores_values_that_are_not_decades():
    assert era_similarity(frozenset({"golden age"}), frozenset({"1980s"})) is None


def test_genre_similarity_saturates_for_closely_related_artists():
    left = {"hardcore": 1.0, "nyhc": 0.8, "punk": 0.4}
    right = {"hardcore": 1.0, "nyhc": 0.5, "punk": 0.5, "metal": 0.3}
    assert genre_similarity(left, right) == pytest.approx(1.0)
    assert genre_similarity(left, {"ambient": 1.0}) == 0.0
    assert genre_similarity(left, {}) is None


def test_a_bridge_genre_carries_partial_genre_credit():
    from_hardcore = {"hardcore": 1.0, "crossover thrash": 0.35}
    crossover = {"crossover thrash": 1.0, "hardcore": 0.35}
    unrelated = {"ambient": 1.0}
    assert genre_similarity(from_hardcore, crossover) > genre_similarity(
        from_hardcore, unrelated
    )
    assert genre_similarity(from_hardcore, crossover) > 0.4


def test_build_profile_keeps_only_known_dimensions():
    profile = build_profile(
        {"punk": 1.0},
        [
            {"dimension": "scene", "slug": "a"},
            {"dimension": "mood", "slug": "dark"},
            {"dimension": "genre", "slug": "punk"},
            {"dimension": "era", "slug": ""},
        ],
    )
    assert isinstance(profile, ArtistProfile)
    assert dict(profile.facets) == {"scene": frozenset({"a"})}


def _context(anchors=("agnostic front",)):
    genre_map = {
        "agnostic front": {"hardcore": 1.0, "hardcore punk": 0.88, "nyhc": 0.76},
        "gorilla biscuits": {"hardcore": 1.0, "nyhc": 0.9, "hardcore punk": 0.7},
        "mogwai": {"post-rock": 1.0, "ambient": 0.6},
    }
    facet_rows = {
        "agnostic front": _rows(
            scene=["new-york-hardcore"], era=["1980s"], label=["roadrunner"]
        ),
        "gorilla biscuits": _rows(
            scene=["new-york-hardcore"], era=["1980s"], label=["roadrunner"]
        ),
        "mogwai": _rows(scene=["glasgow-post-rock"], era=["1990s"]),
    }
    from crate.artist_coherence import CoherenceContext

    return CoherenceContext(genre_map=genre_map, facet_rows=facet_rows, anchors=anchors)


def test_context_ranks_a_scene_mate_above_a_sound_alike_without_audio():
    context = _context()
    assert context.score("Gorilla Biscuits") > 0.9
    assert context.score("Mogwai") < 0.15


def test_context_scores_the_seed_artist_itself_as_fully_coherent():
    assert _context().score("Agnostic Front") == pytest.approx(1.0)


def test_context_follows_the_previous_artist_as_well_as_the_seed():
    context = _context(anchors=("mogwai",))
    heading_to_hardcore = context.score("Gorilla Biscuits", ["Agnostic Front"])
    cold = context.score("Gorilla Biscuits")
    assert heading_to_hardcore > cold


def test_context_caps_unknown_artists_and_caches_scores():
    context = _context()
    assert context.score("Nobody At All") == pytest.approx(
        EMPTY_PROFILE_COHERENCE, abs=0.01
    )
    assert context.score("Nobody At All") == context.score("nobody at all")


def _path_context():
    from crate.artist_coherence import CoherenceContext

    genre_map = {
        "agnostic front": {"hardcore": 1.0, "nyhc": 0.8},
        "biohazard": {"hardcore": 0.8, "metal": 0.7, "nyhc": 0.6},
        "pantera": {"metal": 1.0, "groove metal": 0.8, "hardcore": 0.25},
        "sepultura": {"metal": 1.0, "thrash metal": 0.8, "groove metal": 0.5},
        "mogwai": {"post-rock": 1.0},
    }
    facet_rows = {
        "agnostic front": _rows(scene=["new-york-hardcore"], era=["1980s"]),
        "biohazard": _rows(scene=["new-york-hardcore"], era=["1990s"]),
        "pantera": _rows(scene=["texas-metal"], era=["1990s"]),
        "sepultura": _rows(scene=["brazilian-metal"], era=["1990s"]),
        "mogwai": _rows(scene=["glasgow-post-rock"], era=["1990s"]),
    }
    return CoherenceContext(genre_map=genre_map, facet_rows=facet_rows)


def test_a_path_steps_through_a_bridge_artist_toward_the_destination():
    context = _path_context()
    origin, destination = ["Agnostic Front"], ["Sepultura"]
    early = context.score_toward(
        "Biohazard",
        ["Agnostic Front"],
        origin=origin,
        destination=destination,
        progress=0.2,
    )
    stranger = context.score_toward(
        "Mogwai",
        ["Agnostic Front"],
        origin=origin,
        destination=destination,
        progress=0.2,
    )
    assert early > stranger
    # Biohazard (hardcore and metal) leads from the hardcore origin; as the path
    # nears the metal destination the metal side takes over.
    late_metal = context.score_toward(
        "Pantera", ["Biohazard"], origin=origin, destination=destination, progress=0.9
    )
    late_hardcore = context.score_toward(
        "Agnostic Front",
        ["Biohazard"],
        origin=origin,
        destination=destination,
        progress=0.9,
    )
    assert late_metal > late_hardcore


def test_progress_moves_the_pull_from_the_origin_to_the_destination():
    context = _path_context()
    kwargs = dict(origin=["Agnostic Front"], destination=["Sepultura"])
    start = context.score_toward("Pantera", [], progress=0.0, **kwargs)
    end = context.score_toward("Pantera", [], progress=1.0, **kwargs)
    assert end > start


def test_anchor_lists_are_capped():
    from crate.artist_coherence import MAX_ANCHORS, CoherenceContext

    context = CoherenceContext(
        genre_map={}, facet_rows={}, anchors=[f"artist {n}" for n in range(100)]
    )
    assert len(context.anchors) == MAX_ANCHORS


def test_prefetch_loads_missing_artists_once_in_one_batch():
    from crate.artist_coherence import CoherenceContext

    calls = []

    def loader(names):
        calls.append(list(names))
        return {"gorilla biscuits": _rows(scene=["new-york-hardcore"], era=["1980s"])}

    context = CoherenceContext(
        genre_map={},
        facet_rows={
            "agnostic front": _rows(scene=["new-york-hardcore"], era=["1980s"])
        },
        anchors=["Agnostic Front"],
        facet_loader=loader,
    )
    before = context.score("Gorilla Biscuits")
    context = CoherenceContext(
        genre_map={},
        facet_rows={
            "agnostic front": _rows(scene=["new-york-hardcore"], era=["1980s"])
        },
        anchors=["Agnostic Front"],
        facet_loader=loader,
    )
    context.prefetch(["Gorilla Biscuits", "Nobody", "agnostic front"])
    context.prefetch(["Gorilla Biscuits", "Nobody"])
    assert calls == [["gorilla biscuits", "nobody"]]
    assert context.score("Gorilla Biscuits") > before


def test_path_coherence_follows_the_builder_progress():
    from crate.artist_coherence import PathCoherence

    path = PathCoherence(
        _path_context(), origin=("Agnostic Front",), destination=("Sepultura",)
    )
    path.progress = 0.0
    start = path.score("Pantera", [])
    path.progress = 1.0
    assert path.score("Pantera", []) > start


def test_spread_samples_evenly_and_keeps_order():
    from crate.artist_coherence import spread

    items = [f"artist {n:02d}" for n in range(100)]
    sample = spread(items, 5)

    assert sample == ["artist 00", "artist 25", "artist 50", "artist 74", "artist 99"]
    assert spread(items[:3], 5) == items[:3]
    assert spread(items, 1) == ["artist 00"]
    assert spread(items, 0) == []


def test_capped_anchors_cover_the_whole_list_not_just_its_start():
    from crate.artist_coherence import MAX_ANCHORS, CoherenceContext

    names = [f"artist {n:03d}" for n in range(200)]
    context = CoherenceContext(genre_map={}, facet_rows={}, anchors=names)

    assert len(context.anchors) == MAX_ANCHORS
    assert context.anchors[0] == "artist 000"
    assert context.anchors[-1] == "artist 199"


def test_a_member_of_the_seed_is_fully_coherent_even_when_not_an_anchor():
    from crate.artist_coherence import CoherenceContext

    names = [f"artist {n:03d}" for n in range(200)]
    context = CoherenceContext(
        genre_map={}, facet_rows={}, anchors=names, members=names
    )
    stranger = CoherenceContext(genre_map={}, facet_rows={}, anchors=names)

    assert "artist 001" not in context.anchors
    assert context.score("artist 001") == pytest.approx(1.0)
    assert stranger.score("artist 001") < 1.0


def test_scores_cached_before_their_facets_arrive_are_recomputed():
    from crate.artist_coherence import CoherenceContext

    facets = {
        "agnostic front": _rows(scene=["new-york-hardcore"], era=["1980s"]),
        "gorilla biscuits": _rows(scene=["new-york-hardcore"], era=["1980s"]),
    }
    genres = {
        "agnostic front": {"hardcore": 1.0},
        "gorilla biscuits": {"hardcore": 1.0},
    }
    context = CoherenceContext(
        genre_map=genres,
        facet_rows={"gorilla biscuits": facets["gorilla biscuits"]},
        facet_loader=lambda names: {
            name: facets[name] for name in names if name in facets
        },
    )

    before = context.score("Gorilla Biscuits", ["Agnostic Front"])
    context.prefetch(["Agnostic Front"])
    after = context.score("Gorilla Biscuits", ["Agnostic Front"])

    # Without the facets only the genre counts and the rest is unknown (0.55); with
    # them the shared scene and era lift it.
    assert before < 0.6
    assert after > 0.8
