import pytest

from tests.ai_consumer_fakes import pin_actions


from unittest.mock import MagicMock


@pytest.fixture(autouse=True)
def pinned_ai(monkeypatch):
    pin_actions(monkeypatch)


def test_artist_bio_research_endpoint_queues_deduplicated_worker_task(monkeypatch):
    from crate.api import artist_research

    artist = {"id": 7, "entity_uid": "artist-uid", "name": "High Vis"}
    monkeypatch.setattr(artist_research, "get_library_artist_by_id", lambda _id: artist)
    monkeypatch.setattr(artist_research, "require_permission", lambda *_args: {})
    queued = {}

    def create_task(task_type, params, *, dedup_key):
        queued.update(task_type=task_type, params=params, dedup_key=dedup_key)
        return "task-1"

    monkeypatch.setattr(artist_research, "create_task_dedup", create_task)

    result = artist_research.research_artist_bio_by_id(
        MagicMock(), 7, artist_research.ArtistBioResearchRequest(language="Spanish")
    )

    assert result == {"task_id": "task-1"}
    assert queued["task_type"] == "research_artist_bio"
    assert queued["params"]["language"] == "Spanish"
    assert queued["dedup_key"] == "artist-bio-research:artist-uid:spanish"


def test_artist_bio_research_dedup_key_distinguishes_languages(monkeypatch):
    from crate.api import artist_research

    artist = {"id": 7, "entity_uid": "artist-uid", "name": "High Vis"}
    monkeypatch.setattr(artist_research, "require_permission", lambda *_args: {})
    keys: list[str] = []
    monkeypatch.setattr(
        artist_research,
        "create_task_dedup",
        lambda _task_type, _params, *, dedup_key: keys.append(dedup_key) or "task-1",
    )

    artist_research._queue_research(
        MagicMock(),
        artist,
        artist_research.ArtistBioResearchRequest(language="English"),
    )
    artist_research._queue_research(
        MagicMock(),
        artist,
        artist_research.ArtistBioResearchRequest(language="Spanish"),
    )

    assert keys == [
        "artist-bio-research:artist-uid:english",
        "artist-bio-research:artist-uid:spanish",
    ]


def test_artist_facet_inference_queues_a_manual_analysis_task(monkeypatch):
    from crate.api import artist_research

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

    result = artist_research.infer_artist_facets_by_id(MagicMock(), 7)

    assert result == {"task_id": "facet-task"}
    assert queued["task_type"] == "infer_artist_facets"
    assert queued["params"]["actor_user_id"] == 42
    assert queued["dedup_key"] == "artist-facet-inference:artist-uid"
    # A plain inference reads the catalog only, so it carries no AI acceptance.
    assert "ai_acceptance" not in queued["params"]


def test_artist_facet_inference_shares_active_task(monkeypatch):
    from crate.api import artist_research

    monkeypatch.setattr(
        artist_research, "require_permission", lambda *_args: {"id": 42}
    )
    monkeypatch.setattr(
        artist_research, "create_task_dedup", lambda *_args, **_kw: None
    )
    found = {}

    def find_task(task_type, *, dedup_key):
        found.update(task_type=task_type, dedup_key=dedup_key)
        return "existing-facet-task"

    monkeypatch.setattr(artist_research, "find_active_task_by_type_params", find_task)
    result = artist_research._queue_facet_inference(
        {"id": 42}, {"id": 7, "entity_uid": "artist-uid", "name": "High Vis"}
    )

    assert result == {"task_id": "existing-facet-task"}
    assert found == {
        "task_type": "infer_artist_facets",
        "dedup_key": "artist-facet-inference:artist-uid",
    }


def test_artist_bio_research_status_reports_configured_search_providers(monkeypatch):
    from crate.api import artist_research

    monkeypatch.setenv("TAVILY_API_KEY", "tavily-test-key")
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "brave-test-key")
    monkeypatch.setattr(artist_research, "require_permission", lambda *_args: {})

    result = artist_research.artist_bio_research_status(MagicMock())

    assert result["web_search_provider"] == "Tavily (primary), Brave (fallback)"
    assert result["web_search_providers"] == ["tavily", "brave"]
