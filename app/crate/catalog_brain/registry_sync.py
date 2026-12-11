"""Build the rows of the registry mirror from what crate-brain publishes.

No SQL here: `build_entries` reads the catalog through `BrainClient` and returns
plain rows for `replace_version`. It collects everything before anything is
written and checks `should_stop` between entries, so a failure or a cancel never
leaves a half-written mirror.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

from crate.catalog_brain.client import BrainClient, BrainError

# The nine scene names crate-brain publishes from tags and P135 without review
# (`SCENES` in its `src/merge/taxonomy.py`). Kept here only to mark them in the
# tabs; the catalog is the authority on what is published.
FIXED_SCENES = frozenset(
    {
        "madchester",
        "detroit techno",
        "seattle grunge",
        "east bay punk",
        "bristol trip hop",
        "motown",
        "riot grrrl",
        "new york punk",
        "c86",
    }
)
TOP_ARTISTS = 10
CONFIDENCE_LEVELS = ("low", "medium", "high")


class SyncResult(NamedTuple):
    catalog_version: str
    registry_hash: str | None
    entries: list[dict[str, Any]]
    # `ok`, `unsupported` (the catalog publishes neither labels nor scenes) or
    # `cancelled`.
    status: str


def _top_artists(page: dict[str, Any] | None) -> list[dict[str, Any]]:
    artists = page.get("artists") if page else None
    if not isinstance(artists, list):
        return []
    return [
        {
            key: artist.get(key)
            for key in ("id", "name", "albums", "confidence")
            if key in artist
        }
        for artist in artists[:TOP_ARTISTS]
        if isinstance(artist, dict)
    ]


def _relations(client: BrainClient, slug: str) -> dict[str, int]:
    """Original-disc relations by confidence, from the cumulative totals the
    catalog gives at `low`, `medium` and `high` or better."""
    totals = {
        level: client.label_album_total(slug, role="original", min_confidence=level)
        or 0
        for level in CONFIDENCE_LEVELS
    }
    return {
        "high": totals["high"],
        "medium": max(totals["medium"] - totals["high"], 0),
        "low": max(totals["low"] - totals["medium"], 0),
    }


def _label_entry(client: BrainClient, summary: dict[str, Any]) -> dict[str, Any] | None:
    slug = summary.get("slug")
    if not isinstance(slug, str):
        return None
    detail = client.label(slug) or {}
    name = summary.get("name") or detail.get("name") or slug
    return {
        "kind": "label",
        "entry_key": slug,
        "state": "published",
        "slug": slug,
        "name": name,
        "mark": None,
        "record": {
            "slug": slug,
            "name": name,
            "aliases": detail.get("aliases", summary.get("aliases", [])),
            "mbids": detail.get("mbids", []),
            "discogs_ids": detail.get("discogs_ids", []),
        },
        "evidence": {
            "albums": summary.get("albums", {}),
            "artists": summary.get("artists"),
            "relations": _relations(client, slug),
            "top_artists": _top_artists(client.label_artists(slug, limit=TOP_ARTISTS)),
        },
    }


def _scene_mark(summary: dict[str, Any]) -> str:
    if summary.get("first_year") is not None:
        return "reviewed"
    name = str(summary.get("name") or "").casefold()
    if (
        name in FIXED_SCENES
        or str(summary.get("slug") or "").replace("-", " ") in FIXED_SCENES
    ):
        return "fixed"
    return "tag_only"


def _scene_entry(client: BrainClient, summary: dict[str, Any]) -> dict[str, Any] | None:
    slug = summary.get("slug")
    if not isinstance(slug, str):
        return None
    name = summary.get("name") or slug
    return {
        "kind": "scene",
        "entry_key": slug,
        "state": "published",
        "slug": slug,
        "name": name,
        "mark": _scene_mark(summary),
        "record": {
            "slug": slug,
            "name": name,
            "first_year": summary.get("first_year"),
            "last_year": summary.get("last_year"),
        },
        "evidence": {
            "artists": summary.get("artists"),
            "first_year": summary.get("first_year"),
            "last_year": summary.get("last_year"),
            "top_artists": _top_artists(client.scene_artists(slug, limit=TOP_ARTISTS)),
        },
    }


def build_entries(
    client: BrainClient, *, should_stop: Callable[[], bool]
) -> SyncResult:
    """Every published label and scene of the catalog with its evidence.

    `should_stop` is called before each entry. A catalog that swaps version
    while it is read is a `BrainError` (`bad_response`): the rows would mix
    two versions.
    """
    health = client.health_info()
    version, registry_hash = health.catalog_version, health.registry_hash
    labels, scenes = client.labels(), client.scenes()
    if not labels and not scenes:
        return SyncResult(version, registry_hash, [], "unsupported")
    entries: list[dict[str, Any]] = []
    for summary in labels:
        if should_stop():
            return SyncResult(version, registry_hash, [], "cancelled")
        entry = _label_entry(client, summary)
        if entry is not None:
            entries.append(entry)
    for summary in scenes:
        if should_stop():
            return SyncResult(version, registry_hash, [], "cancelled")
        entry = _scene_entry(client, summary)
        if entry is not None:
            entries.append(entry)
    if client.health() != version:
        raise BrainError("bad_response", "The catalog changed version while syncing")
    return SyncResult(version, registry_hash, entries, "ok")


__all__ = ["FIXED_SCENES", "SyncResult", "build_entries"]
