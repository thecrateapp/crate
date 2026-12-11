import pytest
from crate.db.repositories.entities import assign_artist, create_entity
from crate.db.tx import transaction_scope

from tests.test_entities_migration import insert_artist

MBID = "3815e762-e32e-4882-a126-64731e1d7bc9"


@pytest.fixture
def entity(pg_db):
    return create_entity(
        "scene", {"name": "Canterbury Scene", "kind": "collective"}, source="seed"
    )


@pytest.fixture
def artist_id(pg_db):
    with transaction_scope() as session:
        return insert_artist(session)


def test_description_prompt_excludes_unlisted_members():
    from crate.llm.prompts.entity_description import build_entity_description_prompt

    prompt = build_entity_description_prompt(
        "scene",
        {"name": "Canterbury Scene", "members": ["Unlisted"], "first_year": 1967},
        [{"name": "Caravan", "genres": ["jazz rock"], "bio": "Unlisted is a member"}],
    )
    assert "Caravan" in prompt
    assert "Unlisted" not in prompt
    assert "dates" in prompt.lower()


def _description_task(monkeypatch, slug):
    task = {
        "type": "generate_entity_description",
        "status": "completed",
        "params": {"kind": "scene", "slug": slug},
        "result": {"description": "Fixture draft", "model": "fixture-model"},
    }
    monkeypatch.setattr("crate.db.queries.tasks.get_task", lambda _: task)


def test_description_patch_with_foreign_task_422(test_app, entity, monkeypatch):
    _description_task(monkeypatch, "other")
    response = test_app.patch(
        f"/api/scenes/{entity['slug']}",
        json={"description": "Fixture draft", "ai_task_id": "draft"},
    )
    assert response.status_code == 422


def test_description_patch_with_valid_task_stores_ai_source(
    test_app, entity, monkeypatch
):
    _description_task(monkeypatch, entity["slug"])
    response = test_app.patch(
        f"/api/scenes/{entity['slug']}",
        json={"description": "Fixture draft", "ai_task_id": "draft"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["description_source"], data["description_model"]) == (
        "ai",
        "fixture-model",
    )
    assert data["description_updated_at"] is not None


def test_new_artist_off_queues_nothing(monkeypatch):
    from crate.worker_handlers import entities

    monkeypatch.setattr(entities, "get_setting", lambda *_args: "off")
    monkeypatch.setattr(
        entities, "create_task_dedup", lambda *_a, **_kw: pytest.fail("queued")
    )
    assert entities.process_new_artist_entities(7) == "off"


def test_new_artist_review_queues_one_deduplicated_task(monkeypatch):
    from crate.worker_handlers import entities

    monkeypatch.setattr(entities, "get_setting", lambda *_args: "review")
    monkeypatch.setattr(entities, "accept_action", lambda _: {"fingerprint": "fixture"})
    monkeypatch.setattr(entities, "has_new_artist_entity_task", lambda _id: False)
    queued = {}

    def enqueue(task_type, params, *, dedup_key, **_kw):
        assert task_type == "infer_entity_artist"
        if dedup_key in queued:
            return None
        queued[dedup_key] = params
        return "fixture-task"

    monkeypatch.setattr(entities, "create_task_dedup", enqueue)
    assert entities.process_new_artist_entities(7) == "queued"
    assert entities.process_new_artist_entities(7) == "deduplicated"
    assert next(iter(queued.values()))["trigger"] == "new_artist"


def test_auto_mode_applies_vocabulary_matches_only(artist_id, entity, monkeypatch):
    from crate.db.queries.entities import get_artist_entities, get_entity
    from crate.worker_handlers import ai_proposals, entities

    monkeypatch.setattr(entities, "get_setting", lambda *_args: "auto")
    monkeypatch.setattr(
        ai_proposals,
        "_handle_infer_artist_facets",
        lambda *_args: {
            "model": "fixture-model",
            "saved": False,
            "scenes": [
                {
                    "type": "scene",
                    "entity_slug": entity["slug"],
                    "value": entity["name"],
                    "origin": "ai",
                },
                {
                    "type": "scene",
                    "value": "Hallucinated",
                    "origin": "ai",
                    "new_entity": {"name": "Hallucinated"},
                },
            ],
            "labels": [],
        },
    )
    result = entities._handle_infer_entity_artist(
        "task", {"artist_id": artist_id, "trigger": "new_artist"}, {}
    )
    assert result["saved"] is True
    assert get_entity("scene", "hallucinated") is None
    scenes = get_artist_entities(artist_id)["scenes"]
    assert [(row["slug"], row["source"], row["model"]) for row in scenes] == [
        (entity["slug"], "ai", "fixture-model")
    ]


def test_daily_limit_defers_without_failing_pipeline(monkeypatch):
    from crate.worker_handlers import ai_proposals, entities

    monkeypatch.setattr(entities, "get_setting", lambda *_args: "review")
    monkeypatch.setattr(
        ai_proposals,
        "_handle_infer_artist_facets",
        lambda *_args: {
            "status": "failed",
            "error": "Daily budget",
            "error_code": "AI_DAILY_TOKEN_LIMIT",
        },
    )
    result = entities._handle_infer_entity_artist(
        "task", {"artist_id": 7, "trigger": "new_artist"}, {}
    )
    assert result["status"] == "deferred"
    assert result["reason"] == "AI_DAILY_TOKEN_LIMIT"
    assert "error" not in result


def test_sweep_skips_artists_with_entities(artist_id, entity, monkeypatch):
    from crate.worker_handlers import entities

    with transaction_scope() as session:
        unlinked = insert_artist(session, "unlinked")
    assign_artist("scene", artist_id, entity["slug"], source="manual")
    queued = []
    monkeypatch.setattr(
        entities,
        "create_task_dedup",
        lambda kind, params, **_kw: (
            queued.append((kind, params["artist_id"])) or "task"
        ),
    )
    result = entities._handle_sweep_entity_artists(
        "sweep", {"limit": 50, "ai_acceptance": {"fingerprint": "fixture"}}, {}
    )
    assert queued == [("infer_entity_artist", unlinked)]
    assert result["queued"] == 1


def test_sweep_requires_metadata_capability(test_app, monkeypatch):
    from tests.test_entities_api import _authenticate

    _authenticate(monkeypatch, "curator")
    assert (
        test_app.post("/api/scenes/enrichment/sweep", json={"limit": 20}).status_code
        == 403
    )


def test_default_mode_is_review(monkeypatch):
    from crate.worker_handlers import entities

    monkeypatch.setattr(entities, "get_setting", lambda _key, default: default)
    assert entities.entities_apply_mode() == "review"


def test_generate_description_is_a_draft_from_the_fake_provider(entity, monkeypatch):
    from crate.db.queries.entities import get_entity
    from crate.worker_handlers import entities

    monkeypatch.setattr(entities, "resume_action", lambda *_a, **_kw: {})

    def fake_provider(model, prompt, *, action_id, **_options):
        assert action_id == "scenes.description.generate"
        assert "Canterbury Scene" in prompt
        draft = model(description="Fixture output")
        object.__setattr__(draft, "_ai_model_id", "fixture")
        return draft

    monkeypatch.setattr("crate.llm.ask_structured", fake_provider)
    assert entities._handle_generate_entity_description(
        "task", {"slug": entity["slug"], "kind": "scene"}, {}
    ) == {"description": "Fixture output", "model": "fixture", "saved": False}
    assert get_entity("scene", entity["slug"])["description"] == ""


def test_approval_clears_completed_artist_suggestion(test_app, artist_id, entity):
    from crate.db.queries.entities import latest_entity_suggestion
    from crate.db.repositories.tasks import create_task, update_task

    proposal = {
        "type": "scene",
        "value": entity["name"],
        "entity_slug": entity["slug"],
        "confidence": "high",
        "origin": "ai",
    }
    task_id = create_task(
        "infer_entity_artist",
        {"artist_id": artist_id, "trigger": "new_artist"},
        dedup_key=f"artist-entities:{artist_id}",
        dispatch=False,
    )
    update_task(
        task_id,
        status="completed",
        result={
            "facets": [proposal],
            "scenes": [proposal],
            "labels": [],
            "model": "fixture",
            "saved": False,
        },
    )
    assert latest_entity_suggestion(artist_id) == task_id
    response = test_app.post(
        f"/api/artists/{artist_id}/facets/approve",
        json={"facets": [proposal], "task_id": task_id},
    )
    assert response.status_code == 200, response.text
    assert latest_entity_suggestion(artist_id) is None


def test_auto_enrichment_respects_combined_artist_cap(artist_id, entity):
    from crate.db.jobs.entity_enrichment import apply_vocabulary_matches
    from crate.db.repositories.artist_facets import replace_artist_facets

    replace_artist_facets(
        artist_id,
        [
            {"type": "origin", "value": f"Place {i}", "confidence": "high"}
            for i in range(12)
        ],
    )
    count = apply_vocabulary_matches(
        artist_id,
        [{"type": "scene", "entity_slug": entity["slug"], "origin": "ai"}],
        model="fixture",
    )
    assert count == 0


def test_sweep_prioritizes_artists_without_previous_review(artist_id, entity):
    from crate.db.jobs.entity_enrichment import artist_ids_without_entities
    from crate.db.repositories.tasks import create_task, update_task

    with transaction_scope() as session:
        next_id = insert_artist(session, "next-to-review")
    task_id = create_task(
        "infer_entity_artist",
        {"artist_id": artist_id, "trigger": "sweep"},
        dedup_key=f"artist-entities:{artist_id}",
        dispatch=False,
    )
    update_task(
        task_id,
        status="completed",
        result={"scenes": [{"entity_slug": entity["slug"]}], "saved": False},
    )

    assert artist_ids_without_entities(limit=1) == [next_id]
