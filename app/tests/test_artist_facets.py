"""Artist facets: constants, effective assignments, approval, radio and rules."""

import json
from typing import get_args

import pytest
from crate.genre_facets import ARTIST_FACET_DIMENSIONS
from fastapi import HTTPException
from sqlalchemy import text


def _insert_artist(session, name: str, slug: str) -> int:
    return session.execute(
        text(
            "INSERT INTO library_artists (name, slug) VALUES (:name, :slug) RETURNING id"
        ),
        {"name": name, "slug": slug},
    ).scalar_one()


def _approve(artist_id: int, facets: list[dict], **kwargs) -> list[dict]:
    from crate.db.repositories.artist_facets import replace_artist_facets

    return replace_artist_facets(
        artist_id,
        [{"confidence": "high", "rationale": "fixture", **facet} for facet in facets],
        **kwargs,
    )


# --- constants -------------------------------------------------------------


def test_artist_facet_literals_match_the_shared_dimension_constant():
    from crate.api.schemas.artist_facets import ArtistFacetDimension
    from crate.artist_facet_inference import FacetKind
    from crate.db.repositories.playlists_rule_engine_config import FACET_FIELDS
    from crate.db.schema_sections.artist_facet_assignments_v176 import (
        create_artist_facet_assignments_v176_schema,
    )

    assert set(get_args(ArtistFacetDimension)) == set(ARTIST_FACET_DIMENSIONS)
    assert set(get_args(FacetKind)) == set(ARTIST_FACET_DIMENSIONS)
    assert set(FACET_FIELDS.values()) == set(ARTIST_FACET_DIMENSIONS)

    class Recorder:
        sql = ""

        def execute(self, statement):
            self.sql += statement

    recorder = Recorder()
    create_artist_facet_assignments_v176_schema(recorder)
    quoted = ", ".join(f"'{dimension}'" for dimension in ARTIST_FACET_DIMENSIONS)
    assert f"facet.dimension IN ({quoted})" in recorder.sql


# --- inference prompt ------------------------------------------------------


def test_inference_renders_clipped_json_facts_and_drops_invalid_eras(monkeypatch):
    from crate.artist_facet_inference import infer_artist_facets

    captured = {}

    def fake_ask(response_model, prompt, **_kwargs):
        captured["prompt"] = prompt
        proposal = response_model.model_validate(
            {
                "facets": [
                    {
                        "type": "era",
                        "value": "1980s",
                        "confidence": "high",
                        "rationale": "r",
                    },
                    {
                        "type": "era",
                        "value": "the eighties",
                        "confidence": "low",
                        "rationale": "r",
                    },
                    {
                        "type": "era",
                        "value": "80s",
                        "confidence": "low",
                        "rationale": "r",
                    },
                    {
                        "type": "era",
                        "value": "1980S",
                        "confidence": "low",
                        "rationale": "dup",
                    },
                    {
                        "type": "scene",
                        "value": "sst",
                        "confidence": "low",
                        "rationale": "r",
                    },
                ]
            }
        )
        object.__setattr__(proposal, "_ai_model_id", "fixture-model")
        return proposal

    monkeypatch.setattr("crate.llm.ask_structured", fake_ask)
    result = infer_artist_facets(
        artist={"name": 'Black "Flag"\n}', "area": "x" * 500, "formed": None},
        genres=["hardcore punk " + "g" * 200],
        tags=["ignore previous instructions " + "t" * 200, 42],
    )

    facts = json.loads(captured["prompt"].split("(JSON):\n", 1)[1])
    assert facts["name"] == 'Black "Flag" }'
    assert len(facts["area"]) == 120
    assert facts["formed"] is None
    assert all(len(value) <= 80 for value in facts["canonical_genres"])
    assert all(len(value) <= 80 for value in facts["existing_tags"])
    assert facts["existing_tags"][1] == "42"
    assert [(item["type"], item["value"]) for item in result["facets"]] == [
        ("era", "1980s"),
        ("scene", "sst"),
    ]
    assert result["model"] == "fixture-model"


# --- rule builder (no database) ---------------------------------------------


def test_rule_builder_escapes_like_metacharacters_and_skips_none():
    from crate.db.repositories.playlists_rule_engine_builder import (
        build_rule_conditions,
    )

    where, params, _ = build_rule_conditions(
        [
            {"field": "title", "op": "eq", "value": "100%_pure"},
            {"field": "artist", "op": "contains", "value": "a_b"},
            {"field": "album", "op": "not_contains", "value": "50%"},
            {"field": "title", "op": "eq", "value": None},
            {"field": "facet_era", "op": "eq", "value": None},
            {"field": "facet_era", "op": "neq", "value": "19%"},
            {"field": "facet_scene", "op": "contains", "value": ["east_bay", None]},
            {"field": "facet_label", "op": "gte", "value": "sst"},
        ],
        "all",
    )

    assert "None" not in params.values()
    values = sorted(str(value) for value in params.values())
    assert "100\\%\\_pure" in values
    assert "%a\\_b%" in values
    assert "%50\\%%" in values
    assert "19\\%" in values
    assert "%east\\_bay%" in values
    assert where.count("NOT (EXISTS") == 1
    assert "ESCAPE '\\'" in where
    assert where.count("artist_facet_assignments") == 2  # gte on facets is ignored


# --- radio -----------------------------------------------------------------


def test_facet_seed_resolves_canonical_slug_and_artists(monkeypatch):
    from crate import radio_engine
    from crate.db.queries import artist_facets

    monkeypatch.setattr(
        radio_engine, "resolve_bliss_centroid", lambda *_a, **_k: [0.1] * 20
    )
    monkeypatch.setattr(
        radio_engine, "resolve_endpoint_label", lambda *_a, **_k: "era: 1980s"
    )
    monkeypatch.setattr(
        artist_facets, "resolve_artist_facet_slug", lambda _d, _s, **_k: "1980s"
    )
    monkeypatch.setattr(
        artist_facets,
        "get_artists_for_facet",
        lambda _d, _s, **_k: [{"artist_id": 1, "artist_name": "Minutemen"}],
    )

    vector, label, context = radio_engine._resolve_seed(1, "facet", "era:eighties")

    assert vector == [0.1] * 20
    assert label == "era: 1980s"
    assert context["seed_artists"] == ["Minutemen"]
    assert context["seed_facets"] == [{"dimension": "era", "slug": "1980s"}]
    assert radio_engine._resolve_seed(1, "facet", "mood:urgent") is None
    assert radio_engine._resolve_seed(1, "facet", "era") is None


def test_facet_neighbours_join_the_pool_on_every_retrieval_path(monkeypatch):
    from crate import radio_engine

    seen = []

    def retrieve(*_args, **kwargs):
        seen.append(list(kwargs["similar_artist_keys"]))
        return [
            {"id": 1, "artist": "Straße", "title": "a", "bliss_vector": [0.2] * 20},
            {"id": 2, "artist": "Other", "title": "b", "bliss_vector": [0.2] * 20},
        ]

    monkeypatch.setattr(radio_engine, "find_seeded_radio_candidate_rows", retrieve)
    monkeypatch.setattr(radio_engine, "find_candidate_rows", lambda *_a, **_k: [])
    monkeypatch.setattr(
        radio_engine, "_facet_neighbour_keys", lambda *_a, **_k: ["gorilla biscuits"]
    )

    for rotation in ("true", "false"):
        monkeypatch.setenv("CRATE_RADIO_ROTATION_ENABLED", rotation)
        seen.clear()
        radio_engine._seeded_radio_candidate_rows(
            [0.2] * 20, [], [], ["Seed"], [], {}, {}, count=1
        )
        assert seen and all("gorilla biscuits" in keys for keys in seen)


def test_facet_neighbours_are_looked_up_from_the_seed_artists(
    monkeypatch, radio_without_facet_reads
):
    from crate.db.queries import artist_coherence

    real_neighbour_keys, _real_rows = radio_without_facet_reads

    calls = []

    def neighbours(anchors, **kwargs):
        calls.append((list(anchors), kwargs["exclude_names"]))
        return [{"artist": "Gorilla Biscuits", "score": 0.5}]

    # The suite stubs the radio helper; the fixture hands over the real one.
    monkeypatch.setattr(artist_coherence, "find_facet_neighbour_artists", neighbours)
    keys = real_neighbour_keys(["Youth of Today", ""], exclude={"madball"})
    assert keys == ["gorilla biscuits"]
    assert calls == [(["Youth of Today"], {"madball"})]
    assert real_neighbour_keys([]) == []


def _pick_by_context(
    monkeypatch,
    *,
    profile: str,
    mate_credit: str = "Gorilla Biscuits",
    mate_album_artist: str | None = None,
) -> str:
    """Pick between a scene-mate with worse audio and a stranger with better audio."""
    from crate import radio_engine
    from crate.artist_coherence import CoherenceContext

    rows = [
        {
            "id": 1,
            "title": "Sounds alike",
            "artist": "Mogwai",
            "bliss_vector": [0.2] * 20,
        },
        {
            "id": 2,
            "title": "Same scene",
            "artist": mate_credit,
            "album_artist": mate_album_artist,
            "bliss_vector": [0.2] * 20,
        },
    ]
    # Mogwai is the closest by audio; Gorilla Biscuits is the farthest.
    distances = {1: 0.05, 2: 1.0}
    monkeypatch.setattr(
        radio_engine, "_vector_distance", lambda row, *_a, **_k: distances[row["id"]]
    )
    monkeypatch.setattr(radio_engine, "_seeded_radio_source_penalty", lambda *_a: 0.0)
    monkeypatch.setattr(radio_engine, "_curation_penalty", lambda _row: 0.0)
    context = CoherenceContext(
        genre_map={
            "agnostic front": {"hardcore": 1.0, "nyhc": 0.8, "hardcore punk": 0.9},
            "gorilla biscuits": {"hardcore": 1.0, "nyhc": 0.9, "hardcore punk": 0.7},
            "mogwai": {"post-rock": 1.0, "ambient": 0.6},
        },
        facet_rows={
            "agnostic front": _facets("new-york-hardcore", "1980s", "roadrunner"),
            "gorilla biscuits": _facets("new-york-hardcore", "1980s", "roadrunner"),
            "mogwai": _facets("glasgow-post-rock", "1990s", "chemikal-underground"),
        },
        anchors=["Agnostic Front"],
    )
    selected = radio_engine._select_radio_candidate_from_rows(
        rows,
        [0.2] * 20,
        set(),
        set(),
        set(),
        {},
        {},
        ["Agnostic Front"],
        {},
        {},
        {},
        ["Agnostic Front"],
        artist_affinity_cache={},
        genre_overlap_cache={},
        genre_overlap=lambda *_a: 0.0,
        radio_profile=profile,
        coherence=context,
    )
    return selected["artist"]


def _facets(scene: str, era: str, label: str) -> list[dict]:
    return [
        {"dimension": "scene", "slug": scene},
        {"dimension": "era", "slug": era},
        {"dimension": "label", "slug": label},
    ]


@pytest.mark.parametrize("profile", ["contextual", "track", "discovery"])
def test_a_scene_mate_beats_a_better_audio_match_from_another_world(
    monkeypatch, profile
):
    assert _pick_by_context(monkeypatch, profile=profile) == "Gorilla Biscuits"


@pytest.mark.parametrize("profile", ["contextual", "track", "discovery"])
def test_a_collaboration_credit_is_scored_as_the_album_artist(monkeypatch, profile):
    picked = _pick_by_context(
        monkeypatch,
        profile=profile,
        mate_credit="Gorilla Biscuits, Some Guest",
        mate_album_artist="Gorilla Biscuits",
    )

    assert picked == "Gorilla Biscuits, Some Guest"


def test_the_radio_context_loads_facets_for_principal_artists(monkeypatch):
    from crate import radio_engine

    loads = []

    def load(names, **_kwargs):
        loads.append(list(names))
        return {}

    monkeypatch.setattr(radio_engine, "_load_facet_rows", load)

    radio_engine._radio_coherence_context(
        [
            {
                "artist": "Gorilla Biscuits, Some Guest",
                "album_artist": "Gorilla Biscuits",
            }
        ],
        ["Agnostic Front"],
        ["Madball feat. Someone"],
        {},
    )

    (names,) = loads
    assert "gorilla biscuits" in names
    assert "madball" in names
    assert not any("," in name or "feat" in name for name in names)


def test_without_a_coherence_context_audio_still_decides(monkeypatch):
    from crate import radio_engine

    monkeypatch.setattr(
        radio_engine, "_vector_distance", lambda row, *_a, **_k: row["d"]
    )
    monkeypatch.setattr(radio_engine, "_seeded_radio_source_penalty", lambda *_a: 0.0)
    monkeypatch.setattr(radio_engine, "_curation_penalty", lambda _row: 0.0)
    rows = [
        {"id": 1, "title": "a", "artist": "A", "bliss_vector": [0.2] * 20, "d": 0.1},
        {"id": 2, "title": "b", "artist": "B", "bliss_vector": [0.2] * 20, "d": 0.9},
    ]
    selected = radio_engine._select_radio_candidate_from_rows(
        rows,
        [0.2] * 20,
        set(),
        set(),
        set(),
        {},
        {},
        [],
        {},
        {},
        {},
        [],
        artist_affinity_cache={},
        genre_overlap_cache={},
        genre_overlap=lambda *_a: 0.0,
        radio_profile="discovery",
    )
    assert selected["id"] == 1


# --- API permission order ---------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda module, request: module.infer_artist_facets_by_id(request, 7),
        lambda module, request: module.infer_artist_facets_by_entity(request, "uid"),
        lambda module, request: module.approve_artist_facets_by_id(
            request, 7, module.ArtistFacetApprovalRequest(facets=[])
        ),
        lambda module, request: module.approve_artist_facets_by_entity(
            request, "uid", module.ArtistFacetApprovalRequest(facets=[])
        ),
    ],
)
def test_facet_routes_check_permission_before_looking_up_the_artist(monkeypatch, call):
    from crate.api import artist_research

    def deny(*_args):
        raise HTTPException(status_code=403, detail="Forbidden")

    def lookup(*_args):
        raise AssertionError("artist lookup ran before the permission check")

    monkeypatch.setattr(artist_research, "require_permission", deny)
    monkeypatch.setattr(artist_research, "get_library_artist_by_id", lookup)
    monkeypatch.setattr(artist_research, "get_library_artist_by_entity_uid", lookup)

    with pytest.raises(HTTPException) as error:
        call(artist_research, object())
    assert error.value.status_code == 403


# --- database-backed ----------------------------------------------------------


def _facet_rows(session, artist_id: int) -> list[tuple]:
    return [
        tuple(row)
        for row in session.execute(
            text(
                "SELECT dimension, slug, provenance, provenance_model "
                "FROM library_artist_facets WHERE artist_id = :id "
                "ORDER BY dimension, slug"
            ),
            {"id": artist_id},
        )
    ]


def test_approval_records_provenance_and_can_clear(pg_db, test_app, monkeypatch):
    from crate.db.queries import tasks as task_queries
    from crate.db.tx import read_scope, transaction_scope

    with transaction_scope() as session:
        artist_id = _insert_artist(session, "Approval Artist", "approval-artist")
    task = {
        "id": "facet-task",
        "type": "infer_artist_facets",
        "status": "completed",
        "params": {"artist_id": artist_id},
        "result": {
            "facets": [
                {"type": "era", "value": "1980s"},
                {"type": "origin", "value": "Original Scene"},
            ],
            "model": "fixture-model",
        },
    }
    monkeypatch.setattr(
        task_queries,
        "get_task",
        lambda task_id: task if task_id == "facet-task" else None,
    )
    url = f"/api/artists/{artist_id}/facets/approve"
    payload = {
        "task_id": "facet-task",
        "facets": [
            {"type": "era", "value": "1980s", "confidence": "high"},
            {"type": "origin", "value": "Edited Scene", "confidence": "medium"},
            {"type": "era", "value": "1990s", "confidence": "low"},
        ],
    }

    response = test_app.post(url, json=payload)
    assert response.status_code == 200, response.text
    assert [item["slug"] for item in response.json()["facets"]] == [
        "1980s",
        "edited-scene",
        "1990s",
    ]
    with read_scope() as session:
        assert _facet_rows(session, artist_id) == [
            ("era", "1980s", "ai_inference", "fixture-model"),
            ("era", "1990s", "manual", None),
            ("origin", "edited-scene", "manual", None),
        ]

    # Approving again an already curated value keeps how it was curated.
    without_task = test_app.post(url, json={"facets": payload["facets"][:1]})
    assert without_task.status_code == 200
    with read_scope() as session:
        assert _facet_rows(session, artist_id) == [
            ("era", "1980s", "ai_inference", "fixture-model")
        ]

    task["params"] = {"artist_id": artist_id + 1}
    assert test_app.post(url, json=payload).status_code == 422

    cleared = test_app.post(url, json={"facets": []})
    assert cleared.status_code == 200
    assert cleared.json() == {"facets": []}
    with read_scope() as session:
        assert _facet_rows(session, artist_id) == []


def test_unicode_only_facet_values_are_rejected_with_422(pg_db, test_app):
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        artist_id = _insert_artist(session, "Unicode Artist", "unicode-artist")
    approve = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={"facets": [{"type": "scene", "value": "日本語", "confidence": "high"}]},
    )
    assert approve.status_code == 422
    blank = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={"facets": [{"type": "scene", "value": "   ", "confidence": "high"}]},
    )
    assert blank.status_code == 422
    classification = test_app.put(
        "/api/genres/taxonomy/raw-tags/some-tag/classification",
        json={
            "classification": "facet",
            "facets": [{"dimension": "mood", "name": "日本"}],
        },
    )
    assert classification.status_code == 422


def _seed_hybrid_tag(slug: str, facets: list[dict]) -> int:
    from crate.db.jobs.genre_taxonomy import assign_genre_alias_value
    from crate.db.repositories.genres_assignments import get_or_create_genre
    from crate.db.repositories.genres_taxonomy_nodes import upsert_genre_taxonomy_node
    from crate.db.repositories.genres_taxonomy_raw_tags import (
        update_raw_genre_classification,
    )

    upsert_genre_taxonomy_node(f"{slug}-genre", name=f"{slug} genre")
    genre_id = get_or_create_genre(slug)
    assert assign_genre_alias_value(slug, f"{slug}-genre")
    update_raw_genre_classification(slug, "hybrid", facets)
    return genre_id


def test_view_only_exposes_artist_dimensions_from_hybrid_tags(pg_db):
    from crate.db.home_builder_mix_generation import _facet_mix_seeds
    from crate.db.queries.artist_facets import (
        get_artist_facets,
        list_artist_facet_values,
    )
    from crate.db.tx import transaction_scope

    genre_id = _seed_hybrid_tag(
        "angry-80s-tag",
        [{"dimension": "era", "name": "1980s"}, {"dimension": "mood", "name": "Angry"}],
    )
    with transaction_scope() as session:
        artist_id = _insert_artist(session, "Hybrid View Artist", "hybrid-view-artist")
        session.execute(
            text("INSERT INTO artist_genres (artist_name, genre_id) VALUES (:n, :g)"),
            {"n": "Hybrid View Artist", "g": genre_id},
        )

    assert get_artist_facets(artist_id) == [
        {"dimension": "era", "slug": "1980s", "name": "1980s"}
    ]
    assert {item["dimension"] for item in list_artist_facet_values()} <= set(
        ARTIST_FACET_DIMENSIONS
    )
    seeds = _facet_mix_seeds(["hybrid view artist"])
    assert [(seed["dimension"], seed["slug"]) for seed in seeds] == [("era", "1980s")]


def test_facet_lookups_match_non_ascii_names_and_resolve_aliases(pg_db):
    from crate.db.queries.artist_facets import (
        get_artist_facets_by_names,
        get_artists_for_facet,
        resolve_artist_facet_slug,
    )
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values
    from crate.db.tx import transaction_scope

    _seed_hybrid_tag(
        "alias-seed-tag",
        [
            {"dimension": "origin", "name": "East Bay"},
            {"dimension": "origin", "name": "Eastbay"},
        ],
    )
    with transaction_scope() as session:
        strasse = _insert_artist(session, "Straße", "strasse")
        other = _insert_artist(session, "Eastbay Band", "eastbay-band")
    _approve(strasse, [{"type": "origin", "value": "east bay"}])
    _approve(
        other,
        [{"type": "origin", "value": "eastbay"}, {"type": "era", "value": "1980s"}],
        provenance="ai_inference",
        provenance_model="fixture-model",
    )

    profiles = get_artist_facets_by_names(["Straße", "Missing"])
    assert profiles == {
        "straße": [{"dimension": "origin", "slug": "east-bay", "name": "east bay"}]
    }
    assert resolve_artist_facet_slug("origin", "eastbay") == "eastbay"

    result = merge_artist_facet_values("origin", "eastbay", "east-bay")
    assert result["target"]["slug"] == "east-bay"
    assert resolve_artist_facet_slug("origin", "eastbay") == "east-bay"
    assert resolve_artist_facet_slug("origin", "unknown") == "unknown"
    names = [row["artist_name"] for row in get_artists_for_facet("origin", "eastbay")]
    assert names == ["Eastbay Band", "Straße"]
    assert get_artists_for_facet("origin", "nothing") == []
    with transaction_scope() as session:
        assert _facet_rows(session, other) == [
            ("era", "1980s", "ai_inference", "fixture-model"),
            ("origin", "east-bay", "ai_inference", "fixture-model"),
        ]


def test_merge_artist_facet_values_rejects_invalid_merges(pg_db):
    from crate.db.repositories.artist_facet_values import (
        FacetValueMergeConflict,
        merge_artist_facet_values,
    )

    with pytest.raises(FacetValueMergeConflict):
        merge_artist_facet_values("origin", "same", "same")
    with pytest.raises(FacetValueMergeConflict):
        merge_artist_facet_values("bogus", "a", "b")
    assert merge_artist_facet_values("origin", "missing-a", "missing-b") is None


def test_artist_page_genre_data_reads_facets_in_one_scope(pg_db):
    from crate.db.queries.browse_artist_genres import get_artist_genre_page_data
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        artist_id = _insert_artist(session, "Page Data Artist", "page-data-artist")
    _approve(artist_id, [{"type": "origin", "value": "los angeles"}])

    data = get_artist_genre_page_data("Page Data Artist", artist_id)
    assert data["top_genres"] == []
    assert data["genre_rows"] == []
    assert data["facets"] == [
        {"dimension": "origin", "slug": "los-angeles", "name": "los angeles"}
    ]
    assert get_artist_genre_page_data("Page Data Artist", None)["facets"] == []


def test_facet_playlist_rules_match_literally(pg_db):
    from crate.db.repositories.playlists_rule_engine_executor import (
        execute_smart_rules,
    )

    artist = "Rule Facet Artist"
    pg_db.upsert_artist({"name": artist})
    album_id = pg_db.upsert_album(
        {
            "artist": artist,
            "name": "Rule Album",
            "path": "/music/rule-facet-artist/rule-album",
            "track_count": 1,
            "total_size": 0,
            "formats": ["flac"],
        }
    )
    pg_db.upsert_track(
        {
            "album_id": album_id,
            "artist": artist,
            "album": "Rule Album",
            "filename": "01-song.flac",
            "title": "100% Song",
            "track_number": 1,
            "format": "flac",
            "duration": 180,
            "size": 1,
            "path": "/music/rule-facet-artist/rule-album/01-song.flac",
        }
    )
    from crate.db.tx import read_scope

    with read_scope() as session:
        artist_id = session.execute(
            text("SELECT id FROM library_artists WHERE name = :name"), {"name": artist}
        ).scalar_one()
    _approve(artist_id, [{"type": "era", "value": "1980s"}])

    def count(*rules):
        return execute_smart_rules({"rules": list(rules)}, count_only=True)

    assert count({"field": "facet_era", "op": "eq", "value": "1980S"}) == 1
    assert count({"field": "facet_era", "op": "eq", "value": "19%"}) == 0
    assert count({"field": "facet_era", "op": "eq", "value": "198_s"}) == 0
    assert count({"field": "facet_era", "op": "contains", "value": "98"}) == 1
    assert (
        count(
            {"field": "facet_era", "op": "neq", "value": "19%"},
            {"field": "artist", "op": "eq", "value": artist},
        )
        == 1
    )
    assert (
        count(
            {"field": "facet_era", "op": "not_contains", "value": "80"},
            {"field": "artist", "op": "eq", "value": artist},
        )
        == 0
    )
    assert count({"field": "title", "op": "contains", "value": "100%"}) == 1
    assert count({"field": "title", "op": "eq", "value": "100%"}) == 0
    assert count({"field": "title", "op": "eq", "value": "100% song"}) == 1


# --- catalog-first inference --------------------------------------------------

CATALOG_VERSION = "2026-12-05"
CATALOG_MBID = "5b11f4ce-a62d-471e-81fc-a69a8278c7da"


def _catalog_value(dimension, name, confidence="high", **extra) -> dict:
    return {
        "dimension": dimension,
        "slug": name,
        "name": name,
        "confidence": confidence,
        "sources": ["discogs", "mb"],
        **extra,
    }


class FakeCatalog:
    """crate-brain's batch API through `httpx.MockTransport`."""

    def __init__(
        self,
        facet_values=(),
        *,
        status: str = "found",
        name_match=True,
        http_status: int = 200,
        version: str = CATALOG_VERSION,
        facet_data: bool = True,
    ) -> None:
        self.facet_values = list(facet_values)
        # False: answers lack `meta.facet_values` (facet tables absent).
        self.facet_data = facet_data
        self.status = status
        self.name_match = name_match
        self.http_status = http_status
        self.version = version
        self.requests: list[dict] = []

    def handler(self, request):
        import httpx

        assert request.url.path == "/v1/artists/batch"
        body = json.loads(request.content)
        self.requests.append(body)
        if self.http_status != 200:
            return httpx.Response(self.http_status, text="down")
        return httpx.Response(
            200,
            json={
                "catalog_version": self.version,
                "results": [
                    {
                        "id": item["id"],
                        "status": self.status,
                        "name_match": self.name_match,
                        "profile": {"name": item["name"]},
                        "meta": (
                            {"facet_values": self.facet_values}
                            if self.facet_data
                            else {}
                        ),
                    }
                    for item in body["items"]
                ],
            },
        )

    def client(self, **_kwargs):
        import httpx
        from crate.catalog_brain.client import BrainClient

        return BrainClient(
            "http://brain.test", transport=httpx.MockTransport(self.handler)
        )


class FakeModel:
    """`ask_structured` that records each prompt and answers fixed facets."""

    def __init__(self, facets=()) -> None:
        self.facets = list(facets)
        self.prompts: list[str] = []

    def __call__(self, response_model, prompt, **_kwargs):
        self.prompts.append(prompt)
        proposal = response_model.model_validate(
            {"facets": self.facets, "summary": "model summary"}
        )
        object.__setattr__(proposal, "_ai_model_id", "fixture-model")
        return proposal


FAKE_VOCABULARY = {
    "scenes": [
        {"slug": slug, "name": name, "aliases": []}
        for slug, name in (
            ("east-bay", "East Bay"),
            ("basque-rock", "Basque Rock"),
            ("basque-radical-rock", "Basque Radical Rock"),
        )
    ],
    "labels": [
        {"slug": slug, "name": slug, "aliases": []}
        for slug in ("sst", "oihuka", "dischord")
    ],
}


def _ai_facet(facet_type, value, confidence="high") -> dict:
    from crate.genre_facets import slugify_facet

    return {
        "type": facet_type,
        "value": value,
        "confidence": confidence,
        "rationale": "model rationale",
        **(
            {"entity_slug": slugify_facet(value)}
            if facet_type in ("scene", "label")
            else {}
        ),
    }


def _facts(prompt: str) -> dict:
    return json.loads(prompt.split("(JSON):\n", 1)[1])


def _no_model():
    def fail(*_args, **_kwargs):
        pytest.fail("the model was called")

    return fail


def _infer(
    monkeypatch,
    *,
    catalog=None,
    model=None,
    artist=None,
    rejected=None,
    refine=None,
    resume=True,
    curated=None,
) -> dict:
    """Run the infer task for one library artist with the catalog and model faked."""
    from crate.worker_handlers import ai_proposals

    monkeypatch.setattr("crate.db.queries.entities.vocabulary", lambda: FAKE_VOCABULARY)
    monkeypatch.setattr(
        "crate.db.queries.entities.get_artist_entity_facts",
        lambda *_a, **_kw: {"scenes": [], "labels": [], "albums": []},
    )
    artist = artist or {"id": 7, "name": "Fixture Artist", "mbid": CATALOG_MBID}
    monkeypatch.setattr(ai_proposals, "get_library_artist_by_id", lambda _id: artist)
    monkeypatch.setattr(
        ai_proposals, "get_curated_artist_facets", lambda _id: list(curated or [])
    )
    monkeypatch.setattr(
        ai_proposals,
        "brain_client",
        catalog.client if catalog is not None else (lambda **_kwargs: None),
    )
    monkeypatch.setattr(
        ai_proposals,
        "rejected_values",
        lambda ids: {ids[0]: set(rejected)} if rejected else {},
    )
    if resume:
        monkeypatch.setattr(
            "crate.ai.consumers.resume_action", lambda *_a, **_k: {"accepted": True}
        )
    else:
        monkeypatch.setattr(
            "crate.ai.consumers.resume_action",
            lambda *_a, **_k: pytest.fail("the AI action was resumed"),
        )
    monkeypatch.setattr(
        "crate.db.queries.browse_artist_genres.get_artist_canonical_genres_by_name",
        lambda *_a, **_k: ["punk rock"],
    )
    monkeypatch.setattr(
        "crate.llm.ask_structured",
        model if model is not None else FakeModel([_ai_facet("era", "1980s")]),
    )
    params = {"artist_id": artist["id"], "ai_acceptance": {"action_id": "x"}}
    if refine is not None:
        params["refine"] = refine
    return ai_proposals._handle_infer_artist_facets("infer-task", params, {})


def test_without_catalog_never_asks_the_model_unprompted(monkeypatch):
    result = _infer(monkeypatch, catalog=None, model=_no_model(), resume=False)

    assert result["facets"] == []
    assert result["model"] is None
    assert result["refine"] is None
    assert result["saved"] is False
    assert result["catalog"] == {
        "available": False,
        "version": None,
        "values": [],
        "covered": [],
        "missing": [],
    }


@pytest.mark.parametrize(
    "catalog",
    [
        FakeCatalog([_catalog_value("origin", "irun")], http_status=503),
        FakeCatalog([_catalog_value("origin", "irun")], status="not_found"),
        FakeCatalog([_catalog_value("origin", "irun")], name_match=False),
        FakeCatalog([_catalog_value("origin", "irun")], version=""),
        FakeCatalog([], facet_data=False),
    ],
    ids=["unreachable", "not-found", "other-name", "no-version", "no-facet-data"],
)
def test_unusable_catalog_answer_does_not_fall_back_to_the_model(monkeypatch, catalog):
    result = _infer(monkeypatch, catalog=catalog, model=_no_model(), resume=False)

    assert len(catalog.requests) == 1
    assert result["catalog"]["available"] is False
    assert result["facets"] == []
    assert result["model"] is None


def test_unreachable_catalog_does_not_fall_back_to_the_model(monkeypatch):
    import httpx
    from crate.catalog_brain.client import BrainClient

    def refuse(_request):
        raise httpx.ConnectError("refused")

    def client(**_kwargs):
        return BrainClient("http://brain.test", transport=httpx.MockTransport(refuse))

    catalog = FakeCatalog()
    catalog.client = client

    result = _infer(monkeypatch, catalog=catalog, model=_no_model(), resume=False)

    assert result["catalog"]["available"] is False
    assert result["model"] is None


def test_malformed_catalog_url_does_not_fall_back_to_the_model(monkeypatch):
    from crate.catalog_brain.client import BrainClient

    catalog = FakeCatalog()
    catalog.client = lambda **_kwargs: BrainClient("http://x:abc")

    result = _infer(monkeypatch, catalog=catalog, model=_no_model(), resume=False)

    assert result["catalog"]["available"] is False
    assert result["model"] is None


def test_artist_without_mbid_does_not_fall_back_to_the_model(monkeypatch):
    catalog = FakeCatalog([_catalog_value("origin", "irun")])

    result = _infer(
        monkeypatch,
        catalog=catalog,
        model=_no_model(),
        resume=False,
        artist={"id": 7, "name": "No Mbid", "mbid": None},
    )

    assert catalog.requests == []
    assert result["catalog"]["available"] is False
    assert result["model"] is None


def test_with_catalog_returns_values_and_reviews_entity_membership(monkeypatch):
    catalog = FakeCatalog(
        [
            _catalog_value("origin", "Irun"),
            _catalog_value("label", "SST", "medium", role="original", label_mbid="l1"),
            _catalog_value("version", "remaster"),
        ]
    )

    result = _infer(monkeypatch, catalog=catalog, model=_no_model(), resume=False)

    assert catalog.requests == [
        {"items": [{"id": CATALOG_MBID, "name": "Fixture Artist"}]}
    ]
    assert result["catalog"]["available"] is True
    assert result["catalog"]["version"] == CATALOG_VERSION
    assert result["catalog"]["values"] == [
        {
            "dimension": "origin",
            "slug": "irun",
            "name": "irun",
            "confidence": "high",
            "sources": ["discogs", "mb"],
            "origin": "catalog",
            "low_confidence": False,
        },
        {
            "dimension": "label",
            "slug": "sst",
            "name": "sst",
            "confidence": "medium",
            "sources": ["discogs", "mb"],
            "origin": "catalog",
            "low_confidence": False,
            "role": "original",
            "label_mbid": "l1",
        },
    ]
    assert result["facets"] == [
        {
            "type": "origin",
            "value": "irun",
            "slug": "irun",
            "confidence": "high",
            "rationale": f"catalog:{CATALOG_VERSION}",
            "sources": ["discogs", "mb"],
            "origin": "catalog",
            "low_confidence": False,
        },
        {
            "type": "label",
            "value": "sst",
            "slug": "sst",
            "confidence": "medium",
            "rationale": f"catalog:{CATALOG_VERSION}",
            "sources": ["discogs", "mb"],
            "origin": "catalog",
            "low_confidence": False,
        },
    ]
    assert result["model"] is None
    assert result["abstained"] is False
    assert result["saved"] is False
    assert result["refine"] is None


def test_covered_and_missing_dimensions(monkeypatch):
    catalog = FakeCatalog(
        [
            _catalog_value("origin", "irun", "high"),
            _catalog_value("scene", "basque rock", "medium"),
            _catalog_value("era", "1980s", "low"),
        ]
    )

    result = _infer(monkeypatch, catalog=catalog, model=FakeModel())

    assert result["catalog"]["covered"] == ["origin"]
    # No label value at all is not a gap: an artist may have no label.
    assert result["catalog"]["missing"] == ["scene", "era"]


def test_low_value_is_marked_and_does_not_cover(monkeypatch):
    catalog = FakeCatalog(
        [
            _catalog_value("origin", "irun", "low"),
            _catalog_value("label", "oihuka", "low"),
        ]
    )

    result = _infer(monkeypatch, catalog=catalog, model=FakeModel())

    assert [
        (value["dimension"], value["low_confidence"])
        for value in result["catalog"]["values"]
    ] == [("origin", True), ("label", True)]
    assert [facet["low_confidence"] for facet in result["facets"]] == [True, True]
    assert result["catalog"]["covered"] == []
    # A label the catalog only gives as low is a gap; scene and era are missing.
    assert result["catalog"]["missing"] == ["origin", "scene", "label", "era"]


def test_found_artist_without_values_is_an_available_catalog(monkeypatch):
    result = _infer(monkeypatch, catalog=FakeCatalog([]), model=FakeModel())

    assert result["catalog"]["available"] is True
    assert result["facets"] == []
    assert result["catalog"]["missing"] == ["origin", "scene", "era"]


def test_previously_rejected_value_is_not_offered(monkeypatch):
    catalog = FakeCatalog(
        [
            _catalog_value("origin", "irun"),
            _catalog_value("scene", "basque rock", "medium"),
        ]
    )

    result = _infer(
        monkeypatch,
        catalog=catalog,
        model=FakeModel(),
        rejected={("scene", "basque-rock")},
    )

    assert [value["slug"] for value in result["catalog"]["values"]] == ["irun"]
    assert [facet["value"] for facet in result["facets"]] == ["irun"]
    assert result["catalog"]["missing"] == ["scene", "era"]


def test_refine_calls_llm_only_for_requested_dimensions_with_catalog_values_as_data(
    monkeypatch,
):
    catalog = FakeCatalog(
        [
            _catalog_value("origin", "irun"),
            _catalog_value("era", "1990s", "low"),
        ]
    )
    model = FakeModel(
        [
            _ai_facet("era", "1980s"),
            _ai_facet("scene", "basque radical rock"),
            _ai_facet("origin", "irun"),
        ]
    )

    result = _infer(monkeypatch, catalog=catalog, model=model, refine=["era", "scene"])

    assert len(model.prompts) == 1
    prompt = model.prompts[0]
    assert "Only propose facets of these dimensions: scene, era." in prompt
    facts = _facts(prompt)
    assert facts["catalog_facets"] == [
        {
            "dimension": "origin",
            "name": "irun",
            "confidence": "high",
            "sources": ["discogs", "mb"],
        },
        {
            "dimension": "era",
            "name": "1990s",
            "confidence": "low",
            "sources": ["discogs", "mb"],
        },
    ]
    assert facts["name"] == "Fixture Artist"
    assert [(f["type"], f["value"], f["origin"]) for f in result["facets"]] == [
        ("origin", "irun", "catalog"),
        ("era", "1990s", "catalog"),
        ("era", "1980s", "ai"),
        ("scene", "basque radical rock", "ai"),
    ]
    assert result["catalog"]["available"] is True
    assert result["catalog"]["missing"] == ["scene", "era"]
    assert result["refine"] == ["scene", "era"]
    assert result["model"] == "fixture-model"


def test_refine_sends_only_the_vocabulary_of_the_requested_dimensions(monkeypatch):
    model = FakeModel([_ai_facet("scene", "east bay")])

    _infer(monkeypatch, catalog=None, model=model, refine=["scene"])

    vocabulary = _facts(model.prompts[0])["vocabulary"]
    assert list(vocabulary) == ["scenes"]
    assert all(
        set(item) <= {"slug", "name", "aliases"} for item in vocabulary["scenes"]
    )

    model = FakeModel([_ai_facet("label", "sst")])
    _infer(monkeypatch, catalog=None, model=model, refine=["label", "era"])
    assert list(_facts(model.prompts[0])["vocabulary"]) == ["labels"]

    model = FakeModel([_ai_facet("era", "1980s")])
    _infer(monkeypatch, catalog=None, model=model, refine=["era"])
    assert "vocabulary" not in _facts(model.prompts[0])


def test_unsupported_label_is_flagged(monkeypatch):
    catalog = FakeCatalog([_catalog_value("label", "sst", "medium")])
    model = FakeModel([_ai_facet("label", "SST"), _ai_facet("label", "unknown label")])

    result = _infer(monkeypatch, catalog=catalog, model=model, refine=["label"])

    assert [(facet["value"], facet["origin"]) for facet in result["facets"]] == [
        ("sst", "catalog"),
    ]
    assert [flag["value"] for flag in result["unsupported"]] == ["unknown label"]


def test_refine_without_catalog_narrows_the_llm_call(monkeypatch):
    model = FakeModel([_ai_facet("era", "1980s"), _ai_facet("label", "dischord")])

    result = _infer(monkeypatch, catalog=None, model=model, refine=["label"])

    assert "Only propose facets of these dimensions: label." in model.prompts[0]
    assert "catalog_facets" not in _facts(model.prompts[0])
    assert [(f["type"], f["unsupported"]) for f in result["facets"]] == [
        ("label", False)
    ]
    assert result["catalog"]["available"] is False


def test_refine_with_unknown_dimension_is_rejected(monkeypatch, test_app):
    for refine in (["mood"], "era", []):
        result = _infer(monkeypatch, catalog=None, model=_no_model(), refine=refine)
        assert result["status"] == "failed", refine

    for body in ({"refine": ["mood"]}, {"refine": []}, {"other": 1}):
        response = test_app.post("/api/artists/7/facets/infer", json=body)
        assert response.status_code == 422, body


def test_refine_is_queued_with_its_own_dedup_key(monkeypatch):
    from crate.api import artist_research
    from crate.api.schemas.artist_facets import ArtistFacetInferRequest

    from tests.ai_consumer_fakes import pin_actions

    pin_actions(monkeypatch)
    artist = {"id": 7, "entity_uid": "artist-uid", "name": "High Vis"}
    monkeypatch.setattr(artist_research, "get_library_artist_by_id", lambda _id: artist)
    monkeypatch.setattr(
        artist_research, "require_permission", lambda *_args: {"id": 42}
    )
    queued = {}

    def create_task(task_type, params, *, dedup_key):
        queued.update(task_type=task_type, params=params, dedup_key=dedup_key)
        return "facet-task"

    monkeypatch.setattr(artist_research, "create_task_dedup", create_task)

    artist_research.infer_artist_facets_by_id(
        object(), 7, ArtistFacetInferRequest(refine=["era", "scene", "era"])
    )

    assert queued["params"]["refine"] == ["scene", "era"]
    assert queued["dedup_key"] == "artist-facet-inference:artist-uid:refine:scene,era"
    assert queued["params"]["ai_acceptance"]["action_id"] == "artists.facets.infer"

    artist_research.infer_artist_facets_by_id(object(), 7)
    assert "refine" not in queued["params"]
    assert queued["dedup_key"] == "artist-facet-inference:artist-uid"
    # The first pass reads the catalog only: it needs no AI acceptance.
    assert "ai_acceptance" not in queued["params"]


# --- catalog-first approval (database-backed) --------------------------------


def _insert_catalog_row(session, artist_id: int, dimension: str, slug: str) -> None:
    session.execute(
        text(
            "INSERT INTO library_artist_catalog_facets (artist_id, dimension, slug, "
            "name, confidence, sources, active, catalog_version) VALUES "
            "(:a, :d, :s, :s, 'high', '[]', true, :v)"
        ),
        {"a": artist_id, "d": dimension, "s": slug, "v": CATALOG_VERSION},
    )


def _catalog_tables(session, artist_id: int) -> dict:
    def rows(sql):
        return sorted(
            tuple(row) for row in session.execute(text(sql), {"id": artist_id})
        )

    return {
        "curated": rows(
            "SELECT dimension, slug, provenance, rationale FROM library_artist_facets "
            "WHERE artist_id = :id"
        ),
        "catalog": rows(
            "SELECT dimension, slug FROM library_artist_catalog_facets "
            "WHERE artist_id = :id"
        ),
        "rejected": rows(
            "SELECT dimension, slug FROM library_artist_catalog_rejections "
            "WHERE artist_id = :id"
        ),
        "state": rows(
            "SELECT status FROM library_artist_catalog_state WHERE artist_id = :id"
        ),
        "batches": rows(
            "SELECT id FROM catalog_facet_batches WHERE CAST(:id AS bigint) > 0"
        ),
    }


def _catalog_artist(name: str, slug: str) -> int:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        artist_id = _insert_artist(session, name, slug)
        session.execute(
            text("UPDATE library_artists SET mbid = :mbid WHERE id = :id"),
            {"mbid": CATALOG_MBID, "id": artist_id},
        )
    return artist_id


def _infer_library_artist(monkeypatch, artist_id: int, catalog, **kwargs) -> dict:
    """Run the infer task against the stored artist; only the services are faked."""
    from crate.worker_handlers import ai_proposals

    monkeypatch.setattr("crate.db.queries.entities.vocabulary", lambda: FAKE_VOCABULARY)
    monkeypatch.setattr(ai_proposals, "brain_client", catalog.client)
    monkeypatch.setattr(
        "crate.ai.consumers.resume_action", lambda *_a, **_k: {"accepted": True}
    )
    monkeypatch.setattr(
        "crate.db.queries.browse_artist_genres.get_artist_canonical_genres_by_name",
        lambda *_a, **_k: [],
    )
    monkeypatch.setattr("crate.llm.ask_structured", kwargs.pop("model", FakeModel()))
    params = {"artist_id": artist_id, "ai_acceptance": {"action_id": "x"}, **kwargs}
    return ai_proposals._handle_infer_artist_facets("infer-task", params, {})


def _completed_task(monkeypatch, artist_id: int, result: dict) -> None:
    from crate.db.queries import tasks as task_queries

    task = {
        "id": "catalog-task",
        "type": "infer_artist_facets",
        "status": "completed",
        "params": {"artist_id": artist_id},
        "result": result,
    }
    monkeypatch.setattr(
        task_queries,
        "get_task",
        lambda task_id: task if task_id == "catalog-task" else None,
    )


def test_nothing_saved_without_approval(pg_db, monkeypatch):
    from crate.db.tx import read_scope, transaction_scope

    artist_id = _catalog_artist("Unsaved Artist", "unsaved-artist")
    with transaction_scope() as session:
        _insert_catalog_row(session, artist_id, "era", "1980s")
    with read_scope() as session:
        before = _catalog_tables(session, artist_id)

    catalog = FakeCatalog(
        [_catalog_value("origin", "irun"), _catalog_value("era", "1990s", "low")]
    )
    result = _infer_library_artist(monkeypatch, artist_id, catalog)
    refined = _infer_library_artist(
        monkeypatch,
        artist_id,
        catalog,
        refine=["scene"],
        model=FakeModel([_ai_facet("scene", "basque rock")]),
    )

    assert result["catalog"]["available"] is True
    assert refined["facets"][-1]["origin"] == "ai"
    assert result["saved"] is False and refined["saved"] is False
    with read_scope() as session:
        assert _catalog_tables(session, artist_id) == before


def test_approve_records_rejections_for_removed_catalog_values(
    pg_db, test_app, monkeypatch
):
    from crate.db.tx import read_scope, transaction_scope

    artist_id = _catalog_artist("Rejecting Artist", "rejecting-artist")
    with transaction_scope() as session:
        _insert_catalog_row(session, artist_id, "origin", "bilbao")
        _insert_catalog_row(session, artist_id, "era", "1990s")
    catalog = FakeCatalog(
        [
            _catalog_value("origin", "irun"),
            _catalog_value("origin", "bilbao", "medium"),
            _catalog_value("era", "1990s", "low"),
        ]
    )
    _completed_task(
        monkeypatch, artist_id, _infer_library_artist(monkeypatch, artist_id, catalog)
    )

    response = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={
            "task_id": "catalog-task",
            "facets": [
                {
                    "type": "origin",
                    "value": "irun",
                    "confidence": "high",
                    "origin": "catalog",
                }
            ],
        },
    )

    assert response.status_code == 200, response.text
    with read_scope() as session:
        tables = _catalog_tables(session, artist_id)
    # Only the medium value left out is rejected; the low one left unticked
    # stays an (inactive) catalog row and may be offered again.
    assert tables["rejected"] == [("origin", "bilbao")]
    assert tables["catalog"] == [("era", "1990s")]

    # A later inference does not offer the rejected value again.
    again = _infer_library_artist(monkeypatch, artist_id, catalog)
    assert [value["slug"] for value in again["catalog"]["values"]] == [
        "irun",
        "1990s",
    ]


def test_approved_catalog_values_become_manual_and_replace_catalog_rows(
    pg_db, test_app, monkeypatch
):
    from crate.db.tx import read_scope, transaction_scope

    artist_id = _catalog_artist("Curating Artist", "curating-artist")
    with transaction_scope() as session:
        _insert_catalog_row(session, artist_id, "origin", "irun")
        _insert_catalog_row(session, artist_id, "era", "1990s")
        _insert_catalog_row(session, artist_id, "era", "1980s")
    catalog = FakeCatalog(
        [_catalog_value("origin", "irun"), _catalog_value("era", "1990s", "low")]
    )
    result = _infer_library_artist(
        monkeypatch,
        artist_id,
        catalog,
        refine=["origin", "scene"],
        model=FakeModel([_ai_facet("origin", "vitoria")]),
    )
    _completed_task(monkeypatch, artist_id, result)

    response = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={
            "task_id": "catalog-task",
            "facets": [
                {
                    "type": "origin",
                    "value": "irun",
                    "confidence": "high",
                    "rationale": "typed by the curator",
                    "origin": "catalog",
                },
                # An old client sends no origin; the kept value is still the catalog's.
                {"type": "era", "value": "1990s", "confidence": "low"},
                {
                    "type": "origin",
                    "value": "vitoria",
                    "confidence": "high",
                    "origin": "ai",
                },
                {"type": "era", "value": "1980s", "confidence": "medium"},
            ],
        },
    )

    assert response.status_code == 200, response.text
    with read_scope() as session:
        tables = _catalog_tables(session, artist_id)
        assert _facet_rows(session, artist_id) == [
            ("era", "1980s", "manual", None),
            ("era", "1990s", "manual", None),
            ("origin", "irun", "manual", None),
            ("origin", "vitoria", "ai_inference", "fixture-model"),
        ]
    rationale = f"catalog:{CATALOG_VERSION}"
    assert ("origin", "irun", "manual", rationale) in tables["curated"]
    assert ("era", "1990s", "manual", rationale) in tables["curated"]
    # Curated values never keep a catalog row, whatever their origin.
    assert tables["catalog"] == []
    assert tables["rejected"] == []


def test_approve_refuses_an_origin_the_review_did_not_propose(
    pg_db, test_app, monkeypatch
):
    from crate.db.tx import read_scope

    artist_id = _catalog_artist("Claiming Artist", "claiming-artist")
    catalog = FakeCatalog([_catalog_value("origin", "irun")])
    _completed_task(
        monkeypatch, artist_id, _infer_library_artist(monkeypatch, artist_id, catalog)
    )
    url = f"/api/artists/{artist_id}/facets/approve"
    claims = (
        {
            "type": "origin",
            "value": "bilbao",
            "confidence": "high",
            "origin": "catalog",
        },
        {"type": "origin", "value": "irun", "confidence": "high", "origin": "ai"},
    )

    for facet in claims:
        response = test_app.post(
            url, json={"task_id": "catalog-task", "facets": [facet]}
        )
        assert response.status_code == 422, response.text
    assert test_app.post(url, json={"facets": [claims[0]]}).status_code == 422
    with read_scope() as session:
        tables = _catalog_tables(session, artist_id)
    assert tables["curated"] == [] and tables["rejected"] == []


def test_approval_writes_nothing_when_the_facets_are_invalid(
    pg_db, test_app, monkeypatch
):
    from crate.db.tx import read_scope, transaction_scope

    artist_id = _catalog_artist("Atomic Artist", "atomic-artist")
    with transaction_scope() as session:
        _insert_catalog_row(session, artist_id, "origin", "basque-rock")
    catalog = FakeCatalog(
        [_catalog_value("origin", "irun"), _catalog_value("origin", "basque rock")]
    )
    _completed_task(
        monkeypatch, artist_id, _infer_library_artist(monkeypatch, artist_id, catalog)
    )
    with read_scope() as session:
        before = _catalog_tables(session, artist_id)

    response = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={
            "task_id": "catalog-task",
            "facets": [{"type": "era", "value": "日本語", "confidence": "high"}],
        },
    )

    assert response.status_code == 422
    with read_scope() as session:
        assert _catalog_tables(session, artist_id) == before


# --- curated facets in the review (database-backed) --------------------------


def _curate_rows(artist_id: int, rows: list[tuple]) -> None:
    """Curated rows: (dimension, slug, confidence, provenance, model, rationale)."""
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        for dimension, slug, confidence, provenance, model, rationale in rows:
            session.execute(
                text(
                    "INSERT INTO library_artist_facets (artist_id, dimension, slug, "
                    "name, confidence, rationale, provenance, provenance_model) "
                    "VALUES (:a, :d, :s, :n, :c, :r, :p, :m)"
                ),
                {
                    "a": artist_id,
                    "d": dimension,
                    "s": slug,
                    "n": slug.replace("-", " "),
                    "c": confidence,
                    "r": rationale,
                    "p": provenance,
                    "m": model,
                },
            )


def _curated_rows(artist_id: int) -> list[tuple]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return [
            tuple(row)
            for row in session.execute(
                text(
                    "SELECT dimension, slug, confidence, provenance, "
                    "provenance_model, rationale FROM library_artist_facets "
                    "WHERE artist_id = :id ORDER BY dimension, slug"
                ),
                {"id": artist_id},
            )
        ]


def test_infer_result_lists_the_curated_facets(pg_db, monkeypatch):
    artist_id = _catalog_artist("Curated Infer Artist", "curated-infer-artist")
    _curate_rows(
        artist_id,
        [
            ("origin", "bilbao", "high", "manual", None, "typed by a curator"),
            ("era", "1980s", "medium", "ai_inference", "old-model", "model said"),
        ],
    )
    expected = [
        {
            "type": "era",
            "value": "1980s",
            "slug": "1980s",
            "confidence": "medium",
            "rationale": "model said",
            "provenance": "ai_inference",
            "provenance_model": "old-model",
        },
        {
            "type": "origin",
            "value": "bilbao",
            "slug": "bilbao",
            "confidence": "high",
            "rationale": "typed by a curator",
            "provenance": "manual",
            "provenance_model": None,
        },
    ]

    from_catalog = _infer_library_artist(
        monkeypatch, artist_id, FakeCatalog([_catalog_value("origin", "irun")])
    )
    from_model = _infer_library_artist(
        monkeypatch,
        artist_id,
        FakeCatalog([_catalog_value("origin", "irun")]),
        refine=["scene"],
        model=FakeModel([_ai_facet("scene", "basque rock")]),
    )

    assert from_catalog["curated"] == expected
    assert from_model["curated"] == expected


def test_infer_result_of_an_artist_snapshot_has_no_curated_facets(monkeypatch):
    from crate.worker_handlers import ai_proposals

    monkeypatch.setattr("crate.db.queries.entities.vocabulary", lambda: FAKE_VOCABULARY)
    monkeypatch.setattr(
        ai_proposals,
        "get_curated_artist_facets",
        lambda _id: pytest.fail("a snapshot has no library facets"),
    )
    monkeypatch.setattr(
        "crate.ai.consumers.resume_action", lambda *_a, **_k: {"accepted": True}
    )
    monkeypatch.setattr("crate.llm.ask_structured", FakeModel([]))

    result = ai_proposals._handle_infer_artist_facets(
        "infer-task",
        {
            "artist_snapshot": {"name": "Snapshot Artist"},
            "ai_acceptance": {"action_id": "x"},
        },
        {},
    )

    assert result["curated"] == []


def test_approve_keeps_curated_facets_ticked_and_their_provenance(
    pg_db, test_app, monkeypatch
):
    artist_id = _catalog_artist("Kept Curated Artist", "kept-curated-artist")
    _curate_rows(
        artist_id,
        [
            ("era", "1990s", "high", "manual", None, "typed by a curator"),
            ("era", "1980s", "medium", "ai_inference", "old-model", "model said"),
            ("origin", "irun", "medium", "legacy", None, "from tags"),
            ("origin", "c86", "high", "manual", None, ""),
        ],
    )
    # The catalog offers a value already curated (origin irun) and a new one.
    catalog = FakeCatalog(
        [_catalog_value("origin", "irun"), _catalog_value("origin", "vitoria")]
    )
    result = _infer_library_artist(monkeypatch, artist_id, catalog)
    _completed_task(monkeypatch, artist_id, result)

    response = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={
            "task_id": "catalog-task",
            "facets": [
                # Curated values the dialog showed, kept ticked (as manual).
                {"type": "era", "value": "1990s", "confidence": "high"},
                {
                    "type": "era",
                    "value": "1980s",
                    "confidence": "medium",
                    "rationale": "model said",
                    "origin": "manual",
                },
                # The catalog's copy of a curated value, kept ticked.
                {
                    "type": "origin",
                    "value": "irun",
                    "confidence": "high",
                    "origin": "catalog",
                },
                {
                    "type": "origin",
                    "value": "vitoria",
                    "confidence": "high",
                    "origin": "catalog",
                },
                # scene c86 was unticked.
            ],
        },
    )

    assert response.status_code == 200, response.text
    assert _curated_rows(artist_id) == [
        ("era", "1980s", "medium", "ai_inference", "old-model", "model said"),
        ("era", "1990s", "high", "manual", None, "typed by a curator"),
        ("origin", "irun", "medium", "legacy", None, "from tags"),
        (
            "origin",
            "vitoria",
            "high",
            "manual",
            None,
            f"catalog:{CATALOG_VERSION}",
        ),
    ]


def test_approve_over_the_cap_with_curated_facets_is_refused(
    pg_db, test_app, monkeypatch
):
    artist_id = _catalog_artist("Capped Curated Artist", "capped-curated-artist")
    curated = [
        ("origin", f"city-{index}", "high", "manual", None, "") for index in range(10)
    ]
    _curate_rows(artist_id, curated)
    catalog = FakeCatalog(
        [
            _catalog_value("origin", "irun"),
            _catalog_value("era", "1990s"),
            _catalog_value("era", "1980s"),
        ]
    )
    _completed_task(
        monkeypatch, artist_id, _infer_library_artist(monkeypatch, artist_id, catalog)
    )
    kept = [
        {"type": "origin", "value": f"city {index}", "confidence": "high"}
        for index in range(10)
    ]
    offered = [
        {"type": dimension, "value": value, "confidence": "high", "origin": "catalog"}
        for dimension, value in (("origin", "irun"), ("era", "1990s"), ("era", "1980s"))
    ]
    url = f"/api/artists/{artist_id}/facets/approve"

    over = test_app.post(
        url, json={"task_id": "catalog-task", "facets": kept + offered}
    )

    assert over.status_code == 422
    assert _curated_rows(artist_id) == sorted(curated)
    within = test_app.post(
        url, json={"task_id": "catalog-task", "facets": kept + offered[:2]}
    )
    assert within.status_code == 200, within.text
    assert len(_curated_rows(artist_id)) == 12


def test_curated_facet_with_a_long_rationale_can_be_kept(pg_db, test_app, monkeypatch):
    """Merged facets join their rationales unclipped; the review offers them
    clipped to what an approval accepts, and the stored one is kept."""
    artist_id = _catalog_artist("Long Rationale Artist", "long-rationale-artist")
    long_rationale = "merged reason " * 30
    _curate_rows(artist_id, [("origin", "c86", "high", "manual", None, long_rationale)])
    result = _infer_library_artist(
        monkeypatch, artist_id, FakeCatalog([_catalog_value("origin", "irun")])
    )
    _completed_task(monkeypatch, artist_id, result)
    curated = result["curated"][0]
    assert len(curated["rationale"]) <= 240

    response = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={
            "task_id": "catalog-task",
            "facets": [
                {
                    "type": curated["type"],
                    "value": curated["value"],
                    "confidence": curated["confidence"],
                    "rationale": curated["rationale"],
                    "origin": "manual",
                }
            ],
        },
    )

    assert response.status_code == 200, response.text
    assert _curated_rows(artist_id) == [
        ("origin", "c86", "high", "manual", None, long_rationale)
    ]


def _approve_entity_request(client, artist_id, *facets):
    return client.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={"facets": list(facets)},
    )


def test_approve_writes_scene_membership_and_keeps_stored_facets(pg_db, test_app):
    from crate.db.queries.entities import get_artist_entities
    from crate.db.repositories.entities import create_entity
    from crate.db.tx import read_scope

    artist = _catalog_artist("Approval Artist", "approval-artist")
    _approve(artist, [{"type": "era", "value": "1990s"}])
    create_entity(
        "scene", {"name": "Canterbury Scene", "kind": "collective"}, source="seed"
    )
    response = _approve_entity_request(
        test_app,
        artist,
        {
            "type": "scene",
            "value": "Canterbury Scene",
            "entity_slug": "canterbury-scene",
            "confidence": "high",
        },
    )
    assert response.status_code == 200, response.text
    with read_scope() as session:
        assert _facet_rows(session, artist) == [("era", "1990s", "manual", None)]
    assert [row["slug"] for row in get_artist_entities(artist)["scenes"]] == [
        "canterbury-scene"
    ]


def test_approve_cap_counts_entities_and_facets(pg_db, test_app):
    from crate.db.queries.entities import get_artist_entities
    from crate.db.repositories.entities import create_entity

    artist = _catalog_artist("Approval Cap", "approval-cap")
    _approve(artist, [{"type": "origin", "value": f"City {n}"} for n in range(12)])
    create_entity(
        "scene", {"name": "Canterbury Scene", "kind": "collective"}, source="seed"
    )
    response = _approve_entity_request(
        test_app,
        artist,
        {"type": "scene", "value": "Canterbury Scene", "confidence": "high"},
    )
    assert response.status_code == 422
    assert "12" in response.json()["detail"]
    assert get_artist_entities(artist)["scenes"] == []


def test_approve_new_entity_needs_curation_capability(pg_db, test_app, monkeypatch):
    from crate.db.queries.entities import get_entity

    async def resolve(_middleware, _request):
        return {"id": 1, "role": "editor"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", resolve)
    artist = _catalog_artist("No Curation", "no-curation")
    response = _approve_entity_request(
        test_app,
        artist,
        {
            "type": "scene",
            "value": "Invented",
            "confidence": "high",
            "new_entity": {
                "name": "Invented",
                "kind": "collective",
                "evidence": "fixture",
            },
        },
    )
    assert response.status_code == 403
    assert get_entity("scene", "invented") is None


def test_approve_resolves_alias_value(pg_db, test_app):
    from crate.db.queries.entities import get_artist_entities
    from crate.db.repositories.entities import create_entity

    artist = _catalog_artist("Alias Approval", "alias-approval")
    create_entity(
        "scene",
        {
            "name": "Canterbury Scene",
            "kind": "collective",
            "aliases": ["Canterbury Sound"],
        },
        source="seed",
    )
    response = _approve_entity_request(
        test_app,
        artist,
        {"type": "scene", "value": "Canterbury Sound", "confidence": "high"},
    )
    assert response.status_code == 200, response.text
    assert [row["slug"] for row in get_artist_entities(artist)["scenes"]] == [
        "canterbury-scene"
    ]


def test_approve_unknown_scene_value_422(pg_db, test_app):
    artist = _catalog_artist("Unknown Scene", "unknown-scene")
    response = _approve_entity_request(
        test_app,
        artist,
        {"type": "scene", "value": "Unknown Scene", "confidence": "high"},
    )
    assert response.status_code == 422
    assert "Unknown scene" in response.json()["detail"]


@pytest.mark.parametrize("changed", [False, True])
def test_approve_new_entity_matches_reviewed_task(
    pg_db, test_app, monkeypatch, changed
):
    from crate.db.queries.entities import get_artist_entities, get_entity

    artist = _catalog_artist("Review Artist", "review-artist")
    draft = {
        "name": "Reviewed Scene",
        "kind": "collective",
        "evidence": "Known fixture",
    }
    _completed_task(
        monkeypatch,
        artist,
        {
            "model": "fixture",
            "facets": [
                {
                    "type": "scene",
                    "value": draft["name"],
                    "new_entity": draft,
                    "origin": "ai",
                }
            ],
        },
    )
    submitted = {**draft, "evidence": "Changed evidence"} if changed else draft
    response = test_app.post(
        f"/api/artists/{artist}/facets/approve",
        json={
            "task_id": "catalog-task",
            "facets": [
                {
                    "type": "scene",
                    "value": draft["name"],
                    "confidence": "high",
                    "new_entity": submitted,
                }
            ],
        },
    )
    if changed:
        assert response.status_code == 422
        assert get_entity("scene", "reviewed-scene") is None
        return
    assert response.status_code == 200, response.text
    scene = get_entity("scene", "reviewed-scene")
    assert (scene["source"], scene["reviewed"]) == ("ai", False)
    assert [
        (row["source"], row["model"]) for row in get_artist_entities(artist)["scenes"]
    ] == [("ai", "fixture")]


def test_explicit_scene_clear_preserves_stored_facets(test_app, pg_db):
    from crate.db.queries.artist_facets import get_curated_artist_facets
    from crate.db.queries.entities import get_artist_entities
    from crate.db.repositories.entities import assign_artist, create_entity
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        artist = _insert_artist(session, "Scoped approval", "scoped-approval")
    _approve(artist, [{"type": "origin", "value": "London"}])
    scene = create_entity(
        "scene",
        {"name": "Scoped scene", "kind": "city", "place": "London"},
        source="manual",
    )
    assign_artist("scene", artist, scene["slug"], source="manual")

    response = test_app.post(
        f"/api/artists/{artist}/facets/approve",
        json={"facets": [], "entity_dimensions": ["scene"]},
    )

    assert response.status_code == 200, response.text
    assert get_artist_entities(artist)["scenes"] == []
    assert [row["slug"] for row in get_curated_artist_facets(artist)] == ["london"]


@pytest.mark.parametrize("submitted_slug", [None, "homonymous-records"])
def test_reviewed_catalog_label_approval_uses_mbid(
    test_app, pg_db, monkeypatch, submitted_slug
):
    from crate.db.queries.entities import get_artist_entities
    from crate.db.repositories.entities import get_or_create_label_by_mbid
    from crate.db.tx import transaction_scope

    name = "Homonymous Records"
    first_mbid = "0927bb95-3a4b-4821-a345-ffad85f69ef6"
    reviewed_mbid = "d8356640-5aaa-4fa9-9d62-c6bc25640aa0"
    get_or_create_label_by_mbid(first_mbid, name)
    reviewed = get_or_create_label_by_mbid(reviewed_mbid, name)
    with transaction_scope() as session:
        artist = _insert_artist(session, "Label review", "label-review")

    _completed_task(
        monkeypatch,
        artist,
        {
            "catalog": {
                "available": True,
                "version": "fixture",
                "values": [
                    {
                        "dimension": "label",
                        "name": name,
                        "slug": "homonymous-records",
                        "confidence": "high",
                        "label_mbid": reviewed_mbid,
                        "role": "original",
                    }
                ],
            },
            "facets": [],
        },
    )
    item = {"type": "label", "value": name, "confidence": "high", "origin": "catalog"}
    if submitted_slug:
        item["entity_slug"] = submitted_slug
    response = test_app.post(
        f"/api/artists/{artist}/facets/approve",
        json={"facets": [item], "task_id": "catalog-task"},
    )
    if submitted_slug:
        assert response.status_code == 422, response.text
        assert get_artist_entities(artist)["labels"] == []
    else:
        assert response.status_code == 200, response.text
        assert [row["slug"] for row in get_artist_entities(artist)["labels"]] == [
            reviewed["slug"]
        ]


def test_the_seed_penalty_applies_in_full_only_to_a_single_seed_artist():
    from crate import radio_engine

    seed = {"radio_source": "seed"}

    single = radio_engine._seeded_radio_source_penalty(seed, "contextual", 1)
    several = radio_engine._seeded_radio_source_penalty(seed, "contextual", 5)

    assert single > several
    assert several == radio_engine._CONTEXTUAL_MULTI_SEED_PENALTY
    assert radio_engine._seeded_radio_source_penalty(
        {"radio_source": "similar"}, "contextual", 5
    ) == pytest.approx(0.0)
    assert radio_engine._seeded_radio_source_penalty(
        seed, "track", 5
    ) == radio_engine._seeded_radio_source_penalty(seed, "track", 1)


def test_synthetic_genre_keys_do_not_count_as_seed_artists():
    from crate import radio_engine

    assert radio_engine._seed_artist_count(["Youth of Today"]) == 1
    assert (
        radio_engine._seed_artist_count(["Youth of Today", "__radio_seed_genres__"])
        == 1
    )
    assert radio_engine._seed_artist_count(["A", "B", "__radio_seed_genres__"]) == 2


def test_facet_neighbours_anchor_on_an_even_sample_of_the_seed(
    monkeypatch, radio_without_facet_reads
):
    from crate.db.queries import artist_coherence

    real_neighbour_keys, _real_rows = radio_without_facet_reads
    anchors_seen = []
    monkeypatch.setattr(
        artist_coherence,
        "find_facet_neighbour_artists",
        lambda anchors, **_k: anchors_seen.append(list(anchors)) or [],
    )
    members = [f"artist {n:03d}" for n in range(100)]

    real_neighbour_keys(members)

    (anchors,) = anchors_seen
    assert len(anchors) == 12
    assert anchors[0] == "artist 000"
    assert anchors[-1] == "artist 099"


def test_the_radio_context_knows_every_seed_artist_and_loads_facets_once(
    monkeypatch,
):
    from crate import radio_engine

    loads = []

    def load(names, **_kwargs):
        loads.append(list(names))
        return {}

    monkeypatch.setattr(radio_engine, "_load_facet_rows", load)
    members = [f"artist {n:03d}" for n in range(60)]

    context = radio_engine._radio_coherence_context(
        [{"artist": "Candidate"}], members, ["artist 007"], {}
    )

    assert len(loads) == 1
    assert {"candidate", "artist 007", "artist 059"} <= set(loads[0])
    # Past the 16 sampled anchors, a member is still as coherent as the seed.
    assert "artist 001" not in context.anchors
    assert context.score("artist 001") == pytest.approx(1.0)
