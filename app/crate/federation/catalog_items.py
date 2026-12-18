"""Manifest item shaping shared by ``/catalog/manifest`` and the snapshot worker."""

from __future__ import annotations

import functools
import json as _json
import re
import time
from collections.abc import Mapping
from typing import Any

from crate.federation.catalog_scope import (
    catalog_policy_allows_item,
    catalog_scope_allows_item,
)
from crate.release_types import classify_release


def shape_manifest_item(
    row: Mapping[str, Any], *, policy: dict[str, Any], include_genres: bool
) -> dict[str, Any] | None:
    """Shape one manifest row; None when the policy rejects it."""
    item = dict(row)
    item["entity_uid"] = item["remote_entity_uid"]
    if item["entity_type"] == "album":
        item["release_category"] = classify_release(
            primary_type=item.get("release_group_primary_type"),
            secondary_types=list(item.get("release_group_secondary_types") or []),
            title=str(item.get("title") or ""),
        )
    if include_genres and catalog_scope_allows_item(
        item, policy.get("_genre_scope") or {}
    ):
        item["genres"] = _manifest_genres(item)
        item["genre_assertions"] = _manifest_genre_assertions(item)
    _normalize_manifest_audio(item)
    _normalize_manifest_quality(item)
    item["facets"] = _manifest_facets(item)
    if not catalog_policy_allows_item(item, policy):
        return None
    item.pop("_share_scope", None)
    item.pop("updated_at", None)
    item.pop("has_photo", None)
    item.pop("has_cover", None)
    item.pop("genres_json", None)
    item.pop("genre", None)
    return item


_GENRE_SPLIT_RE = re.compile(r"[;,]")
_MANIFEST_AUDIO_KEYS = (
    "bpm",
    "energy",
    "danceability",
    "valence",
    "acousticness",
    "instrumentalness",
)


def _normalize_manifest_audio(item: dict[str, Any]) -> None:
    for key in _MANIFEST_AUDIO_KEYS:
        value = item.get(key)
        if value is None:
            item.pop(key, None)
            continue
        try:
            item[key] = float(value)
        except (TypeError, ValueError):
            item.pop(key, None)


def _normalize_manifest_quality(item: dict[str, Any]) -> None:
    fmt = str(item.get("format") or "").strip().lower()
    if fmt:
        item["format"] = fmt
    else:
        item.pop("format", None)

    for key in ("bitrate", "sample_rate", "bit_depth", "size_bytes"):
        value = item.get(key)
        if value is None:
            item.pop(key, None)
            continue
        try:
            normalized = int(value)
        except (TypeError, ValueError):
            item.pop(key, None)
            continue
        if normalized <= 0:
            item.pop(key, None)
            continue
        item[key] = normalized


def _manifest_genres(item: dict[str, Any]) -> list[str]:
    genres = item.get("genres_json")
    if isinstance(genres, str):
        try:
            genres = _json.loads(genres)
        except (ValueError, RecursionError):
            genres = []

    values: list[str] = []
    seen: set[str] = set()
    if isinstance(genres, list):
        for value in genres:
            _append_manifest_genre(values, seen, value)
    _append_manifest_genre(values, seen, item.get("genre"))
    return values


def _append_manifest_genre(values: list[str], seen: set[str], value: Any) -> None:
    if isinstance(value, dict):
        value = value.get("raw_label") or value.get("label") or value.get("name")
    if value is None:
        return
    for part in _GENRE_SPLIT_RE.split(str(value)):
        genre = part.strip().lower()
        if not genre or genre in seen:
            continue
        seen.add(genre)
        values.append(genre)


@functools.lru_cache(maxsize=1)
def _core_taxonomy() -> tuple[dict[str, str], frozenset[str]]:
    """The shipped core taxonomy's identity (id, version, digest) and slugs.

    Built once per process: the core taxonomy is static data compiled into
    the image (``crate.genre_taxonomy._GENRE_DEFINITIONS``, frozen
    dataclasses in a module-level tuple, never node-local overlays), so it
    cannot change without a restart. The signed-release check the full
    descriptor runs is not needed here: only id, version and digest are
    published, and they come from the static payload.
    """
    from crate.genre_taxonomy import get_core_taxonomy_descriptor

    descriptor = get_core_taxonomy_descriptor(include_release=False)
    identity = {
        "id": str(descriptor["taxonomy_id"]),
        "version": str(descriptor["version"]),
        "digest": str(descriptor["digest"]),
    }
    return identity, frozenset(genre["slug"] for genre in descriptor["genres"])


def _manifest_genre_assertions(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose typed core taxonomy evidence alongside legacy ``genres``."""
    from crate.genre_taxonomy import (
        core_genre_uid,
        resolve_static_genre_slug,
        split_genre_names,
    )

    taxonomy, known_slugs = _core_taxonomy()
    raw_values = item.get("genres_json")
    if isinstance(raw_values, str):
        try:
            raw_values = _json.loads(raw_values)
        except ValueError:
            raw_values = []
    candidates: list[dict[str, Any]] = []
    if isinstance(raw_values, list):
        for value in raw_values:
            if isinstance(value, dict):
                candidates.append(value)
            else:
                candidates.append({"raw_label": value})
    for value in split_genre_names(str(item.get("genre") or "")):
        candidates.append({"raw_label": value})

    assertions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in candidates:
        raw_label = str(candidate.get("raw_label") or "").strip().lower()
        if not raw_label or raw_label in seen:
            continue
        seen.add(raw_label)
        canonical_slug = resolve_static_genre_slug(raw_label)
        assertion: dict[str, Any] = {
            "raw_label": raw_label,
            "weight": _manifest_genre_weight(candidate.get("weight")),
            "confidence": 1.0,
            "is_direct": True,
        }
        if canonical_slug and canonical_slug in known_slugs:
            assertion.update(
                {
                    "global_genre_uid": core_genre_uid(canonical_slug),
                    "canonical_slug": canonical_slug,
                    "taxonomy": dict(taxonomy),
                }
            )
        assertions.append(assertion)
    return assertions


def _manifest_genre_weight(value: Any) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 1.0


def _manifest_facets(item: dict[str, Any]) -> dict[str, dict[str, Any]]:
    entity_type = str(item.get("entity_type") or "")
    revision = _manifest_revision(item)

    if entity_type == "artist":
        has_photo = bool(item.get("has_photo"))
        return {
            "metadata": _facet(True, revision),
            "artist_info": _facet(True, revision),
            "artist_background": _facet(has_photo, revision),
            "artist_photo": _facet(has_photo, revision),
            "artist_shows": _facet(False, revision),
        }
    if entity_type == "album":
        has_cover = bool(item.get("has_cover"))
        return {
            "metadata": _facet(True, revision),
            "album_detail": _facet(True, revision),
            "album_artwork": _facet(has_cover, revision),
        }
    if entity_type == "track":
        return {
            "metadata": _facet(True, revision),
            "track_info": _facet(True, revision),
            "track_analysis": _facet(False, revision),
            "playback": _facet(True, revision),
        }
    return {"metadata": _facet(True, revision)}


def _facet(available: bool, revision: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"available": bool(available)}
    if revision:
        payload["revision"] = revision
    return payload


def _manifest_revision(item: dict[str, Any]) -> str:
    updated_at = item.get("updated_at")
    isoformat = getattr(updated_at, "isoformat", None)
    if callable(isoformat):
        return str(isoformat())
    return str(int(time.time()))


__all__ = ["shape_manifest_item"]
