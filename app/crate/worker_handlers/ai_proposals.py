"""Interactive AI proposals that used to run inside HTTP requests (SMQ, SM3-D8).

Each handler resumes the configuration accepted by the API, makes one model
call on the ``ai`` queue and returns the validated proposal as the task result,
which the admin reads through the task events. Applying a proposal rechecks the
actor and the accepted configuration first. Raw prompts and responses are never
stored.

Artist facets ask the catalog (crate-brain) first, from this task and never
from the request: when it answers, its values are the proposal and the model is
asked only for the dimensions the curator wants refined.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from crate.ai.contracts import AIConfigurationError
from crate.catalog_brain.client import BrainError, brain_client
from crate.db.queries.artist_facets import get_curated_artist_facets
from crate.db.queries.catalog_facets import rejected_values
from crate.db.repositories.genres_taxonomy_metadata import set_genre_eq_gains
from crate.db.repositories.library import get_library_artist_by_id
from crate.genre_facets import ARTIST_FACET_DIMENSIONS
from crate.storage_layout import resolve_artist_dir
from crate.worker_handlers import TaskHandler

log = logging.getLogger(__name__)

_EQ_GAIN_LIMIT = 12.0
# The facet inference runs on the `ai` queue (180 s); the catalog gets less.
_CATALOG_TIMEOUT_SECONDS = 10.0
# The service refuses a batch whose item exceeds these (see catalog_brain.engine).
_MAX_CATALOG_ID = 200
_MAX_CATALOG_NAME = 2000


def _failed(error: AIConfigurationError) -> dict:
    return {"status": "failed", "error": error.message, "error_code": error.code}


def _handle_propose_genre_eq(task_id: str, params: dict, config: dict) -> dict:
    del config
    from crate.ai.consumers import resume_action, revalidate_call
    from crate.db.queries.genres import get_genre_detail, get_genre_taxonomy_node_id
    from crate.llm.prompts.eq_preset import generate_eq_preset

    slug = str(params.get("slug") or "").strip().lower()
    if not slug or not get_genre_taxonomy_node_id(slug):
        return {"status": "failed", "error": "Genre not found in taxonomy"}
    try:
        ai_call = resume_action(
            "genres.eq.propose",
            params.get("ai_acceptance"),
            actor_id=params.get("actor_user_id"),
            job_id=task_id,
        )
        detail = get_genre_detail(slug) or {}
        parent_slugs = detail.get("parent_slugs") or []
        result = generate_eq_preset(
            genre_name=slug.replace("-", " ").title(),
            description=detail.get("description"),
            parent_genres=[s.replace("-", " ").title() for s in parent_slugs[:3]],
            ai_call=ai_call,
        )
        gains = [
            max(-_EQ_GAIN_LIMIT, min(_EQ_GAIN_LIMIT, round(float(gain), 1)))
            for gain in result.gains
        ]
        applied = False
        if params.get("apply"):
            revalidate_call(ai_call)
            set_genre_eq_gains(slug, gains, reasoning=result.reasoning)
            applied = True
    except AIConfigurationError as error:
        return _failed(error)
    if applied:
        from crate.api.cache_events import broadcast_invalidation
        from crate.genre_taxonomy import invalidate_runtime_taxonomy_cache

        invalidate_runtime_taxonomy_cache(broadcast=True)
        try:
            broadcast_invalidation("library", "home", "curation", f"genre:{slug}")
        except Exception:
            log.debug("Genre EQ invalidation broadcast failed", exc_info=True)
    return {
        "slug": slug,
        "gains": gains,
        "reasoning": result.reasoning,
        "applied": applied,
    }


def _handle_generate_playlist_description(
    task_id: str, params: dict, config: dict
) -> dict:
    del config
    from crate.ai.consumers import resume_action, revalidate_call
    from crate.db.repositories.playlists import (
        get_playlist,
        get_playlist_tracks,
        update_playlist,
    )
    from crate.llm.prompts.playlist_description import generate_playlist_description

    try:
        playlist_id = int(params["playlist_id"])
    except (KeyError, TypeError, ValueError):
        return {"status": "failed", "error": "Playlist is required"}
    playlist = get_playlist(playlist_id)
    if not playlist or playlist.get("scope") != "system":
        return {"status": "failed", "error": "System playlist not found"}
    rules = params.get("smart_rules")
    if rules is None:
        rules = playlist.get("smart_rules")
    try:
        ai_call = resume_action(
            "playlists.description.generate",
            params.get("ai_acceptance"),
            actor_id=params.get("actor_user_id"),
            job_id=task_id,
        )
        response = generate_playlist_description(
            name=playlist.get("name") or "Untitled playlist",
            category=playlist.get("category"),
            smart_rules=rules,
            tracks=get_playlist_tracks(playlist_id)[:60],
            ai_call=ai_call,
        )
        applied = False
        if params.get("apply"):
            revalidate_call(ai_call)
            update_playlist(playlist_id, description=response.description)
            applied = True
    except AIConfigurationError as error:
        return _failed(error)
    return {
        "playlist_id": playlist_id,
        "description": response.description,
        "applied": applied,
    }


def _handle_propose_genre_taxonomy_node(
    task_id: str, params: dict, config: dict
) -> dict:
    del config
    from crate.ai.consumers import resume_action
    from crate.genre_taxonomy_proposals import build_genre_taxonomy_node_proposal

    slug = str(params.get("slug") or "").strip().lower()
    if not slug:
        return {"status": "failed", "error": "Genre not found"}
    try:
        ai_call = resume_action(
            "genres.taxonomy.propose",
            params.get("ai_acceptance"),
            actor_id=params.get("actor_user_id"),
            job_id=task_id,
        )
        # The builder revalidates the accepted call before returning.
        proposal = build_genre_taxonomy_node_proposal(
            slug, ai_call=ai_call, facet_intent=params.get("facet_intent") is True
        )
    except AIConfigurationError as error:
        return _failed(error)
    if not proposal.get("ok"):
        return {
            "status": "failed",
            "error": "Genre not found",
            "reason": proposal.get("reason"),
        }
    return proposal


def _handle_refine_music_path(task_id: str, params: dict, config: dict) -> dict:
    del config
    from crate.music_paths import refine_stored_music_path

    try:
        arguments = {
            "path_id": int(params["path_id"]),
            "user_id": int(params["user_id"]),
            "revision": int(params["revision"]),
            "selection_seed": str(params["selection_seed"]),
            "planned_at": str(params["planned_at"]),
            "previous_track_ids": list(params.get("previous_track_ids") or []),
            "previous_song_keys": list(params.get("previous_song_keys") or []),
        }
    except (KeyError, TypeError, ValueError):
        return {"status": "failed", "error": "Invalid refinement task parameters"}
    return refine_stored_music_path(
        **arguments, ai_acceptance=params.get("ai_acceptance"), job_id=task_id
    )


def _handle_analyze_artist_hero_candidate(
    task_id: str, params: dict, config: dict
) -> dict:
    """Analyze one signed hero candidate; the result is the visual analysis."""
    from crate.ai.consumers import resume_action
    from crate.artist_hero_candidates import (
        analyze_candidate_image,
        load_candidate_content,
    )

    try:
        artist_id = int(params["artist_id"])
    except (KeyError, TypeError, ValueError):
        return {"status": "failed", "error": "Artist is required"}
    artist = get_library_artist_by_id(artist_id)
    if not artist:
        return {"status": "failed", "error": "Artist not found"}
    library = Path(config["library_path"]).resolve()
    artist_dir = resolve_artist_dir(
        library,
        artist,
        fallback_name=str(artist.get("name") or ""),
        existing_only=True,
    )
    if not artist_dir or not artist_dir.is_dir():
        return {"status": "failed", "error": "Artist directory not found"}
    artist_dir = artist_dir.resolve()
    if not artist_dir.is_relative_to(library):
        return {"status": "failed", "error": "Artist directory is outside the library"}
    try:
        # Stale or revoked acceptances fail here, before any download.
        ai_call = resume_action(
            "artwork.hero.analyze",
            params.get("ai_acceptance"),
            actor_id=params.get("actor_user_id"),
            job_id=task_id,
        )
        loaded = load_candidate_content(
            str(params.get("candidate") or ""),
            artist_id=artist_id,
            artist_dir=artist_dir,
        )
        if loaded is None:
            return {"status": "failed", "error": "Candidate not found"}
        analysis = analyze_candidate_image(loaded[0], ai_call=ai_call)
    except AIConfigurationError as error:
        return _failed(error)
    return analysis.model_dump(mode="json")


def _refine_dimensions(raw: object) -> list[str] | None:
    """The dimensions to refine, in display order; None for a plain inference.

    Raises ValueError unless `raw` is None or a non-empty list of dimensions.
    """
    from crate.artist_facet_inference import DIMENSION_ORDER

    if raw is None:
        return None
    if (
        not isinstance(raw, list)
        or not raw
        or any(dimension not in ARTIST_FACET_DIMENSIONS for dimension in raw)
    ):
        raise ValueError("Unknown facet dimension")
    return [dimension for dimension in DIMENSION_ORDER if dimension in raw]


def _catalog_answer(artist: Mapping[str, Any]) -> dict[str, Any] | None:
    """The catalog's review block for a library artist, or None when there is no
    usable answer: no artist id or MBID, no catalog configured, the catalog
    failed or could not be reached, the artist was not found or was found under
    another name, or the answer had no catalog version or no facet data.

    One `POST /v1/artists/batch` for this artist only. Values a curator
    rejected before are left out.
    """
    from crate.artist_facet_inference import catalog_review

    artist_id = artist.get("id")
    mbid = str(artist.get("mbid") or "").strip()
    name = str(artist.get("name") or "")
    if (
        not isinstance(artist_id, int)
        or not mbid
        or len(mbid) > _MAX_CATALOG_ID
        or not name.strip()
        or len(name) > _MAX_CATALOG_NAME
    ):
        return None
    try:
        client = brain_client(timeout=_CATALOG_TIMEOUT_SECONDS)
        if client is None:
            return None
        with client:
            answer = client.artists_batch([(mbid, name)])
    except (BrainError, httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        # The review simply has no catalog values; the curator may refine.
        log.info(
            "Catalog not used for artist %s facets: %s",
            artist_id,
            getattr(error, "code", type(error).__name__),
        )
        return None
    result = answer.results[0] if answer.results else None
    if (
        result is None
        or not result.found
        or result.name_match is False
        or not result.has_facet_data
        or not answer.catalog_version
    ):
        return None
    rejected = rejected_values([artist_id]).get(artist_id, set())
    return catalog_review(
        result.facet_values, version=answer.catalog_version, rejected=rejected
    )


# `ArtistFacetApproval.rationale` max length.
_MAX_RATIONALE = 240


def _curated(artist: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The facets a person already approved for a library artist, as the review
    shows them (`type`/`value`, like the candidates); none for a snapshot.

    The review lists them so that approving, which replaces the artist's whole
    facet set, never drops one the curator did not see.
    """
    artist_id = artist.get("id")
    if not isinstance(artist_id, int):
        return []
    return [
        {
            "type": row["dimension"],
            "value": row["name"],
            "slug": row["slug"],
            "confidence": row["confidence"],
            # Merged facets join rationales unclipped; an approval takes at
            # most 240 characters, and keeps the stored rationale anyway.
            "rationale": (row["rationale"] or "")[:_MAX_RATIONALE],
            "provenance": row["provenance"],
            "provenance_model": row["provenance_model"],
        }
        for row in get_curated_artist_facets(artist_id)
    ]


def _handle_infer_artist_facets(task_id: str, params: dict, config: dict) -> dict:
    """Propose facets for one artist; nothing is saved until a curator approves.

    A plain request reads the catalog and never calls the model. Only a
    refinement does, for the dimensions the curator asked about, with the
    catalog's values as data and entity membership checked against the
    vocabulary; a refinement the catalog already covers skips the model too.
    """
    del config
    from crate.ai.consumers import resume_action
    from crate.artist_facet_inference import (
        ai_candidates,
        catalog_candidates,
        infer_artist_facets,
        no_catalog,
    )
    from crate.db.queries.browse_artist_genres import (
        get_artist_canonical_genres_by_name,
    )
    from crate.db.queries.entities import get_artist_entity_facts, vocabulary

    try:
        refine = _refine_dimensions(params.get("refine"))
    except ValueError:
        return {"status": "failed", "error": "Unknown facet dimension to refine"}
    artist_snapshot = params.get("artist_snapshot")
    if isinstance(artist_snapshot, dict):
        artist = {
            key: artist_snapshot.get(key)
            for key in (
                "name",
                "artist_type",
                "country",
                "area",
                "formed",
                "ended",
                "mbid",
                "tags_json",
            )
        }
        if not str(artist.get("name") or "").strip():
            return {"status": "failed", "error": "Artist name is required"}
        supplied_genres = params.get("canonical_genres")
        genres = supplied_genres if isinstance(supplied_genres, list) else []
    else:
        artist_id = params.get("artist_id")
        artist = get_library_artist_by_id(int(artist_id)) if artist_id else None
        if not artist and params.get("artist_entity_uid"):
            from crate.db.repositories.library import get_library_artist_by_entity_uid

            artist = get_library_artist_by_entity_uid(str(params["artist_entity_uid"]))
        genres = None
    if not artist:
        return {"status": "failed", "error": "Artist not found"}
    name = str(artist.get("name") or "")
    # A snapshot has no library id, so it never reaches the catalog.
    catalog = _catalog_answer(artist) or no_catalog()
    from_catalog = catalog_candidates(catalog)
    curated = _curated(artist)
    # The model runs only on an explicit refinement. A plain inference reads the
    # catalog and stops, whether or not the catalog answered: a curator who wants
    # the AI for what the catalog lacks asks for it with a click.
    if not refine or (
        catalog["available"]
        and set(refine) <= {"era", "origin"}
        and set(refine) <= set(catalog["covered"])
    ):
        return {
            "artist_name": name,
            "facets": from_catalog,
            "summary": "",
            "abstained": False,
            "model": None,
            "catalog": catalog,
            "curated": curated,
            "refine": refine,
            "scenes": [item for item in from_catalog if item["type"] == "scene"],
            "labels": [item for item in from_catalog if item["type"] == "label"],
            "unsupported": [],
            "saved": False,
        }
    try:
        ai_call = resume_action(
            "artists.facets.infer",
            params.get("ai_acceptance"),
            actor_id=params.get("actor_user_id"),
            job_id=task_id,
        )
        tags = artist.get("tags_json") or []
        if isinstance(tags, str):
            try:
                import json

                tags = json.loads(tags)
            except (TypeError, ValueError):
                tags = []
        if isinstance(tags, dict):
            tags = [
                str(tag)
                for values in tags.values()
                if isinstance(values, list)
                for tag in values
            ]
        if not isinstance(tags, list):
            tags = []
        if genres is None:
            genres = get_artist_canonical_genres_by_name(name, limit=30)
        genres = [
            str(value) for value in genres if isinstance(value, (str, int, float))
        ]
        artist_id = artist.get("id")
        entity_facts = (
            get_artist_entity_facts(artist_id) if isinstance(artist_id, int) else {}
        )
        proposal = infer_artist_facets(
            artist=dict(artist),
            genres=[str(value) for value in genres],
            tags=[str(value) for value in tags if isinstance(value, (str, int, float))],
            ai_call=ai_call,
            dimensions=refine,
            catalog_values=catalog["values"] if catalog["available"] else None,
            vocabulary=vocabulary(),
            artist_entities=entity_facts,
        )
    except AIConfigurationError as error:
        return _failed(error)
    accepted = from_catalog + ai_candidates(
        proposal.get("facets") or [], catalog=catalog
    )
    return {
        "artist_name": name,
        **proposal,
        "facets": accepted,
        "scenes": [item for item in accepted if item["type"] == "scene"],
        "labels": [item for item in accepted if item["type"] == "label"],
        "artist_entities": entity_facts,
        "catalog": catalog,
        "curated": curated,
        "refine": refine,
        "saved": False,
    }


AI_PROPOSAL_TASK_HANDLERS: dict[str, TaskHandler] = {
    "propose_genre_eq": _handle_propose_genre_eq,
    "generate_playlist_description": _handle_generate_playlist_description,
    "propose_genre_taxonomy_node": _handle_propose_genre_taxonomy_node,
    "refine_music_path": _handle_refine_music_path,
    "analyze_artist_hero_candidate": _handle_analyze_artist_hero_candidate,
    "infer_artist_facets": _handle_infer_artist_facets,
}
