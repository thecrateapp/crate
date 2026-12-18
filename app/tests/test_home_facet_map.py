"""Home facet map: the user's genres, scenes and labels ranked from their listening."""

from __future__ import annotations

import logging

import pytest
from sqlalchemy import text

from crate.db import home_facet_map
from crate.db.home_context import plays_by_artist

_SESSION = object()


def _context(
    *,
    top: list[tuple[str, int]] | None = None,
    followed: list[str] | None = None,
    genres: list[str] | None = None,
) -> dict:
    top = top or []
    top_lower = [name.lower() for name, _ in top]
    return {
        "top_artists": [
            {"artist_name": name, "play_count": plays} for name, plays in top
        ],
        "interest_artists_lower": list(
            dict.fromkeys(top_lower + [name.lower() for name in followed or []])
        ),
        "mix_seed_genres": [
            {"slug": slug, "name": slug.replace("-", " "), "score": 1.0}
            for slug in genres or []
        ],
    }


def _tile(kind: str, slug: str) -> dict:
    return {
        "kind": kind,
        "slug": slug,
        "name": slug.title(),
        "artist_count": 3,
        "cover_url": None,
        "top_artist_ids": [],
    }


def _stub(
    monkeypatch,
    *,
    facets: dict[str, list[tuple[str, str]]],
    reviewed: set[tuple[str, str]] | None = None,
    known_genres: set[str] | None = None,
    heard: dict[str, list[str]] | None = None,
    near: list[str] | Exception | None = None,
) -> dict[str, list]:
    """Stub every read. ``heard`` maps a kind to the slugs of its 90d rollup rows in
    rollup order (ids are 100, 101, ...); ``near`` is what ``near_scenes`` returns
    (slugs) or raises."""
    calls: dict[str, list] = {
        "facets": [],
        "entity": [],
        "genre": [],
        "heard": [],
        "near": [],
    }

    def read_heard(kind, user_id, *, limit, session=None):
        calls["heard"].append((kind, user_id, limit, session))
        return [
            {"id": 100 + index, "slug": slug}
            for index, slug in enumerate((heard or {}).get(kind, []))
        ]

    def get_near(heard_scene_ids, *, limit=8, session=None):
        calls["near"].append((list(heard_scene_ids), limit, session))
        if isinstance(near, Exception):
            raise near
        return [
            {"scene_id": 900 + index, "slug": slug, "shared_artists": 41}
            for index, slug in enumerate(near or [])
        ][:limit]

    monkeypatch.setattr(home_facet_map, "read_heard_entities", read_heard)
    monkeypatch.setattr(home_facet_map, "near_scenes", get_near)

    def get_facets(names, *, session=None):
        calls["facets"].append((list(names), session))
        return {
            name: [
                {"dimension": dimension, "slug": slug, "name": slug.title()}
                for dimension, slug in facets.get(name, [])
            ]
            for name in names
            if name in facets
        }

    def entity_tiles(kind, slugs, *, reviewed_only=True, session=None):
        calls["entity"].append((kind, list(slugs), reviewed_only, session))
        return {
            slug: _tile(kind, slug)
            for slug in slugs
            if reviewed is None or (kind, slug) in reviewed
        }

    def genre_tiles(slugs, *, session=None):
        calls["genre"].append((list(slugs), session))
        return {
            slug: _tile("genre", slug)
            for slug in slugs
            if known_genres is None or slug in known_genres
        }

    monkeypatch.setattr(home_facet_map, "get_artist_facets_by_names", get_facets)
    monkeypatch.setattr(home_facet_map, "entity_tiles", entity_tiles)
    monkeypatch.setattr(home_facet_map, "genre_tiles", genre_tiles)
    return calls


def _slugs(items: list[dict]) -> list[str]:
    return [f"{item['kind']}:{item['slug']}" for item in items]


def test_plays_by_artist_maps_lowercase_names_to_play_counts():
    context = {
        "top_artists": [
            {"artist_name": "Stereolab", "play_count": 12},
            {"artist_name": "Broadcast", "play_count": None},
            {"artist_name": "", "play_count": 3},
        ]
    }

    assert plays_by_artist(context) == {"stereolab": 12, "broadcast": 0}
    assert plays_by_artist({}) == {}


def test_scene_weight_is_the_sum_of_play_counts_of_its_artists(monkeypatch):
    _stub(
        monkeypatch,
        facets={
            "a": [("scene", "canterbury")],
            "b": [("scene", "canterbury")],
            "c": [("scene", "krautrock")],
        },
    )
    context = _context(top=[("C", 7), ("A", 5), ("B", 4)])

    items = home_facet_map.build_facet_map(context, user_id=7, session=_SESSION)

    assert _slugs(items) == ["scene:canterbury", "scene:krautrock"]


def test_followed_only_artists_weigh_one(monkeypatch):
    _stub(
        monkeypatch,
        facets={
            "played": [("label", "warp")],
            "f1": [("label", "4ad")],
            "f2": [("label", "4ad")],
            "f3": [("label", "4ad")],
        },
    )
    context = _context(top=[("Played", 2)], followed=["F1", "F2", "F3"])

    items = home_facet_map.build_facet_map(context, user_id=7, session=_SESSION)

    # 4AD: three followed-only artists weigh 1 each (3) > Warp: 2 plays.
    assert _slugs(items) == ["label:4ad", "label:warp"]


def test_only_scene_and_label_dimensions_are_ranked(monkeypatch):
    calls = _stub(
        monkeypatch,
        facets={
            "a": [
                ("era", "1990s"),
                ("origin", "uk"),
                ("scene", "bristol"),
                ("label", "warp"),
            ]
        },
    )

    items = home_facet_map.build_facet_map(
        _context(top=[("A", 3)]), user_id=7, session=_SESSION
    )

    assert _slugs(items) == ["scene:bristol", "label:warp"]
    assert {kind for kind, *_ in calls["entity"]} == {"scene", "label"}


def test_unreviewed_entities_are_dropped(monkeypatch):
    calls = _stub(
        monkeypatch,
        facets={"a": [("scene", "draft"), ("scene", "canterbury")]},
        reviewed={("scene", "canterbury")},
    )

    items = home_facet_map.build_facet_map(
        _context(top=[("A", 3)]), user_id=7, session=_SESSION
    )

    assert _slugs(items) == ["scene:canterbury"]
    assert all(reviewed_only for _, _, reviewed_only, _ in calls["entity"])


def test_kinds_are_interleaved_by_rank(monkeypatch):
    _stub(
        monkeypatch,
        facets={
            "a": [("scene", "s1"), ("label", "l1")],
            "b": [("scene", "s2"), ("label", "l2")],
        },
    )
    context = _context(top=[("A", 9), ("B", 4)], genres=["g1", "g2", "g3"])

    items = home_facet_map.build_facet_map(context, user_id=7, session=_SESSION)

    assert _slugs(items) == [
        "genre:g1",
        "scene:s1",
        "label:l1",
        "genre:g2",
        "scene:s2",
        "label:l2",
        "genre:g3",
    ]


def test_each_kind_capped_at_eight(monkeypatch):
    names = [f"artist-{index}" for index in range(20)]
    calls = _stub(
        monkeypatch,
        facets={
            name: [("scene", f"scene-{index:02d}"), ("label", f"label-{index:02d}")]
            for index, name in enumerate(names)
        },
        reviewed={("scene", f"scene-{index:02d}") for index in range(4, 20)}
        | {("label", f"label-{index:02d}") for index in range(20)},
    )
    context = _context(
        top=[(name, 100 - index) for index, name in enumerate(names)],
        genres=[f"genre-{index:02d}" for index in range(12)],
    )

    items = home_facet_map.build_facet_map(context, user_id=7, session=_SESSION)

    by_kind = {
        kind: [item["slug"] for item in items if item["kind"] == kind]
        for kind in ("genre", "scene", "label")
    }
    assert by_kind["genre"] == [f"genre-{index:02d}" for index in range(8)]
    assert by_kind["label"] == [f"label-{index:02d}" for index in range(8)]
    # The first four scenes are unreviewed: the whole ranked list is looked up in one
    # read, so the reviewed ones below them still fill 8 tiles.
    assert by_kind["scene"] == [f"scene-{index:02d}" for index in range(4, 12)]
    assert len(items) == 24
    scene_lookup = next(call for call in calls["entity"] if call[0] == "scene")
    assert len(scene_lookup[1]) == 20


def test_empty_context_returns_empty_list(monkeypatch):
    calls = _stub(monkeypatch, facets={})

    assert home_facet_map.build_facet_map(_context(), user_id=7, session=_SESSION) == []
    assert (
        home_facet_map.build_facet_map(
            {"top_artists": [], "interest_artists_lower": [], "mix_seed_genres": []},
            user_id=7,
        )
        == []
    )
    assert calls == {"facets": [], "entity": [], "genre": [], "heard": [], "near": []}


def test_tile_payload_has_no_play_counts(monkeypatch):
    _stub(
        monkeypatch,
        facets={"a": [("scene", "bristol"), ("label", "warp")]},
    )

    items = home_facet_map.build_facet_map(
        _context(top=[("A", 41)], genres=["trip-hop"]), user_id=7, session=_SESSION
    )

    assert len(items) == 3
    for item in items:
        assert set(item) == {
            "kind",
            "slug",
            "name",
            "artist_count",
            "cover_url",
            "top_artist_ids",
            "reason",
        }
        assert item["reason"] == "heard"
        assert 41 not in item.values()


# ── Rollup ranking and near what you hear ────────────────────────────


def test_heard_scenes_rank_by_rollup_plays(monkeypatch):
    calls = _stub(
        monkeypatch,
        # Phase 2 weighting would put "krautrock" first (7 plays against 5).
        facets={"a": [("scene", "canterbury")], "c": [("scene", "krautrock")]},
        heard={"scene": ["canterbury", "draft", "krautrock"], "label": ["warp"]},
        reviewed={("scene", "canterbury"), ("scene", "krautrock"), ("label", "warp")},
    )
    context = _context(top=[("C", 7), ("A", 5)])

    items = home_facet_map.build_facet_map(context, user_id=7, session=_SESSION)

    assert _slugs(items) == ["scene:canterbury", "label:warp", "scene:krautrock"]
    assert {item["reason"] for item in items} == {"heard"}
    # Both kinds have rollup rows: the artist facet read is skipped entirely.
    assert calls["facets"] == []
    assert [(kind, user_id) for kind, user_id, *_ in calls["heard"]] == [
        ("scene", 7),
        ("label", 7),
    ]
    # More rollup candidates than tiles are read, so unreviewed rows cannot crowd
    # reviewed ones out; the trim happens after resolution.
    assert all(
        limit > home_facet_map.FACET_MAP_PER_KIND for *_, limit, _ in calls["heard"]
    )
    scene_lookup = next(call for call in calls["entity"] if call[0] == "scene")
    assert scene_lookup[1][:3] == ["canterbury", "draft", "krautrock"]


def test_user_without_rollup_rows_keeps_the_phase2_ranking(monkeypatch):
    calls = _stub(
        monkeypatch,
        facets={
            "a": [("scene", "canterbury"), ("label", "virgin")],
            "c": [("scene", "krautrock"), ("label", "brain")],
        },
        # Rollups pending backfill for scenes only: labels already have rows.
        heard={"label": ["warp"]},
    )
    context = _context(top=[("C", 7), ("A", 5)])

    items = home_facet_map.build_facet_map(context, user_id=7, session=_SESSION)

    assert _slugs(items) == ["scene:krautrock", "label:warp", "scene:canterbury"]
    assert calls["facets"] == [(["c", "a"], _SESSION)]
    # A phase 2 scene ranking has no rollup ids, so no near scenes are looked up.
    assert calls["near"] == []


def test_near_tiles_carry_reason_near_and_no_numbers(monkeypatch):
    calls = _stub(
        monkeypatch,
        facets={},
        heard={"scene": ["canterbury", "draft"]},
        reviewed={("scene", "canterbury"), ("scene", "near-a"), ("scene", "near-b")},
        near=["near-a", "near-b", "near-c"],
    )
    context = _context(followed=["A"], genres=["g1", "g2", "g3"])

    items = home_facet_map.build_facet_map(
        context, user_id=7, per_kind=3, session=_SESSION
    )

    # Near scenes come after the heard ones, with at most per_kind scenes in total,
    # and the interleave across kinds is unchanged.
    assert _slugs(items) == [
        "genre:g1",
        "scene:canterbury",
        "genre:g2",
        "scene:near-a",
        "genre:g3",
        "scene:near-b",
    ]
    reasons = {item["slug"]: item["reason"] for item in items}
    assert reasons == {
        "g1": "heard",
        "g2": "heard",
        "g3": "heard",
        "canterbury": "heard",
        "near-a": "near",
        "near-b": "near",
    }
    for item in items:
        assert set(item) == {
            "kind",
            "slug",
            "name",
            "artist_count",
            "cover_url",
            "top_artist_ids",
            "reason",
        }
        assert 41 not in item.values()
    # Every heard rollup scene (reviewed or not) is excluded from near, and near only
    # fills the slots the heard scenes left.
    assert calls["near"] == [([100, 101], 2, _SESSION)]


def test_near_scenes_skipped_when_heard_scenes_fill_the_kind(monkeypatch):
    calls = _stub(
        monkeypatch,
        facets={},
        heard={"scene": ["s1", "s2"]},
        near=["near-a"],
    )

    items = home_facet_map.build_facet_map(
        _context(followed=["A"]), user_id=7, per_kind=2, session=_SESSION
    )

    assert _slugs(items) == ["scene:s1", "scene:s2"]
    assert calls["near"] == []


def test_failure_in_near_scenes_keeps_the_heard_tiles(monkeypatch, caplog):
    _stub(
        monkeypatch,
        facets={},
        heard={"scene": ["canterbury"], "label": ["warp"]},
        near=RuntimeError("near view unavailable"),
    )

    with caplog.at_level(logging.WARNING):
        items = home_facet_map.build_facet_map(
            _context(followed=["A"], genres=["g1"]), user_id=7, session=_SESSION
        )

    assert _slugs(items) == ["genre:g1", "scene:canterbury", "label:warp"]
    assert "Home near scenes failed for user 7" in caplog.text


def test_only_the_first_forty_interest_artists_are_read(monkeypatch):
    calls = _stub(monkeypatch, facets={})
    names = [f"Artist {index}" for index in range(50)]

    home_facet_map.build_facet_map(
        _context(followed=names), user_id=7, session=_SESSION
    )

    assert calls["facets"] == [([name.lower() for name in names[:40]], _SESSION)]


def test_all_reads_share_the_given_session(monkeypatch):
    calls = _stub(monkeypatch, facets={"a": [("scene", "bristol")]})

    home_facet_map.build_facet_map(
        _context(top=[("A", 1)], genres=["trip-hop"]), user_id=7, session=_SESSION
    )

    assert calls["facets"][0][1] is _SESSION
    assert all(call[3] is _SESSION for call in calls["entity"])
    assert calls["genre"] == [(["trip-hop"], _SESSION)]


# ── Payload and section isolation ────────────────────────────────────


def _stub_discovery_payload(monkeypatch, discovery, *, snapshot=None) -> None:
    from crate.db import home_discovery_surface

    # The per-user Home snapshot the "facet-map" section reads first; cold by default.
    monkeypatch.setattr(
        home_discovery_surface,
        "get_home_discovery_snapshot",
        lambda _user_id: snapshot or home_discovery_surface._cold_home_payload(7),
    )
    context = _context(top=[("A", 3)], genres=["trip-hop"])
    context.update(
        {
            "top_albums": [],
            "followed_names_lower": [],
            "followed": [],
            "top_artist_names_lower": ["a"],
            "top_genres_lower": ["trip hop"],
        }
    )
    monkeypatch.setattr(
        discovery, "get_cached_home_context", lambda *_args, **_kwargs: context
    )
    for name in (
        "_get_home_hero_bundle",
        "recent_releases_from_context",
        "_precomputed_new_arrivals_mix",
        "_build_home_suggested_albums",
        "_build_home_upcoming_albums",
        "_global_home_track_rows",
        "_build_home_recommended_tracks",
        "_build_custom_mix_summaries",
        "merged_artists_from_context",
        "_build_core_discovery_artists",
        "get_home_recently_played",
        "_build_radio_stations",
        "get_home_favorite_artists",
        "_build_core_playlists",
        "_build_recent_global_artists",
        "get_month_replay_mix",
        "_build_home_upcoming",
    ):
        monkeypatch.setattr(discovery, name, lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        discovery, "_get_home_hero_bundle", lambda *_args, **_kwargs: None
    )


def test_facet_map_lands_in_the_discovery_payload(monkeypatch):
    from crate.db import home_personalized_discovery as discovery

    _stub_discovery_payload(monkeypatch, discovery)
    tiles = [_tile("genre", "trip-hop")]
    built: list[dict] = []
    monkeypatch.setattr(
        discovery,
        "build_facet_map",
        lambda _context, **kwargs: built.append(kwargs) or tiles,
    )

    assert discovery.build_home_discovery_payload(7)["facet_map"] == tiles
    assert built == [{"user_id": 7}]


def test_facet_map_failure_does_not_break_the_snapshot(monkeypatch, caplog):
    from crate.db import home_personalized_discovery as discovery

    _stub_discovery_payload(monkeypatch, discovery)

    def boom(_context, **_kwargs):
        raise RuntimeError("facet view unavailable")

    monkeypatch.setattr(discovery, "build_facet_map", boom)

    with caplog.at_level(logging.WARNING):
        payload = discovery.build_home_discovery_payload(7)

    assert payload["facet_map"] == []
    assert "custom_mixes" in payload
    assert "Home facet map failed for user 7" in caplog.text


def test_facet_map_section_survives_a_failing_build(monkeypatch, caplog):
    from crate.db import home_personalized_discovery as discovery

    _stub_discovery_payload(monkeypatch, discovery)
    monkeypatch.setattr(
        discovery,
        "build_facet_map",
        lambda _context, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )

    with caplog.at_level(logging.WARNING):
        section = discovery.get_home_section(7, "facet-map", limit=12)

    assert section == {
        "id": "facet-map",
        "title": "Your map",
        "subtitle": "Genres, scenes and labels you listen to",
        "items": [],
    }
    assert "Home facet map failed for user 7" in caplog.text


def test_facet_map_section_returns_the_sliced_map(monkeypatch):
    from crate.db import home_personalized_discovery as discovery

    _stub_discovery_payload(monkeypatch, discovery)
    contexts = {
        28: _context(followed=["Payload"]) | {"top_albums": [], "top_genres_lower": []},
        84: _context(followed=["Section"]) | {"top_albums": [], "top_genres_lower": []},
    }
    reads: list[dict] = []

    def read_context(_user_id, **limits):
        reads.append(limits)
        return contexts[limits["top_artist_limit"]]

    monkeypatch.setattr(discovery, "get_cached_home_context", read_context)
    tiles = [_tile("scene", f"scene-{index}") for index in range(5)]
    seen: list[dict] = []
    monkeypatch.setattr(
        discovery,
        "build_facet_map",
        lambda context, **kwargs: seen.append(context | kwargs) or tiles,
    )

    section = discovery.get_home_section(7, "facet-map", limit=42)
    sliced = discovery.get_home_section(7, "facet-map", limit=3)

    assert section["items"] == tiles
    assert sliced["items"] == tiles[:3]
    # "View all" ranks from the Home payload's context, not the section's wider one,
    # and a cold "View all" never builds the wide context at all.
    assert seen == [contexts[28] | {"user_id": 7}] * 2
    assert (
        reads
        == [{"top_artist_limit": 28, "top_album_limit": 12, "top_genre_limit": 8}] * 2
    )


def test_facet_map_section_serves_a_warm_snapshot_without_building(monkeypatch):
    from crate.db import home_personalized_discovery as discovery

    tiles = [_tile("label", f"label-{index}") for index in range(5)]
    _stub_discovery_payload(
        monkeypatch,
        discovery,
        snapshot={"facet_map": tiles, "snapshot": {"version": 3, "stale": False}},
    )
    monkeypatch.setattr(
        discovery,
        "build_facet_map",
        lambda _context, **_kwargs: (_ for _ in ()).throw(
            AssertionError("built in request")
        ),
    )
    monkeypatch.setattr(
        discovery,
        "get_cached_home_context",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("context read in request")
        ),
    )

    section = discovery.get_home_section(7, "facet-map", limit=3)

    assert section["items"] == tiles[:3]


def test_facet_map_section_builds_when_the_snapshot_is_cold(monkeypatch):
    from crate.db import home_personalized_discovery as discovery

    _stub_discovery_payload(monkeypatch, discovery)
    tiles = [_tile("genre", "trip-hop")]
    built: list[dict] = []
    monkeypatch.setattr(
        discovery,
        "build_facet_map",
        lambda context, **kwargs: built.append(kwargs) or tiles,
    )

    section = discovery.get_home_section(7, "facet-map", limit=3)

    assert section["items"] == tiles
    assert built == [{"user_id": 7}]


def test_genres_from_later_seeds_fill_the_cut(monkeypatch):
    _stub(
        monkeypatch,
        facets={},
        known_genres={"g3", "g4", "g5"},
    )
    context = _context(genres=["g1", "g2", "g3", "g4", "g5"])

    items = home_facet_map.build_facet_map(
        context, user_id=7, per_kind=2, session=_SESSION
    )

    assert _slugs(items) == ["genre:g3", "genre:g4"]


# ── PostgreSQL: genre tiles and slug round trips ─────────────────────


def _core_genre(
    session,
    slug: str,
    name: str,
    *,
    cover_path: str | None = None,
    origin: str = "core",
    raw_slugs: tuple[str, ...] = (),
) -> int:
    genre_id = session.execute(
        text(
            """
            INSERT INTO genre_taxonomy_nodes
                (slug, name, cover_path, taxonomy_id, origin, global_genre_uid)
            VALUES (:slug, :name, :cover_path, 'crate-core', :origin, gen_random_uuid())
            ON CONFLICT (slug) DO UPDATE
            SET name = EXCLUDED.name,
                cover_path = EXCLUDED.cover_path,
                taxonomy_id = EXCLUDED.taxonomy_id,
                origin = EXCLUDED.origin
            RETURNING id
            """
        ),
        {"slug": slug, "name": name, "cover_path": cover_path, "origin": origin},
    ).scalar_one()
    # No self-alias here on purpose: the core seed writes the node's own slug as an
    # alias, and the tests rely on that seeded row rather than a fixture copy of it.
    for raw_slug in raw_slugs:
        session.execute(
            text(
                """
                INSERT INTO genre_taxonomy_aliases (alias_slug, alias_name, genre_id)
                VALUES (:alias_slug, :alias_name, :genre_id)
                ON CONFLICT (alias_slug) DO UPDATE SET genre_id = EXCLUDED.genre_id
                """
            ),
            {
                "alias_slug": raw_slug,
                "alias_name": raw_slug.replace("-", " "),
                "genre_id": genre_id,
            },
        )
    return genre_id


@pytest.fixture
def genre_library(pg_db):
    from crate.db.tx import transaction_scope
    from crate.genre_taxonomy import invalidate_runtime_taxonomy_cache

    for name, listeners in (("Portishead", 900), ("Massive Attack", 800)):
        pg_db.upsert_artist({"name": name, "listeners": listeners})
    pg_db.upsert_artist({"name": "Tricky", "listeners": 100})
    pg_db.upsert_artist({"name": "My Bloody Valentine", "listeners": 700})
    pg_db.set_artist_genres(
        "Portishead", [("trip hop", 1.0, "test"), ("bristol sound", 0.9, "test")]
    )
    pg_db.set_artist_genres("Massive Attack", [("bristol sound", 0.95, "test")])
    pg_db.set_artist_genres("Tricky", [("trip hop", 0.2, "test")])
    pg_db.set_artist_genres("My Bloody Valentine", [("shoegaze", 1.0, "test")])
    pg_db.upsert_artist({"name": "Nameless Band"})
    pg_db.set_artist_genres("Nameless Band", [("nameless gaze", 1.0, "test")])
    with transaction_scope() as session:
        _core_genre(
            session,
            "trip-hop",
            "Trip Hop",
            cover_path="trip-hop.webp",
            raw_slugs=("bristol-sound",),
        )
        _core_genre(session, "shoegaze", "Shoegaze")
        _core_genre(session, "dreamgaze", "Dreamgaze", origin="overlay")
        _core_genre(session, "nameless-gaze", "", raw_slugs=("nameless-gaze",))
        _core_genre(session, "silent-gaze", "Silent Gaze", raw_slugs=("silent-gaze",))
    invalidate_runtime_taxonomy_cache()
    with transaction_scope() as session:
        return {
            row["name"]: row["id"]
            for row in session.execute(
                text("SELECT id, name FROM library_artists")
            ).mappings()
        }


def test_genre_tiles_counts_artists_and_builds_cover_url(genre_library):
    from crate.db.queries.genre_tiles import genre_tiles

    tiles = genre_tiles(["trip-hop", "shoegaze", "no-such-genre"])

    assert set(tiles) == {"trip-hop", "shoegaze"}
    # Portishead counts once across both raw tags; Tricky is below the membership bar.
    assert tiles["trip-hop"] == {
        "kind": "genre",
        "slug": "trip-hop",
        # The taxonomy node's own name, cased as curated.
        "name": "Trip Hop",
        "artist_count": 2,
        "cover_url": "/api/genres/trip-hop/cover?size=640&format=webp",
        "top_artist_ids": [],
    }
    assert tiles["shoegaze"]["artist_count"] == 1
    assert tiles["shoegaze"]["cover_url"] == (
        f"/api/artists/{genre_library['My Bloody Valentine']}"
        "/background?size=640&format=webp"
    )
    assert genre_tiles([]) == {}


def test_genre_tile_name_falls_back_to_the_display_name(genre_library):
    from crate.db.queries.genre_tiles import genre_tiles
    from crate.genre_taxonomy import get_genre_display_name

    tiles = genre_tiles(["nameless-gaze"])

    assert tiles["nameless-gaze"]["name"] == get_genre_display_name("nameless-gaze")
    assert tiles["nameless-gaze"]["name"] == "nameless gaze"


def test_genre_tiles_omit_nodes_without_library_artists(genre_library):
    from crate.db.queries.genre_tiles import genre_tiles

    # "silent-gaze" is a core node with an alias but no artist: a dead tile.
    assert set(genre_tiles(["silent-gaze", "shoegaze"])) == {"shoegaze"}


def test_genre_tiles_skip_nodes_the_genre_page_cannot_open(genre_library):
    from crate.db.queries.genre_tiles import genre_tiles
    from crate.db.queries.global_catalog import get_global_genre_detail

    # An overlay node 404s on the genre page, so it never becomes a tile.
    assert get_global_genre_detail("dreamgaze") is None
    assert genre_tiles(["dreamgaze"]) == {}


def test_mix_seed_genre_slugs_open_on_the_genre_page(genre_library):
    from crate.db.queries.genre_tiles import genre_tiles
    from crate.db.queries.global_catalog import get_global_genre_detail
    from crate.genre_taxonomy import (
        choose_mix_seed_genres,
        invalidate_runtime_taxonomy_cache,
    )

    invalidate_runtime_taxonomy_cache()
    seeds = choose_mix_seed_genres(
        [
            {"genre_name": "bristol sound", "play_count": 9},
            {"genre_name": "shoegaze", "play_count": 4},
        ]
    )
    seed_slugs = [seed["slug"] for seed in seeds]

    assert seed_slugs[:2] == ["trip-hop", "shoegaze"]
    tiles = genre_tiles(seed_slugs)
    assert set(tiles) == {"trip-hop", "shoegaze"}
    for slug in tiles:
        detail = get_global_genre_detail(slug)
        assert detail is not None
        assert detail["slug"] == slug


def test_facet_slugs_resolve_to_scene_and_label_tiles(pg_db):
    from crate.db.queries.artist_facets import get_artist_facets_by_names
    from crate.db.queries.entities import entity_tiles
    from crate.db.repositories.entities import assign_artist, create_entity

    from crate.db.tx import transaction_scope

    pg_db.upsert_artist({"name": "Hatfield and the North"})
    with transaction_scope() as session:
        artist_id = session.execute(
            text("SELECT id FROM library_artists WHERE name = 'Hatfield and the North'")
        ).scalar_one()
    create_entity(
        "scene",
        {"name": "Canterbury Scene", "kind": "collective", "reviewed": True},
        source="manual",
    )
    create_entity(
        "label", {"name": "Virgin Records", "reviewed": True}, source="manual"
    )
    assign_artist("scene", artist_id, "canterbury-scene", source="manual")
    assign_artist("label", artist_id, "virgin-records", source="manual")

    facets = get_artist_facets_by_names(["Hatfield and the North"])
    by_dimension = {
        facet["dimension"]: facet["slug"] for facet in facets["hatfield and the north"]
    }

    assert by_dimension["scene"] == "canterbury-scene"
    assert by_dimension["label"] == "virgin-records"
    assert set(entity_tiles("scene", [by_dimension["scene"]])) == {"canterbury-scene"}
    assert set(entity_tiles("label", [by_dimension["label"]])) == {"virgin-records"}


# ── PostgreSQL: reviewed entities below unreviewed ones ──────────────


def _artist_ids(names: list[str]) -> dict[str, int]:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        return {
            name: session.execute(
                text(
                    "INSERT INTO library_artists (slug, name) "
                    "VALUES (:slug, :name) RETURNING id"
                ),
                {"slug": name.lower().replace(" ", "-"), "name": name},
            ).scalar_one()
            for name in names
        }


def test_a_reviewed_scene_below_many_unreviewed_ones_still_appears(pg_db):
    from crate.db.repositories.entities import assign_artist, create_entity

    loud = [f"Loud {index:02d}" for index in range(17)]
    ids = _artist_ids([*loud, "Quiet One"])
    for index, name in enumerate(loud):
        create_entity(
            "scene",
            {"name": f"Draft Scene {index:02d}", "kind": "collective"},
            source="manual",
        )
        assign_artist("scene", ids[name], f"draft-scene-{index:02d}", source="manual")
    create_entity(
        "scene",
        {"name": "Reviewed Scene", "kind": "collective", "reviewed": True},
        source="manual",
    )
    assign_artist("scene", ids["Quiet One"], "reviewed-scene", source="manual")
    context = _context(top=[*[(name, 100) for name in loud], ("Quiet One", 1)])

    items = home_facet_map.build_facet_map(context, user_id=_create_user())

    assert _slugs(items) == ["scene:reviewed-scene"]


def test_a_catalog_label_without_an_entity_row_is_skipped(pg_db):
    from crate.db.repositories.entities import assign_artist, create_entity
    from crate.db.tx import transaction_scope

    ids = _artist_ids(["Catalog Band", "Warp Band"])
    with transaction_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO library_artist_catalog_facets
                    (artist_id, dimension, slug, name, confidence, label_mbid,
                     active, catalog_version)
                VALUES (:artist_id, 'label', 'ghost-records', 'Ghost Records', 'high',
                        'not-a-known-mbid', TRUE, 'test')
                """
            ),
            {"artist_id": ids["Catalog Band"]},
        )
    create_entity("label", {"name": "Warp", "reviewed": True}, source="manual")
    assign_artist("label", ids["Warp Band"], "warp", source="manual")
    context = _context(top=[("Catalog Band", 50), ("Warp Band", 1)])

    items = home_facet_map.build_facet_map(context, user_id=_create_user())

    assert _slugs(items) == ["label:warp"]


# ── PostgreSQL: rollup ranking and near scenes ───────────────────────


def _create_user(email: str = "facet-map@example.com") -> int:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        return int(
            session.execute(
                text(
                    """
                    INSERT INTO users (email, name, password_hash, created_at, timezone)
                    VALUES (:email, 'Facet map listener', 'test-hash', NOW(), 'UTC')
                    RETURNING id
                    """
                ),
                {"email": email},
            ).scalar_one()
        )


def _rollup(
    user_id: int,
    kind: str,
    entity_id: int,
    window: str,
    plays: int,
    *,
    days_ago: int = 1,
) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                f"""
                INSERT INTO user_{kind}_stats
                    (user_id, stat_window, {kind}_id, play_count, last_played_at)
                VALUES (:user_id, :window, :entity_id, :plays,
                        NOW() - make_interval(days => :days_ago))
                """
            ),
            {
                "user_id": user_id,
                "window": window,
                "entity_id": entity_id,
                "plays": plays,
                "days_ago": days_ago,
            },
        )


def _scene_factory(ids: dict[str, int]):
    from crate.db.repositories.entities import assign_artist, create_entity

    def scene(name: str, members: list[str], *, reviewed: bool = True, **attrs) -> int:
        entity = create_entity(
            "scene",
            {"name": name, "kind": "collective", "reviewed": reviewed, **attrs},
            source="manual",
        )
        for member in members:
            assign_artist("scene", ids[member], entity["slug"], source="manual")
        return entity["id"]

    return scene


def test_rollup_rows_rank_heard_scenes_and_near_ones_follow(pg_db):
    ids = _artist_ids(["Hatfield", "Caravan", "Can", "Neu"])
    user_id = _create_user()
    scene = _scene_factory(ids)

    scene("Progressive", ["Caravan"])
    canterbury = scene("Canterbury", ["Hatfield", "Caravan"], broader="progressive")
    kraut = scene("Krautrock", ["Can"], broader="progressive")
    jazz = scene("Jazz Rock", [])
    scene("Cosmic", ["Can", "Neu"], broader="krautrock")
    scene("Empty Neighbour", ["Neu"], broader="progressive")
    old = scene("Old Favourite", ["Neu"])
    draft = scene("Draft", ["Can"], reviewed=False)
    # Canterbury has the most plays but the oldest last play: ascending plays or
    # recency alone would both put it last.
    _rollup(user_id, "scene", canterbury, "90d", 12, days_ago=5)
    _rollup(user_id, "scene", kraut, "90d", 9, days_ago=1)
    _rollup(user_id, "scene", jazz, "90d", 9, days_ago=3)
    _rollup(user_id, "scene", draft, "90d", 50)
    # Only the 90-day window ranks: an all-time favourite is not a heard tile.
    _rollup(user_id, "scene", old, "all_time", 500)

    items = home_facet_map.build_facet_map(
        _context(followed=["Hatfield"]), user_id=user_id, per_kind=5
    )

    # Most plays first, ties on plays break on the most recent play; the unreviewed
    # rollup row is skipped.
    assert [(item["slug"], item["reason"]) for item in items] == [
        ("canterbury", "heard"),
        ("krautrock", "heard"),
        ("jazz-rock", "heard"),
        # Cosmic shares Can, Progressive shares Caravan; Empty Neighbour shares no
        # heard artist (Neu is never heard), so it is not near.
        ("cosmic", "near"),
        ("progressive", "near"),
    ]


def test_unreviewed_rollup_rows_above_the_cap_do_not_hide_a_reviewed_one(
    pg_db, monkeypatch
):
    ids = _artist_ids(["Loud", "Quiet"])
    user_id = _create_user()
    scene = _scene_factory(ids)
    monkeypatch.setattr(home_facet_map, "_ROLLUP_CANDIDATES", 3)
    for index in range(4):
        draft = scene(f"Draft {index}", ["Loud"], reviewed=False)
        _rollup(user_id, "scene", draft, "90d", 100 - index)
    quiet = scene("Quiet Scene", ["Quiet"])
    _rollup(user_id, "scene", quiet, "90d", 1)

    items = home_facet_map.build_facet_map(
        _context(followed=["Quiet"]), user_id=user_id
    )

    assert _slugs(items) == ["scene:quiet-scene"]
    assert items[0]["reason"] == "heard"


def test_a_kind_with_only_unreviewed_rollup_rows_keeps_the_phase2_ranking(pg_db):
    ids = _artist_ids(["Hatfield", "Can"])
    user_id = _create_user()
    scene = _scene_factory(ids)
    scene("Canterbury", ["Hatfield"])
    draft = scene("Draft", ["Can"], reviewed=False)
    _rollup(user_id, "scene", draft, "90d", 50)

    items = home_facet_map.build_facet_map(
        _context(top=[("Hatfield", 3)]), user_id=user_id
    )

    # No reviewed rollup row: the scene column is ranked from the interest artists.
    assert _slugs(items) == ["scene:canterbury"]


def test_a_90d_rollup_row_that_aged_out_falls_back_to_the_phase2_ranking(pg_db):
    ids = _artist_ids(["Hatfield", "Can"])
    user_id = _create_user()
    scene = _scene_factory(ids)
    scene("Canterbury", ["Hatfield"])
    krautrock = scene("Krautrock", ["Can"])
    # The user stopped playing: the rolling 90d row froze at its last refresh.
    _rollup(user_id, "scene", krautrock, "90d", 40, days_ago=120)

    items = home_facet_map.build_facet_map(
        _context(top=[("Hatfield", 3)]), user_id=user_id
    )

    # Same as a user with no rollup rows: ranked from the interest artists.
    assert _slugs(items) == ["scene:canterbury"]
    assert items[0]["reason"] == "heard"


def test_an_aged_out_row_does_not_outrank_a_recent_one(pg_db):
    ids = _artist_ids(["Hatfield", "Can"])
    user_id = _create_user()
    scene = _scene_factory(ids)
    canterbury = scene("Canterbury", ["Hatfield"])
    krautrock = scene("Krautrock", ["Can"])
    _rollup(user_id, "scene", canterbury, "90d", 2, days_ago=3)
    _rollup(user_id, "scene", krautrock, "90d", 400, days_ago=100)

    items = home_facet_map.build_facet_map(
        _context(followed=["Hatfield"]), user_id=user_id
    )

    assert _slugs(items) == ["scene:canterbury"]


def test_facet_map_tile_response_carries_the_reason():
    from pydantic import ValidationError

    from crate.api.schemas.browse import EntityTileResponse
    from crate.api.schemas.me import FacetMapTileResponse, HomeDiscoveryResponse

    near = FacetMapTileResponse.model_validate(
        _tile("scene", "cosmic") | {"reason": "near"}
    )
    assert near.reason == "near"
    # Tiles from a snapshot built before ``reason`` existed read as heard.
    assert FacetMapTileResponse.model_validate(_tile("label", "warp")).reason == "heard"
    with pytest.raises(ValidationError):
        FacetMapTileResponse.model_validate(_tile("scene", "x") | {"reason": "plays"})
    home = HomeDiscoveryResponse.model_validate(
        {"facet_map": [_tile("scene", "cosmic") | {"reason": "near"}]}
    )
    assert home.model_dump()["facet_map"][0]["reason"] == "near"
    # The shared catalog tile (Explore) never carries a reason.
    assert "reason" not in EntityTileResponse.model_fields
    assert (
        "reason"
        not in EntityTileResponse.model_validate(_tile("scene", "x")).model_dump()
    )
