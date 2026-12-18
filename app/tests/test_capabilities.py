from __future__ import annotations

import pytest

# The test session is an admin, who may upload stem analyses (Smart Mix Stems ST1).
_DECKS_CAPABILITIES = {
    "available": True,
    "min_client_version": "0.1.0",
    "contract_version": 1,
    "features": [
        "library_cursor",
        "profiles_batch",
        "cues",
        "stems",
        "stem_upload",
        "local_refinement",
    ],
}
# With Smart Mix on, the Decks switches (on by default since 2026-11-15) add S5.
_DECKS_CAPABILITIES_WITH_SMART_MIX = {
    **_DECKS_CAPABILITIES,
    "features": [
        "library_cursor",
        "profiles_batch",
        "beatmatch",
        "bass_handoff",
        "long_beatmatch",
        "cues",
        "stems",
        "stem_upload",
        "local_refinement",
    ],
}
# The test database has no local federation node, so search stays canonical.
_FEDERATION_CAPABILITIES = {
    "search_stream": False,
    "results_contract": "crate.federation.results/1",
    "min_query_length": 3,
    "window_ms": 2000,
}


def test_smart_mix_capabilities_default_to_disabled(test_app, monkeypatch):
    monkeypatch.delenv("CRATE_SMART_MIX_ENABLED", raising=False)
    monkeypatch.delenv("CRATE_ANDROID_NATIVE_CROSSFADE_ENABLED", raising=False)
    monkeypatch.delenv("CRATE_ANDROID_BEATMATCH_ENABLED", raising=False)
    monkeypatch.delenv("CRATE_ANDROID_BASS_HANDOFF_ENABLED", raising=False)
    monkeypatch.delenv("CRATE_IOS_BEATMATCH_ENABLED", raising=False)
    monkeypatch.setattr("crate.api.capabilities.stem_uploads_enabled", lambda: True)

    response = test_app.get("/api/capabilities")

    assert response.status_code == 200
    assert response.json() == {
        "smart_mix": {
            "available": False,
            "planner_version": None,
            "planner_versions": [],
            "structure": False,
            "listen_planner_version": None,
            "android_native_crossfade": False,
            "android_beatmatch": False,
            "android_bass_handoff": False,
            "android_long_beatmatch": False,
            "native_beatmatch": False,
            "native_bass_handoff": False,
            "ios_beatmatch": False,
            "ai_assisted": {
                "available": False,
                "provider_kind": None,
                "model_label": None,
                "prompt_version": "sm3-refine-3",
                "typical_latency_ms": None,
                "reason": "smart_mix_unavailable",
            },
            "stems": {"available": False, "playlists": False, "storage": False},
        },
        "vdj": {
            "available": False,
            "min_plugin_version": "1.0.0",
            "max_plugin_version": "1.x",
            "contract_version": "2026-08",
            "profile_schema_version": 1,
            "planner_version": "smart-mix-v2",
            "online_source": False,
            "smart_mix_assistant": False,
            "automation": False,
        },
        "decks": _DECKS_CAPABILITIES,
        "federation": _FEDERATION_CAPABILITIES,
    }


def test_smart_mix_capabilities_support_local_environment_overrides(
    test_app, monkeypatch
):
    monkeypatch.setattr(
        "crate.api.capabilities.get_smart_mix_structure_percent", lambda: None
    )
    # AI Assisted Mixing stays off by default (smart_mix_ai_enabled).
    monkeypatch.setattr(
        "crate.api.capabilities.refinement_gate",
        lambda: {"enabled": False, "available": False, "fingerprint": None},
    )
    monkeypatch.setattr(
        "crate.api.capabilities.get_smart_mix_refinement_latency_ms", lambda: None
    )
    monkeypatch.setenv("CRATE_SMART_MIX_ENABLED", "true")
    monkeypatch.setenv("CRATE_ANDROID_NATIVE_CROSSFADE_ENABLED", "true")
    monkeypatch.setenv("CRATE_ANDROID_BEATMATCH_ENABLED", "true")
    monkeypatch.setenv("CRATE_ANDROID_BASS_HANDOFF_ENABLED", "true")
    monkeypatch.delenv("CRATE_IOS_BEATMATCH_ENABLED", raising=False)
    monkeypatch.delenv("CRATE_LISTEN_SMART_MIX_V3_ENABLED", raising=False)
    monkeypatch.delenv("CRATE_DECKS_BEATMATCH_ENABLED", raising=False)
    monkeypatch.delenv("CRATE_DECKS_BASS_HANDOFF_ENABLED", raising=False)
    monkeypatch.setattr("crate.api.capabilities.stem_uploads_enabled", lambda: True)

    response = test_app.get("/api/capabilities")

    assert response.status_code == 200
    assert response.json() == {
        "smart_mix": {
            "available": True,
            "planner_version": "smart-mix-v2",
            "planner_versions": ["smart-mix-v2", "smart-mix-v3"],
            "structure": False,
            "listen_planner_version": "smart-mix-v2",
            "android_native_crossfade": True,
            "android_beatmatch": True,
            "android_bass_handoff": True,
            "android_long_beatmatch": True,
            "native_beatmatch": True,
            "native_bass_handoff": True,
            "ios_beatmatch": False,
            "ai_assisted": {
                "available": False,
                "provider_kind": None,
                "model_label": None,
                "prompt_version": "sm3-refine-3",
                "typical_latency_ms": None,
                "reason": "disabled",
            },
            "stems": {"available": True, "playlists": True, "storage": False},
        },
        "vdj": {
            "available": False,
            "min_plugin_version": "1.0.0",
            "max_plugin_version": "1.x",
            "contract_version": "2026-08",
            "profile_schema_version": 1,
            "planner_version": "smart-mix-v2",
            "online_source": False,
            "smart_mix_assistant": False,
            "automation": False,
        },
        "decks": _DECKS_CAPABILITIES_WITH_SMART_MIX,
        "federation": _FEDERATION_CAPABILITIES,
    }


def test_bass_handoff_requires_android_beatmatch(test_app, monkeypatch):
    monkeypatch.setenv("CRATE_SMART_MIX_ENABLED", "true")
    monkeypatch.setenv("CRATE_ANDROID_NATIVE_CROSSFADE_ENABLED", "true")
    monkeypatch.delenv("CRATE_ANDROID_BEATMATCH_ENABLED", raising=False)
    monkeypatch.setenv("CRATE_ANDROID_BASS_HANDOFF_ENABLED", "true")

    response = test_app.get("/api/capabilities")

    assert response.json()["smart_mix"]["android_bass_handoff"] is False

    assert response.json()["smart_mix"]["native_bass_handoff"] is False


def _native_flags(test_app, monkeypatch, env: dict[str, bool]) -> dict[str, bool]:
    monkeypatch.setattr(
        "crate.api.capabilities.get_smart_mix_structure_percent", lambda: None
    )
    for name, enabled in env.items():
        if enabled:
            monkeypatch.setenv(name, "true")
        else:
            monkeypatch.delenv(name, raising=False)
    smart_mix = test_app.get("/api/capabilities").json()["smart_mix"]
    return {
        key: smart_mix[key]
        for key in (
            "android_beatmatch",
            "android_bass_handoff",
            "native_beatmatch",
            "native_bass_handoff",
            "ios_beatmatch",
        )
    }


_ALL_NATIVE_SWITCHES = {
    "CRATE_SMART_MIX_ENABLED": True,
    "CRATE_ANDROID_NATIVE_CROSSFADE_ENABLED": True,
    "CRATE_ANDROID_BEATMATCH_ENABLED": True,
    "CRATE_ANDROID_BASS_HANDOFF_ENABLED": True,
    "CRATE_IOS_BEATMATCH_ENABLED": True,
}


@pytest.mark.parametrize(
    ("off", "expected"),
    [
        (
            (),
            {
                "android_beatmatch": True,
                "android_bass_handoff": True,
                "native_beatmatch": True,
                "native_bass_handoff": True,
                "ios_beatmatch": True,
            },
        ),
        (
            ("CRATE_IOS_BEATMATCH_ENABLED",),
            {
                "android_beatmatch": True,
                "android_bass_handoff": True,
                "native_beatmatch": True,
                "native_bass_handoff": True,
                "ios_beatmatch": False,
            },
        ),
        (
            ("CRATE_ANDROID_BASS_HANDOFF_ENABLED",),
            {
                "android_beatmatch": True,
                "android_bass_handoff": False,
                "native_beatmatch": True,
                "native_bass_handoff": False,
                "ios_beatmatch": True,
            },
        ),
        (
            ("CRATE_ANDROID_BEATMATCH_ENABLED",),
            dict.fromkeys(
                (
                    "android_beatmatch",
                    "android_bass_handoff",
                    "native_beatmatch",
                    "native_bass_handoff",
                    "ios_beatmatch",
                ),
                False,
            ),
        ),
        (
            ("CRATE_SMART_MIX_ENABLED",),
            dict.fromkeys(
                (
                    "android_beatmatch",
                    "android_bass_handoff",
                    "native_beatmatch",
                    "native_bass_handoff",
                    "ios_beatmatch",
                ),
                False,
            ),
        ),
    ],
    ids=["all", "no_ios", "no_bass_handoff", "no_native_beatmatch", "smart_mix_off"],
)
def test_native_capabilities_mirror_android_gating(
    test_app, monkeypatch, off, expected
):
    env = {name: name not in off for name in _ALL_NATIVE_SWITCHES}

    assert _native_flags(test_app, monkeypatch, env) == expected
