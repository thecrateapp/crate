"""The catalog facet policy over the `settings` table.

No database: `get_setting` and `set_setting` are replaced by a dict at the
import site of the policy module.
"""

from __future__ import annotations

import pytest

from crate.catalog_brain import policy as policy_module
from crate.catalog_brain.policy import (
    DEFAULT_MIN_CONFIDENCE,
    DEFAULT_MODE,
    DIMENSIONS,
    TRIGGERS,
    Policy,
    allowed,
    load_policy,
    save_policy,
)
from crate.genre_facets import ARTIST_FACET_DIMENSIONS


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    store: dict[str, str] = {}
    monkeypatch.setattr(
        policy_module, "get_setting", lambda key, default=None: store.get(key, default)
    )
    monkeypatch.setattr(
        policy_module, "set_setting", lambda key, value: store.__setitem__(key, value)
    )
    return store


def _policy(
    min_confidence: dict[str, str] | None = None, modes: dict[str, str] | None = None
) -> Policy:
    return Policy(
        min_confidence={d: DEFAULT_MIN_CONFIDENCE for d in DIMENSIONS}
        | (min_confidence or {}),
        modes={t: DEFAULT_MODE for t in TRIGGERS} | (modes or {}),
    )


def test_defaults_are_medium_and_auto(settings: dict[str, str]) -> None:
    policy = load_policy()
    assert DIMENSIONS == ARTIST_FACET_DIMENSIONS
    assert set(TRIGGERS) == {"sweep", "refresh", "enrichment"}
    assert dict(policy.min_confidence) == {d: "medium" for d in ARTIST_FACET_DIMENSIONS}
    assert dict(policy.modes) == {
        "sweep": "auto",
        "refresh": "auto",
        "enrichment": "auto",
    }
    assert settings == {}


def test_allowed_expands_levels() -> None:
    policy = _policy({"origin": "medium", "era": "high", "scene": "low"})
    levels = allowed(policy)
    assert levels["origin"] == {"high", "medium"}
    assert levels["era"] == {"high"}
    assert levels["scene"] == {"high", "medium", "low"}
    assert levels["label"] == {"high", "medium"}
    assert set(levels) == set(ARTIST_FACET_DIMENSIONS)


def test_invalid_values_are_rejected(settings: dict[str, str]) -> None:
    bad = [
        _policy({"origin": "certain"}),
        _policy(modes={"sweep": "manual"}),
        Policy(min_confidence={"version": "high"}, modes={}),
        Policy(min_confidence={}, modes={"nightly": "auto"}),
    ]
    for policy in bad:
        with pytest.raises(ValueError):
            save_policy(policy)
    assert settings == {}


def test_invalid_stored_values_fall_back_to_defaults(
    settings: dict[str, str],
) -> None:
    settings["catalog_facets.min_confidence.origin"] = "certain"
    settings["catalog_facets.min_confidence.era"] = "high"
    settings["catalog_facets.mode.sweep"] = "whenever"
    settings["catalog_facets.mode.refresh"] = "review"
    policy = load_policy()
    assert policy.min_confidence["origin"] == "medium"
    assert policy.min_confidence["era"] == "high"
    assert policy.modes["sweep"] == "auto"
    assert policy.modes["refresh"] == "review"


def test_round_trip(settings: dict[str, str]) -> None:
    policy = _policy(
        {"origin": "high", "label": "low"}, {"sweep": "review", "enrichment": "review"}
    )
    save_policy(policy)
    assert len(settings) == 7
    assert settings["catalog_facets.min_confidence.origin"] == "high"
    assert settings["catalog_facets.mode.sweep"] == "review"
    loaded = load_policy()
    assert dict(loaded.min_confidence) == dict(policy.min_confidence)
    assert dict(loaded.modes) == dict(policy.modes)
