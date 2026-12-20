"""Scene and label description drafts and refinements, artist inference and sweeps."""

from __future__ import annotations

from dataclasses import asdict

from crate.ai.consumers import accept_action, resume_action
from crate.ai.contracts import AIConfigurationError
from crate.db.jobs.entity_enrichment import (
    apply_vocabulary_matches,
    artist_ids_without_entities,
    get_entity_description_context,
    has_new_artist_entity_task,
)
from crate.db.repositories.settings import get_setting
from crate.db.repositories.tasks import create_task_dedup
from crate.llm.prompts.entity_description import (
    ENTITY_DESCRIPTION_ACTIONS,
    EntityDescriptionDraft,
    build_entity_description_prompt,
)
from crate.worker_handlers import TaskHandler, is_cancelled

ARTIST_ACTION = "artists.facets.infer"
_BUDGET = frozenset({"AI_DAILY_CALL_LIMIT", "AI_DAILY_TOKEN_LIMIT"})
_APPLY_SETTING = "entities.ai_apply_mode"


def entities_apply_mode() -> str:
    mode = get_setting(_APPLY_SETTING, "review")
    return mode if mode in ("off", "review", "auto") else "review"


def _queue_artist(
    artist_id: int, trigger: str, acceptance: dict, actor_id=None
) -> str | None:
    return create_task_dedup(
        "infer_entity_artist",
        {
            "artist_id": artist_id,
            "trigger": trigger,
            "refine": ["scene", "label"],
            "ai_acceptance": acceptance,
            "actor_user_id": actor_id,
        },
        dedup_key=f"artist-entities:{artist_id}",
    )


def process_new_artist_entities(artist_id: int) -> str:
    if entities_apply_mode() == "off":
        return "off"
    if has_new_artist_entity_task(artist_id):
        return "already_processed"
    try:
        accepted = accept_action(ARTIST_ACTION)
    except AIConfigurationError as error:
        return "deferred" if error.code in _BUDGET else "not_configured"
    return (
        "queued" if _queue_artist(artist_id, "new_artist", accepted) else "deduplicated"
    )


def _handle_infer_entity_artist(task_id: str, params: dict, config: dict) -> dict:
    from crate.api.cache_events import broadcast_invalidation
    from crate.worker_handlers.ai_proposals import _handle_infer_artist_facets

    trigger = params.get("trigger")
    if trigger not in ("new_artist", "sweep"):
        return {"error": "Unknown entity inference trigger"}
    mode = entities_apply_mode()
    if trigger == "new_artist" and mode == "off":
        return {"status": "skipped", "reason": "off"}
    result = _handle_infer_artist_facets(
        task_id, {**params, "refine": ["scene", "label"]}, config
    )
    if result.get("error_code") in _BUDGET:
        return {"status": "deferred", "reason": result["error_code"], "saved": False}
    if result.get("error") or mode != "auto" or not result.get("model"):
        return result
    artist_id = int(params["artist_id"])
    applied = apply_vocabulary_matches(
        artist_id,
        [*result.get("scenes", []), *result.get("labels", [])],
        model=result["model"],
    )
    if applied:
        broadcast_invalidation("library", "browse:artists", f"artist:{artist_id}")
    return {**result, "saved": bool(applied), "applied": applied}


def _handle_sweep_entity_artists(task_id: str, params: dict, config: dict) -> dict:
    del config
    acceptance = params.get("ai_acceptance")
    if not isinstance(acceptance, dict):
        return {"error": "Entity enrichment requires accepted AI settings"}
    limit = min(max(int(params.get("limit", 50)), 1), 200)
    queued = deduplicated = 0
    for artist_id in artist_ids_without_entities(limit=limit):
        if is_cancelled(task_id):
            break
        if _queue_artist(artist_id, "sweep", acceptance, params.get("actor_user_id")):
            queued += 1
        else:
            deduplicated += 1
    return {"queued": queued, "deduplicated": deduplicated}


def _handle_generate_entity_description(
    task_id: str, params: dict, config: dict
) -> dict:
    del config
    from crate.llm import ask_structured

    kind, slug = params.get("kind"), params.get("slug")
    if kind not in ENTITY_DESCRIPTION_ACTIONS or not isinstance(slug, str):
        return {"error": "Unknown description entity"}
    entity = get_entity_description_context(kind, slug)
    if entity is None or (
        params.get("entity_uid") and params["entity_uid"] != str(entity["entity_uid"])
    ):
        return {"error": "Entity no longer exists"}
    action = ENTITY_DESCRIPTION_ACTIONS[kind]
    try:
        call = resume_action(
            action,
            params.get("ai_acceptance"),
            actor_id=params.get("actor_user_id"),
            job_id=task_id,
        )
        draft = ask_structured(
            EntityDescriptionDraft,
            build_entity_description_prompt(kind, entity, entity["members"]),
            action_id=action,
            private_response=True,
            **call,
        )
    except AIConfigurationError as error:
        return {"error": error.message, "error_code": error.code}
    return {
        "description": draft.description,
        "model": getattr(draft, "_ai_model_id", None),
        "saved": False,
    }


def _handle_refine_entity(task_id: str, params: dict, config: dict) -> dict:
    """Propose one reviewable refinement of a scene or label; nothing is saved.

    The context (members, candidates, vocabulary) is read in bounded SQL, the
    model is asked once, and its answer is checked against the current
    database. The result is the proposal a curator approves item by item.
    """
    del config
    from crate.db.queries.entity_refinement import (
        get_entity_refinement_context,
        get_entity_refinement_references,
    )
    from crate.entity_refinement import refine_entity
    from crate.llm.prompts.entity_refinement import ENTITY_REFINEMENT_ACTIONS

    kind, slug = params.get("kind"), params.get("slug")
    if kind not in ENTITY_REFINEMENT_ACTIONS or not isinstance(slug, str):
        return {"error": "Unknown refinement entity"}
    context = get_entity_refinement_context(kind, slug)
    if context is None or (
        params.get("entity_uid")
        and params["entity_uid"] != str(context["entity"]["entity_uid"])
    ):
        return {"error": "Entity no longer exists"}
    entity_id = context["entity"]["id"]
    try:
        call = resume_action(
            ENTITY_REFINEMENT_ACTIONS[kind],
            params.get("ai_acceptance"),
            actor_id=params.get("actor_user_id"),
            job_id=task_id,
        )
        return refine_entity(
            kind,
            context,
            ai_call=call,
            load_references=lambda genres, scenes, labels: (
                get_entity_refinement_references(
                    kind,
                    entity_id,
                    genre_slugs=genres,
                    scene_slugs=scenes,
                    label_slugs=labels,
                )
            ),
        )
    except AIConfigurationError as error:
        return {"error": error.message, "error_code": error.code}


def _handle_import_entity_seed(task_id: str, params: dict, config: dict) -> dict:
    del task_id, config
    from crate.entities_seed import MEMBERSHIPS, VOCABULARY, _import_files

    files = params.get("files", {})
    if (
        not isinstance(files, dict)
        or any(
            name not in (*VOCABULARY, *MEMBERSHIPS) or not isinstance(content, str)
            for name, content in files.items()
        )
        or sum(map(len, files.values())) > 8_000_000
    ):
        return {"error": "Invalid seed files"}
    try:
        return asdict(_import_files(files, dry_run=params.get("dry_run") is True))
    except (ValueError, LookupError) as error:
        return {"error": str(error)}


ENTITY_TASK_HANDLERS: dict[str, TaskHandler] = {
    "generate_entity_description": _handle_generate_entity_description,
    "refine_entity": _handle_refine_entity,
    "infer_entity_artist": _handle_infer_entity_artist,
    "sweep_entity_artists": _handle_sweep_entity_artists,
    "import_entity_seed": _handle_import_entity_seed,
}
