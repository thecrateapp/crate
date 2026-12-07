"""Which catalog facet values Crate applies, and when.

Per dimension, the lowest confidence that counts as active; per trigger, whether
values are applied on the spot (`auto`) or stop at a previewed batch (`review`).
Stored in the `settings` table. Pure apart from those reads and writes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

from crate.db.cache_settings import get_setting, set_setting
from crate.genre_facets import CATALOG_ARTIST_FACET_DIMENSIONS

DIMENSIONS: tuple[str, ...] = CATALOG_ARTIST_FACET_DIMENSIONS
TRIGGERS: tuple[str, ...] = ("sweep", "refresh", "enrichment")
# Lowest confidence first.
CONFIDENCE_ORDER: tuple[str, ...] = ("low", "medium", "high")
MODES: tuple[str, ...] = ("auto", "review")
DEFAULT_MIN_CONFIDENCE = "medium"
DEFAULT_MODE = "auto"

MIN_CONFIDENCE_KEY_PREFIX = "catalog_facets.min_confidence."
MODE_KEY_PREFIX = "catalog_facets.mode."


class Policy(NamedTuple):
    min_confidence: Mapping[str, str]
    modes: Mapping[str, str]


def _read(key: str, valid: tuple[str, ...], default: str) -> str:
    value = get_setting(key, default)
    return value if value in valid else default


def load_policy() -> Policy:
    """The stored policy; a missing or invalid value falls back to its default."""
    return Policy(
        min_confidence={
            dimension: _read(
                MIN_CONFIDENCE_KEY_PREFIX + dimension,
                CONFIDENCE_ORDER,
                DEFAULT_MIN_CONFIDENCE,
            )
            for dimension in DIMENSIONS
        },
        modes={
            trigger: _read(MODE_KEY_PREFIX + trigger, MODES, DEFAULT_MODE)
            for trigger in TRIGGERS
        },
    )


def _validated(policy: Policy) -> dict[str, str]:
    """Every settings key and value of `policy`, or ValueError. Writes nothing."""
    if set(policy.min_confidence) != set(DIMENSIONS):
        raise ValueError("min_confidence must name exactly the artist facet dimensions")
    if set(policy.modes) != set(TRIGGERS):
        raise ValueError("modes must name exactly the catalog triggers")
    entries: dict[str, str] = {}
    for dimension, level in policy.min_confidence.items():
        if level not in CONFIDENCE_ORDER:
            raise ValueError(f"Invalid confidence for {dimension}")
        entries[MIN_CONFIDENCE_KEY_PREFIX + dimension] = level
    for trigger, mode in policy.modes.items():
        if mode not in MODES:
            raise ValueError(f"Invalid mode for {trigger}")
        entries[MODE_KEY_PREFIX + trigger] = mode
    return entries


def save_policy(policy: Policy) -> None:
    """Store `policy` whole. Raises ValueError, writing nothing, if any part of it
    is unknown or invalid, or if a dimension or trigger is missing."""
    for key, value in _validated(policy).items():
        set_setting(key, value)


def allowed(policy: Policy) -> dict[str, set[str]]:
    """Per dimension, the confidences that count as active: the minimum and above."""
    return {
        dimension: set(CONFIDENCE_ORDER[CONFIDENCE_ORDER.index(level) :])
        for dimension, level in policy.min_confidence.items()
    }


__all__ = [
    "CONFIDENCE_ORDER",
    "DEFAULT_MIN_CONFIDENCE",
    "DEFAULT_MODE",
    "DIMENSIONS",
    "MODES",
    "TRIGGERS",
    "Policy",
    "allowed",
    "load_policy",
    "save_policy",
]
