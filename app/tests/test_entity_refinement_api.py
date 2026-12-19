"""POST /api/{scenes,labels}/{slug}/refine and /refine/approve."""

import pytest
from crate.db.repositories.entities import assign_artist, create_entity
from crate.db.repositories.tasks import create_task, update_task
from crate.db.tx import transaction_scope
from sqlalchemy import text

from tests.test_entities_api import _authenticate
from tests.test_entities_db import _facet_markers, _listener
from tests.test_entities_migration import insert_artist


@pytest.fixture
def scene(pg_db):
    create_entity("scene", {"name": "UK Bass", "kind": "national"}, source="manual")
    create_entity("label", {"name": "Wild Bunch"}, source="manual")
    return create_entity(
        "scene",
        {"name": "Bristol Sound", "kind": "city", "place": "Bristol"},
        source="manual",
    )


@pytest.fixture
def artists(scene):
    with transaction_scope() as session:
        ids = {
            name: insert_artist(session, slug=name)
            for name in ("seed-act", "ai-act", "candidate", "manual-act")
        }
    assign_artist("scene", ids["seed-act"], scene["slug"], source="seed")
    assign_artist("scene", ids["ai-act"], scene["slug"], source="ai", model="old")
    assign_artist("scene", ids["manual-act"], scene["slug"], source="manual")
    return ids


def _result(entity, ids, *, kind="scene"):
    return {
        "entity": {
            "kind": kind,
            "slug": entity["slug"],
            "name": entity["name"],
            "entity_uid": str(entity["entity_uid"]),
        },
        "members": {
            "remove": [
                {
                    "artist_id": ids["seed-act"],
                    "name": "seed-act",
                    "source": "seed",
                    "reason": "drum and bass",
                    "confidence": "high",
                },
                {
                    "artist_id": ids["ai-act"],
                    "name": "ai-act",
                    "source": "ai",
                    "reason": "not Bristol",
                    "confidence": "medium",
                },
            ],
            "add": [
                {
                    "artist_id": ids["candidate"],
                    "name": "candidate",
                    "reason": "Bristol trip hop",
                    "confidence": "high",
                }
            ],
            "derived": [],
        },
        "metadata": {
            "changes": [
                {
                    "field": "first_year",
                    "current": None,
                    "proposed": 1988,
                    "reason": "Blue Lines",
                },
                {
                    "field": "broader",
                    "current": None,
                    "proposed": "uk-bass",
                    "reason": "regional",
                },
                {
                    "field": "anchors",
                    "current": [],
                    "proposed": ["wild-bunch"],
                    "reason": "label",
                },
                {
                    "field": "kind",
                    "current": "city",
                    "proposed": "region",
                    "reason": "wider",
                },
                {
                    "field": "place",
                    "current": "Bristol",
                    "proposed": None,
                    "reason": "regional",
                },
            ],
            "aliases": [{"alias": "Bristol Trip Hop", "reason": "press"}],
        },
        "summary": "",
        "dropped": [],
        "model": "fixture-model",
        "saved": False,
    }


def _task(entity, result=None, *, kind="scene", status="completed", ids=None):
    task_id = create_task(
        "refine_entity",
        {"kind": kind, "slug": entity["slug"], "entity_uid": str(entity["entity_uid"])},
        dedup_key=f"entity-refine:{kind}:{entity['entity_uid']}",
        dispatch=False,
    )
    if status == "completed":
        update_task(task_id, status="completed", result=result or _result(entity, ids))
    else:
        update_task(task_id, status=status)
    return task_id


def _stored(scene_slug):
    with transaction_scope() as session:
        return dict(
            session.execute(
                text("""
                    SELECT assignment.artist_id, assignment.source
                    FROM artist_scenes assignment JOIN scenes scene
                      ON scene.id = assignment.scene_id
                    WHERE scene.slug = :slug
                """),
                {"slug": scene_slug},
            ).all()
        )


def _approve(test_app, slug, **body):
    return test_app.post(f"/api/scenes/{slug}/refine/approve", json=body)


# --- enqueue --------------------------------------------------------------------


def test_refine_requires_auth_and_metadata_capability(test_app, scene, monkeypatch):
    _authenticate(monkeypatch, None)
    assert test_app.post(f"/api/scenes/{scene['slug']}/refine").status_code == 401
    _authenticate(monkeypatch, "curator")
    assert test_app.post(f"/api/scenes/{scene['slug']}/refine").status_code == 403


def test_refine_unknown_entity_is_404(test_app, pg_db, monkeypatch):
    monkeypatch.setattr("crate.ai.consumers.accept_action", lambda _a: {"ok": True})
    assert test_app.post("/api/labels/nope/refine").status_code == 404


def test_refine_queues_one_deduplicated_task(test_app, scene, monkeypatch):
    accepted = []
    monkeypatch.setattr(
        "crate.ai.consumers.accept_action",
        lambda action: accepted.append(action) or {"action_id": action},
    )
    queued = {}

    def enqueue(task_type, params, *, dedup_key):
        if dedup_key in queued:
            return None
        queued[dedup_key] = (task_type, params)
        return "refine-task"

    monkeypatch.setattr("crate.db.repositories.tasks.create_task_dedup", enqueue)
    monkeypatch.setattr(
        "crate.db.repositories.tasks.find_active_task_by_type_params",
        lambda task_type, *, dedup_key: "refine-task" if dedup_key in queued else None,
    )

    first = test_app.post(f"/api/scenes/{scene['slug']}/refine")
    second = test_app.post(f"/api/scenes/{scene['slug']}/refine")

    assert first.status_code == 200, first.text
    assert first.json()["task_id"] == second.json()["task_id"] == "refine-task"
    key = f"entity-refine:scene:{scene['entity_uid']}"
    task_type, params = queued[key]
    assert task_type == "refine_entity"
    assert params["kind"] == "scene" and params["slug"] == scene["slug"]
    assert params["entity_uid"] == str(scene["entity_uid"])
    assert params["ai_acceptance"] == {"action_id": "scenes.refine"}
    assert accepted == ["scenes.refine", "scenes.refine"]


def test_refine_without_configured_ai_is_422(test_app, scene, monkeypatch):
    from crate.ai.contracts import AIConfigurationError

    def refuse(_action):
        raise AIConfigurationError("AI_ACTION_DISABLED", "Action is disabled")

    monkeypatch.setattr("crate.ai.consumers.accept_action", refuse)
    response = test_app.post(f"/api/scenes/{scene['slug']}/refine")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "AI_ACTION_DISABLED"


# --- approve --------------------------------------------------------------------


def test_approve_applies_the_selection_in_one_go(test_app, scene, artists, monkeypatch):
    scopes = []
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_invalidation",
        lambda *args: scopes.append(args),
    )
    task_id = _task(scene, ids=artists)

    response = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        remove_artist_ids=[artists["seed-act"]],
        add_artist_ids=[artists["candidate"]],
        metadata_fields=["first_year", "broader", "anchors"],
        aliases=["Bristol Trip Hop"],
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "slug": scene["slug"],
        "removed": [artists["seed-act"]],
        "added": [artists["candidate"]],
        "metadata_applied": ["first_year", "broader", "anchors"],
        "aliases_added": ["Bristol Trip Hop"],
        "still_listed": [],
        "skipped": [],
    }
    stored = _stored(scene["slug"])
    assert artists["seed-act"] not in stored
    assert stored[artists["candidate"]] == "ai"
    assert stored[artists["ai-act"]] == "ai"
    detail = test_app.get(f"/api/scenes/{scene['slug']}").json()
    assert detail["first_year"] == 1988
    assert detail["broader"]["slug"] == "uk-bass"
    assert [anchor["slug"] for anchor in detail["anchors"]] == ["wild-bunch"]
    assert detail["aliases"] == ["Bristol Trip Hop"]
    added = next(
        member
        for member in detail["members"]
        if member["artist_id"] == artists["candidate"]
    )
    assert (added["model"], added["evidence"]) == ("fixture-model", "Bristol trip hop")
    flat = {scope for call in scopes for scope in call}
    assert {
        f"artist:{artists['seed-act']}",
        f"artist:{artists['candidate']}",
        f"scene:{scene['slug']}",
        "scene:uk-bass",
        "label:wild-bunch",
    } <= flat


def test_repeating_an_approval_applies_nothing(test_app, scene, artists):
    task_id = _task(scene, ids=artists)
    body = {
        "task_id": task_id,
        "remove_artist_ids": [artists["seed-act"]],
        "add_artist_ids": [artists["candidate"]],
        "metadata_fields": ["first_year", "anchors"],
        "aliases": ["Bristol Trip Hop"],
    }
    assert _approve(test_app, scene["slug"], **body).status_code == 200
    stored = _stored(scene["slug"])

    again = _approve(test_app, scene["slug"], **body)

    assert again.status_code == 200, again.text
    data = again.json()
    assert (data["removed"], data["added"]) == ([], [])
    assert (data["metadata_applied"], data["aliases_added"]) == ([], [])
    assert {item["item"] for item in data["skipped"]} == {
        f"remove:{artists['seed-act']}",
        f"add:{artists['candidate']}",
        "field:first_year",
        "field:anchors",
        "alias:Bristol Trip Hop",
    }
    assert _stored(scene["slug"]) == stored


def test_a_member_made_manual_since_the_proposal_is_untouched(test_app, scene, artists):
    task_id = _task(scene, ids=artists)
    assign_artist("scene", artists["ai-act"], scene["slug"], source="manual")

    response = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        remove_artist_ids=[artists["ai-act"]],
    )

    assert response.status_code == 200, response.text
    assert response.json()["skipped"] == [
        {"item": f"remove:{artists['ai-act']}", "why": "now a manual membership"}
    ]
    assert _stored(scene["slug"])[artists["ai-act"]] == "manual"


def test_a_field_edited_since_the_proposal_is_skipped(test_app, scene, artists):
    from crate.db.repositories.entities import update_entity

    task_id = _task(scene, ids=artists)
    update_entity("scene", scene["slug"], {"first_year": 1990})

    response = _approve(
        test_app, scene["slug"], task_id=task_id, metadata_fields=["first_year"]
    )

    assert response.json()["skipped"] == [
        {"item": "field:first_year", "why": "changed since the proposal"}
    ]
    assert test_app.get(f"/api/scenes/{scene['slug']}").json()["first_year"] == 1990


def test_selected_fields_must_validate_together(test_app, scene, artists):
    task_id = _task(scene, ids=artists)
    # Clearing the place of a city scene is only valid with the kind change.
    alone = _approve(
        test_app, scene["slug"], task_id=task_id, metadata_fields=["place"]
    )
    together = _approve(
        test_app, scene["slug"], task_id=task_id, metadata_fields=["place", "kind"]
    )

    assert alone.status_code == 422
    assert together.status_code == 200, together.text
    detail = test_app.get(f"/api/scenes/{scene['slug']}").json()
    assert (detail["kind"], detail["place"]) == ("region", None)


def test_nothing_is_applied_when_a_later_write_fails(
    test_app, scene, artists, monkeypatch
):
    from crate.db.repositories import entities as entity_writes

    def fail(*_args, **_kwargs):
        raise entity_writes.EntityConflictError("Name or alias already in use")

    monkeypatch.setattr(entity_writes, "add_alias", fail)
    task_id = _task(scene, ids=artists)
    before = _stored(scene["slug"])

    response = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        remove_artist_ids=[artists["seed-act"]],
        add_artist_ids=[artists["candidate"]],
        metadata_fields=["first_year"],
        aliases=["Bristol Trip Hop"],
    )

    assert response.status_code == 409
    assert _stored(scene["slug"]) == before
    assert test_app.get(f"/api/scenes/{scene['slug']}").json()["first_year"] is None


def test_approval_resets_the_listeners_facet_stats(test_app, scene, artists):
    from crate.db.jobs.user_listening_projections import FACET_STATS_VERSION

    removed = _listener("removed@test.local", heard=("seed-act",))
    added = _listener("added@test.local", heard=("candidate",))
    stranger = _listener("other@test.local", heard=("manual-act",))
    task_id = _task(scene, ids=artists)

    response = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        remove_artist_ids=[artists["seed-act"]],
        add_artist_ids=[artists["candidate"]],
    )

    assert response.status_code == 200, response.text
    assert _facet_markers(removed, added, stranger) == [0, 0, FACET_STATS_VERSION]


def test_permissions_are_checked_per_part_before_anything_is_written(
    test_app, scene, artists, monkeypatch
):
    task_id = _task(scene, ids=artists)
    before = _stored(scene["slug"])

    _authenticate(monkeypatch, "curator")
    members = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        remove_artist_ids=[artists["seed-act"]],
        metadata_fields=["first_year"],
    )
    _authenticate(monkeypatch, "editor")
    metadata = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        remove_artist_ids=[artists["seed-act"]],
        aliases=["Bristol Trip Hop"],
    )
    _authenticate(monkeypatch, None)
    anonymous = _approve(test_app, scene["slug"], task_id=task_id)

    assert (members.status_code, metadata.status_code) == (403, 403)
    assert anonymous.status_code == 401
    assert _stored(scene["slug"]) == before

    _authenticate(monkeypatch, "editor")
    members_only = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        remove_artist_ids=[artists["seed-act"]],
    )
    _authenticate(monkeypatch, "curator")
    metadata_only = _approve(
        test_app, scene["slug"], task_id=task_id, metadata_fields=["first_year"]
    )
    assert (members_only.status_code, metadata_only.status_code) == (200, 200)


def test_task_of_another_entity_or_kind_is_422(test_app, scene, artists):
    other = create_entity(
        "scene", {"name": "Other", "kind": "collective"}, source="manual"
    )
    foreign = _task(other, _result(other, artists))
    label = create_entity("label", {"name": "Bristol Label"}, source="manual")
    label_task = _task(label, _result(label, artists, kind="label"), kind="label")

    assert _approve(test_app, scene["slug"], task_id=foreign).status_code == 422
    assert (
        test_app.post(
            f"/api/scenes/{scene['slug']}/refine/approve", json={"task_id": label_task}
        ).status_code
        == 422
    )
    assert (
        test_app.post(
            f"/api/labels/{label['slug']}/refine/approve",
            json={"task_id": _task(scene, ids=artists)},
        ).status_code
        == 422
    )
    assert _approve(test_app, scene["slug"], task_id="missing").status_code == 422


def test_unfinished_or_superseded_task_is_409(test_app, scene, artists):
    pending = _task(scene, status="running", ids=artists)
    assert _approve(test_app, scene["slug"], task_id=pending).status_code == 409

    older = _task(scene, ids=artists)
    newer = _task(scene, ids=artists)
    assert _approve(test_app, scene["slug"], task_id=older).status_code == 409
    assert _approve(test_app, scene["slug"], task_id=newer).status_code == 200


def test_the_newest_refinement_is_the_last_requested_not_the_last_touched(
    test_app, scene, artists
):
    older = _task(scene, ids=artists)
    newer = _task(scene, ids=artists)
    with transaction_scope() as session:
        # Requested an hour apart; then something touches the older row.
        session.execute(
            text("""
                UPDATE tasks SET created_at = now() - interval '1 hour',
                                 updated_at = now() + interval '1 minute'
                WHERE id = :older
            """),
            {"older": older},
        )
        session.execute(
            text("UPDATE tasks SET created_at = now() WHERE id = :newer"),
            {"newer": newer},
        )

    assert _approve(test_app, scene["slug"], task_id=older).status_code == 409
    assert _approve(test_app, scene["slug"], task_id=newer).status_code == 200


def test_items_outside_the_proposal_are_422(test_app, scene, artists):
    task_id = _task(scene, ids=artists)
    before = _stored(scene["slug"])
    for body in (
        {"remove_artist_ids": [artists["manual-act"]]},
        {"add_artist_ids": [artists["seed-act"]]},
        {"metadata_fields": ["genre_slug"]},
        {"aliases": ["Not Proposed"]},
        {"remove_artist_ids": [artists["seed-act"]], "aliases": ["Not Proposed"]},
    ):
        response = _approve(test_app, scene["slug"], task_id=task_id, **body)
        assert response.status_code == 422, body
    assert _stored(scene["slug"]) == before


def test_unknown_entity_is_404(test_app, pg_db):
    assert _approve(test_app, "nope", task_id="t").status_code == 404


def test_label_approval_keeps_the_musicbrainz_identity(test_app, pg_db):
    mbid = "46f0f4cd-8aab-4b33-b698-f459faf64190"
    label = create_entity(
        "label",
        {"name": "Blue Room", "musicbrainz_mbid": mbid, "discogs_ids": [123]},
        source="manual",
    )
    with transaction_scope() as session:
        candidate = insert_artist(session, slug="candidate")
    result = {
        "entity": {
            "kind": "label",
            "slug": label["slug"],
            "name": label["name"],
            "entity_uid": str(label["entity_uid"]),
        },
        "members": {
            "add": [
                {
                    "artist_id": candidate,
                    "name": "candidate",
                    "reason": "On the label's early releases",
                    "confidence": "high",
                }
            ]
        },
        "metadata": {
            "changes": [
                {"field": "country", "current": None, "proposed": "GB", "reason": "x"}
            ],
            "aliases": [{"alias": "Blue Room Released", "reason": "sleeves"}],
        },
        "model": "fixture-model",
    }
    task_id = _task(label, result, kind="label")

    response = test_app.post(
        f"/api/labels/{label['slug']}/refine/approve",
        json={
            "task_id": task_id,
            "add_artist_ids": [candidate],
            "metadata_fields": ["country"],
            "aliases": ["Blue Room Released"],
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "slug": label["slug"],
        "removed": [],
        "added": [candidate],
        "metadata_applied": ["country"],
        "aliases_added": ["Blue Room Released"],
        "still_listed": [],
        "skipped": [],
    }
    detail = test_app.get(f"/api/labels/{label['slug']}").json()
    assert (detail["country"], detail["musicbrainz_mbid"]) == ("GB", mbid)
    assert detail["discogs_ids"] == [123]
    assert detail["aliases"] == ["Blue Room Released"]
    member = detail["members"][0]
    assert (member["artist_id"], member["source"], member["model"]) == (
        candidate,
        "ai",
        "fixture-model",
    )
    assert member["role"] is None


# --- apply: batched membership writes -----------------------------------------


def _member_selection(scene, prefix, size):
    """`size` stored `ai` members to remove and `size` outsiders to add."""
    with transaction_scope() as session:
        stored = [insert_artist(session, slug=f"{prefix}-old-{i}") for i in range(size)]
        new = [insert_artist(session, slug=f"{prefix}-new-{i}") for i in range(size)]
    for artist_id in stored:
        assign_artist("scene", artist_id, scene["slug"], source="ai", model="old")
    return {
        "model": "fixture-model",
        "remove": [{"artist_id": artist_id} for artist_id in stored],
        "add": [{"artist_id": artist_id, "reason": "shared"} for artist_id in new],
    }


def _apply_counting_statements(scene, plan):
    from crate.db.repositories.entity_refinement import apply_entity_refinement
    from sqlalchemy import event

    statements = []

    def count(*_args):
        statements.append(1)

    with transaction_scope() as session:
        connection = session.connection()
        event.listen(connection, "before_cursor_execute", count)
        try:
            result = apply_entity_refinement(
                "scene", str(scene["entity_uid"]), plan, session=session
            )
        finally:
            event.remove(connection, "before_cursor_execute", count)
    return len(statements), result


def test_member_writes_do_not_grow_statements_per_artist(scene):
    small_plan = _member_selection(scene, "small", 2)
    large_plan = _member_selection(scene, "large", 30)

    small, small_result = _apply_counting_statements(scene, small_plan)
    large, large_result = _apply_counting_statements(scene, large_plan)

    assert len(small_result["removed"]) == len(small_result["added"]) == 2
    assert len(large_result["removed"]) == len(large_result["added"]) == 30
    assert large_result["skipped"] == []
    assert large == small, (small, large)
    stored = _stored(scene["slug"])
    assert all(stored[item["artist_id"]] == "ai" for item in large_plan["add"])
    assert not any(item["artist_id"] in stored for item in large_plan["remove"])


def test_an_artist_without_facet_room_is_skipped(test_app, scene, artists):
    from crate.genre_facets import MAX_ARTIST_FACETS

    for index in range(MAX_ARTIST_FACETS):
        other = create_entity(
            "scene", {"name": f"Full {index}", "kind": "collective"}, source="manual"
        )
        assign_artist("scene", artists["candidate"], other["slug"], source="manual")
    task_id = _task(scene, ids=artists)

    response = _approve(
        test_app,
        scene["slug"],
        task_id=task_id,
        add_artist_ids=[artists["candidate"]],
        remove_artist_ids=[artists["seed-act"]],
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["added"], data["removed"]) == ([], [artists["seed-act"]])
    assert data["skipped"] == [
        {
            "item": f"add:{artists['candidate']}",
            "why": f"Assign at most {MAX_ARTIST_FACETS} artist facets",
        }
    ]
    assert artists["candidate"] not in _stored(scene["slug"])
