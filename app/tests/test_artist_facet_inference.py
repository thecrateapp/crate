from crate.artist_facet_inference import infer_artist_facets


def test_inference_normalizes_and_deduplicates_proposal(monkeypatch):
    def fake_ask(*args, **kwargs):
        response_model = args[0]
        return response_model.model_validate(
            {
                "facets": [
                    {
                        "type": "scene",
                        "value": "East Bay Punk",
                        "confidence": "high",
                        "rationale": "The catalog genres align with this established scene.",
                    },
                    {
                        "type": "scene",
                        "value": " east bay punk ",
                        "confidence": "medium",
                        "rationale": "Duplicate proposal.",
                    },
                ],
                "summary": "One supported scene facet.",
            }
        )

    monkeypatch.setattr("crate.llm.ask_structured", fake_ask)
    result = infer_artist_facets(
        artist={"name": "Example", "country": "US"},
        genres=["punk rock"],
        tags=["east bay"],
        ai_call={"actor_id": 9},
    )

    assert result["facets"] == [
        {
            "type": "scene",
            "value": "east bay punk",
            "confidence": "high",
            "rationale": "The catalog genres align with this established scene.",
        }
    ]


def test_worker_infers_from_an_ephemeral_artist_snapshot(monkeypatch):
    from crate.worker_handlers import ai_proposals

    received = {}
    monkeypatch.setattr(
        "crate.ai.consumers.resume_action",
        lambda *args, **kwargs: {"accepted": True},
    )

    def fake_infer(**kwargs):
        received.update(kwargs)
        return {"facets": [], "summary": "No confident facets.", "abstained": True}

    monkeypatch.setattr("crate.artist_facet_inference.infer_artist_facets", fake_infer)
    result = ai_proposals._handle_infer_artist_facets(
        "test-task",
        {
            "artist_snapshot": {"name": "Green Day", "area": "Berkeley, California"},
            "canonical_genres": ["punk rock"],
            "ai_acceptance": {"action_id": "artists.facets.infer"},
        },
        {},
    )

    assert received["artist"]["name"] == "Green Day"
    assert received["genres"] == ["punk rock"]
    assert result["artist_name"] == "Green Day"
    assert result["saved"] is False
