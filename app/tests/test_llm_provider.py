from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from tests.compose_yaml import load_compose


ROOT = Path(__file__).resolve().parents[2]


def _settings_default(key: str, default: str | None = None) -> str | None:
    return default


def test_get_config_auto_selects_gemini_when_key_exists(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AUDIOMUSE_GEMINI_API_KEY", "test-key")

    with patch("crate.db.cache_settings.get_setting", side_effect=_settings_default):
        from crate.llm.provider import get_config

        config = get_config()

    assert config["provider"] == "gemini"
    assert config["model"] == "gemini/gemini-2.5-flash"


def test_get_config_respects_explicit_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama/custom")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    with patch("crate.db.cache_settings.get_setting", side_effect=_settings_default):
        from crate.llm.provider import get_config

        config = get_config()

    assert config["provider"] == "ollama"
    assert config["model"] == "ollama/custom"


def test_compose_stacks_do_not_embed_ollama():
    for path in sorted(ROOT.glob("docker-compose*.yaml")):
        source = path.read_text()
        compose = load_compose(source) or {}
        services = compose.get("services") or {}
        volumes = compose.get("volumes") or {}

        assert "ollama" not in services, path.name
        assert not any(
            str(service.get("image", "")).startswith("ollama/")
            for service in services.values()
        ), path.name
        assert not any(
            "ollama" in (service.get("depends_on") or {})
            for service in services.values()
        ), path.name
        assert not any("ollama" in str(name).lower() for name in volumes), path.name
        assert "http://ollama:11434" not in source, path.name
        assert "${LLM_PROVIDER:-ollama" not in source, path.name


def test_llm_status_requires_cloud_provider_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini/gemini-2.5-flash")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("AUDIOMUSE_GEMINI_API_KEY", raising=False)

    from crate.api import admin_metrics

    monkeypatch.setattr(
        admin_metrics, "_require_llm_status_viewer", lambda request: {"id": 1}
    )
    monkeypatch.setattr(admin_metrics, "require_permission", lambda *a: {})
    from crate.ai import configuration

    monkeypatch.setattr(
        configuration,
        "get_action_configuration",
        lambda action: {
            "mode": "legacy",
            "provider": "gemini",
            "model_id": "gemini-2.5-flash",
            "config_fingerprint": "accepted",
        },
    )
    result = admin_metrics.llm_status(cast(Any, object()))
    assert all(not action["available"] for action in result["actions"].values())
    assert (
        result["actions"]["artists.bio.research"]["error_code"]
        == "AI_CREDENTIAL_REQUIRED"
    )


def test_structured_public_action_routing_and_legacy_recursion_guard(monkeypatch):
    import pytest
    from pydantic import BaseModel
    from crate.llm import provider
    from crate.ai import runtime

    class Answer(BaseModel):
        ok: bool

    calls = []

    def execute(action, response_model, prompt, **kwargs):
        calls.append((action, kwargs))
        return response_model(ok=True)

    monkeypatch.setattr(runtime, "execute_structured", execute)
    assert provider.ask_structured(
        Answer, "text", action_id="genres.eq.propose", job_id="job"
    ).ok
    assert provider.ask_image_structured(
        Answer,
        "image",
        image=b"image",
        media_type="image/png",
        action_id="artwork.hero.analyze",
    ).ok
    assert calls[0][1]["job_id"] == "job"
    assert calls[1][1]["image"] == b"image"
    with pytest.raises(ValueError, match="recurse"):
        provider.ask_structured(
            Answer, "text", action_id="genres.eq.propose", _injected={}
        )


def test_legacy_sdk_native_timeout_is_pinned_or_explicitly_unavailable(monkeypatch):
    import sys
    from types import SimpleNamespace
    from crate.llm.provider import legacy_native_timeout

    assert legacy_native_timeout("gemini/model") == (60.0, None)
    assert legacy_native_timeout("gemini/model", image=True) == (90.0, None)
    assert legacy_native_timeout("ollama/model") == (300.0, None)
    monkeypatch.setitem(sys.modules, "litellm", SimpleNamespace(request_timeout=600))
    assert legacy_native_timeout("anthropic/model") == (600.0, None)
    monkeypatch.setitem(
        sys.modules, "litellm", SimpleNamespace(request_timeout=float("inf"))
    )
    assert legacy_native_timeout("anthropic/model") == (
        None,
        "AI_LEGACY_LIMITS_UNKNOWN",
    )
    monkeypatch.setitem(sys.modules, "litellm", None)
    assert legacy_native_timeout("anthropic/model") == (
        None,
        "AI_LEGACY_SDK_UNAVAILABLE",
    )
