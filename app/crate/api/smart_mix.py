from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from urllib.parse import quote
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Query, Request

from crate.api.auth import (
    _require_auth,
    _require_continuation_access,
    _require_transition_plan_access,
    _require_vdj_scope,
)
from crate import smart_mix_ai
from crate.api.permissions import has_capability
from crate.api.radio import continuation_radio_tracks
from crate.api.capabilities import decks_bass_handoff_available
from crate.config import android_bass_handoff_enabled
from crate.api.openapi_responses import COMMON_ERROR_RESPONSES
from crate.api.schemas.smart_mix import (
    CompatibilityScoreResponse,
    CompatibleTrackResponse,
    CompatibleTracksResponse,
    MixProfileResponse,
    TransitionContextRequest,
    TransitionEdgeRequest,
    ContinuationTrackResponse,
    PlaybackContinuationRequest,
    PlaybackContinuationResponse,
    PlaybackContinuationTokenRequest,
    PlaybackContinuationTokenResponse,
    TransitionPlanBatchRequest,
    TransitionPlanBatchResponse,
    TransitionPlanResponse,
)
from crate.db.cache_store import (
    get_smart_mix_plan_and_refinement_caches,
    get_smart_mix_plan_caches,
    set_smart_mix_plan_caches,
)
from crate.db.queries.decks_cues import get_decks_corrections
from crate.db.queries.smart_mix_compatible import get_compatible_track_inputs
from crate.db.queries.smart_mix_genres import get_track_genres
from crate.db.repositories.access_tokens import (
    get_continuation_descriptor,
    issue_playback_continuation_token,
)
from crate.db.repositories.smart_mix import (
    get_track_mix_profile_by_entity_uid,
    get_track_mix_profiles_by_entity_uids,
)
from crate.db.repositories.smart_mix_stems import (
    get_stem_analyses_by_entity_uids,
    get_stem_track,
)
from crate.smart_mix.compatible import rank_compatible_tracks
from crate.smart_mix.models import (
    MixProfileQuality,
    TrackMixProfile,
    TransitionContext,
)
from crate.smart_mix.evaluation import policy_limits
from crate.smart_mix.candidates import stems_gate_prior, stems_layer_applies
from crate.smart_mix.planner import plan_transition, plan_transition_v3
from crate.smart_mix.policy import PLANNER_POLICY, PLANNER_POLICY_V3, PlannerPolicy
from crate.smart_mix.stems import (
    StemAnalysis,
    choose_analysis,
    duration_matches,
    stem_phrase_layer,
)
from crate.smart_mix.user_corrections import UserCorrection, apply_user_correction
from crate.smart_mix.versions import PLANNER_IDENTIFIER, planner_reads_structure


router = APIRouter(prefix="/api", tags=["smart-mix"])


@router.get(
    "/tracks/by-entity/{entity_uid}/mix-profile",
    response_model=MixProfileResponse,
    response_model_exclude_none=True,
    responses=COMMON_ERROR_RESPONSES,
    summary="Read a versioned Smart Mix profile by track entity UID",
)
def track_mix_profile(
    request: Request,
    entity_uid: UUID,
    detail: Literal["summary", "full"] = Query(default="summary"),
) -> MixProfileResponse:
    _require_vdj_scope(request, "vdj.smart_mix.read")
    include_beat_grid = detail == "full"
    # The full profile carries the stems layer (STEM-D4), which needs the phrases.
    analysis = _current_stem_analysis(entity_uid) if include_beat_grid else None
    profile = get_track_mix_profile_by_entity_uid(
        str(entity_uid),
        include_beat_grid=include_beat_grid,
        include_structure=analysis is not None,
    )
    if profile is None:
        raise HTTPException(status_code=404, detail="Smart Mix profile not found")
    if not include_beat_grid:
        return MixProfileResponse.model_validate(profile.to_summary_dict())
    return full_mix_profile_response(profile, analysis)


def full_mix_profile_response(
    profile: TrackMixProfile, analysis: StemAnalysis | None
) -> MixProfileResponse:
    """The `detail=full` profile: the beat grid and, when ``analysis`` applies to the
    profile's file and phrases, the stems layer (STEM-D4).

    The Crate Decks batch (S4) serves the same, so both stay identical.
    """
    payload = profile.to_full_dict()
    layer = None if analysis is None else stem_phrase_layer(profile, analysis)
    if layer is not None:
        payload["stems"] = layer.to_dict()
    return MixProfileResponse.model_validate(payload)


def _current_stem_analysis(entity_uid: UUID) -> StemAnalysis | None:
    """The stem analysis that applies to the track's current file, if any."""
    track = get_stem_track(str(entity_uid))
    if track is None or track.source_revision is None:
        return None
    return choose_analysis(track.analyses, source_revision=track.source_revision)


@router.get(
    "/tracks/by-entity/{entity_uid}/compatible",
    response_model=CompatibleTracksResponse,
    response_model_exclude_none=True,
    responses=COMMON_ERROR_RESPONSES,
    summary="Rank locally playable tracks compatible with a Smart Mix profile",
)
def compatible_tracks(
    request: Request,
    entity_uid: UUID,
    scope: Literal["local"] = Query(default="local"),
    limit: int = Query(default=20, ge=1, le=100),
    planner_version: Literal["smart-mix-v2"] = Query(default="smart-mix-v2"),
    context: Literal["auto", "beatmatch", "smooth"] = Query(default="auto"),
) -> CompatibleTracksResponse:
    _require_vdj_scope(request, "vdj.smart_mix.read")
    seed, candidates = get_compatible_track_inputs(
        str(entity_uid),
        max_candidates=500,
        mode=context,
    )
    if seed is None or seed.profile.quality is MixProfileQuality.UNAVAILABLE:
        raise HTTPException(
            status_code=404,
            detail="Track or Smart Mix profile not found",
        )
    ranked = rank_compatible_tracks(seed, candidates, limit=limit, mode=context)
    return CompatibleTracksResponse(
        seed_track_entity_uid=seed.track_entity_uid,
        scope=scope,
        planner_version=planner_version,
        context=context,
        items=[
            CompatibleTrackResponse(
                track_id=item.track_id,
                track_entity_uid=item.track_entity_uid,
                title=item.title,
                artist=item.artist,
                album=item.album,
                score=item.score,
                confidence=item.confidence,
                score_breakdown=CompatibilityScoreResponse(
                    planner_version=item.score_breakdown.planner_version,
                    overall=item.score_breakdown.overall,
                    signal_confidence=item.score_breakdown.signal_confidence,
                    tempo=item.score_breakdown.tempo,
                    harmonic=item.score_breakdown.harmonic,
                    harmonic_relationship=(item.score_breakdown.harmonic_relationship),
                    energy=item.score_breakdown.energy,
                    danceability=item.score_breakdown.danceability,
                    valence=item.score_breakdown.valence,
                    bliss=item.score_breakdown.bliss,
                    genre=item.score_breakdown.genre,
                    transition=item.score_breakdown.transition,
                    beatmatch_affinity=item.score_breakdown.beatmatch_affinity,
                    beatmatchable=item.score_breakdown.beatmatchable,
                    tempo_flow=item.score_breakdown.tempo_flow,
                    level=item.score_breakdown.level,
                    brightness=item.score_breakdown.brightness,
                    silence=item.score_breakdown.silence,
                ),
                fallback_reasons=list(item.fallback_reasons),
                duration=item.duration_seconds,
                bpm=item.bpm,
                camelot=item.camelot,
                energy=item.energy,
                year=item.year,
                genre=item.genre,
                cover_url=(
                    f"/api/vdj/albums/{item.album_id}/cover?size=512"
                    if item.album_id is not None and item.album_has_cover
                    else None
                ),
                album_id=item.album_id,
            )
            for item in ranked
        ],
    )


@router.post(
    "/playback/continuation-token",
    response_model=PlaybackContinuationTokenResponse,
    responses=COMMON_ERROR_RESPONSES,
    summary="Issue a session-bound token for native background planning",
)
def playback_continuation_token(
    request: Request,
    payload: PlaybackContinuationTokenRequest | None = Body(None),
) -> PlaybackContinuationTokenResponse:
    user = _require_auth(request)
    session_id = user.get("session_id")
    if user.get("auth_type") == "access_token" or not session_id:
        raise HTTPException(
            status_code=403,
            detail="An interactive session is required",
        )
    descriptor = (
        payload.descriptor.model_dump(by_alias=True, exclude_none=True)
        if payload and payload.descriptor
        else None
    )
    issued = issue_playback_continuation_token(
        user_id=user["id"],
        session_id=str(session_id),
        descriptor=descriptor,
    )
    return PlaybackContinuationTokenResponse(
        token=issued["token"],
        expiresAt=issued["expires_at"],
    )


@router.post(
    "/playback/continuation",
    response_model=PlaybackContinuationResponse,
    response_model_exclude_none=True,
    responses=COMMON_ERROR_RESPONSES,
    summary="Continue a radio or infinite queue for native background playback",
)
def playback_continuation(
    request: Request,
    payload: PlaybackContinuationRequest = Body(...),
) -> PlaybackContinuationResponse:
    user = _require_continuation_access(request)
    descriptor = get_continuation_descriptor(int(user["access_token_id"]))
    if not descriptor:
        return PlaybackContinuationResponse(
            tracks=[], plans=[], exhausted=True, status="exhausted"
        )
    known = {str(uid) for uid in payload.recent_entity_uids}
    if payload.after_track_entity_uid:
        known.add(str(payload.after_track_entity_uid))
    batch = None
    if payload.batch_index is not None and descriptor.get("sessionId"):
        from crate.api.radio import indexed_continuation_batch

        batch = indexed_continuation_batch(
            descriptor,
            user=user,
            limit=payload.limit,
            buffer_refs=[
                *(
                    str(uid)
                    for uid in reversed(payload.recent_entity_uids)
                    if uid != payload.after_track_entity_uid
                ),
                *(
                    [str(payload.after_track_entity_uid)]
                    if payload.after_track_entity_uid
                    else []
                ),
            ],
            batch_index=payload.batch_index,
        )
        rows, exhausted = batch["tracks"], batch["exhausted"]
    else:
        from crate.radio_continuation import RadioLeaseLost

        try:
            rows, exhausted = continuation_radio_tracks(
                descriptor,
                user=user,
                limit=payload.limit,
                exclude_entity_uids=known,
            )
        except RadioLeaseLost as exc:
            raise HTTPException(
                status_code=409,
                detail="Radio session is busy; retry the request",
                headers={"Retry-After": "1"},
            ) from exc
    tracks = []
    seen = set(known)
    for row in rows:
        track = _continuation_track(row, payload.delivery)
        if track is None or str(track.entity_uid) in seen:
            continue
        seen.add(str(track.entity_uid))
        tracks.append(track)
    chain = (
        [str(payload.after_track_entity_uid)] if payload.after_track_entity_uid else []
    )
    chain.extend(str(track.entity_uid) for track in tracks)
    edges = [
        TransitionEdgeRequest(
            outgoingTrackEntityUid=UUID(outgoing),
            incomingTrackEntityUid=UUID(incoming),
            context=payload.context,
        )
        for outgoing, incoming in zip(chain, chain[1:])
    ][:32]
    return PlaybackContinuationResponse(
        tracks=tracks,
        plans=(
            _plan_transition_edges(edges, planner_version=payload.planner_version)
            if edges
            else []
        ),
        exhausted=exhausted,
        status=(
            "ok"
            if tracks
            else "auth_required"
            if batch and batch["status"] == "auth_required"
            else "exhausted"
            if exhausted
            else "retryable_empty"
        ),
        sessionId=batch["session_id"] if batch else None,
        batchIndex=batch.get("batch_index") if batch else None,
    )


def native_track_fields(
    row: dict, delivery: str, *, delivery_in_url_when_original: bool = True
) -> dict | None:
    """The native-ready fields of a track row, or None when it cannot be streamed.

    Shared by the playback continuation and the device queue (AA3): `id`,
    `entityUid`, the entity stream `url`, `title`, `artist`, `album` and
    `durationMs`. The device queue leaves `delivery` out of the URL for
    `original`, where the stream already serves the source file.
    """
    if row.get("playable") is False:
        return None
    entity_uid = row.get("track_entity_uid") or row.get("entity_uid")
    if not entity_uid:
        return None
    path = row.get("track_path") or row.get("path")
    track_id = row.get("track_id")
    playable_id = (
        row.get("global_track_uid")
        or entity_uid
        or path
        or (str(track_id) if track_id is not None else None)
    )
    duration = row.get("duration")
    url = f"/api/tracks/by-entity/{quote(str(entity_uid), safe='')}/stream"
    if delivery_in_url_when_original or delivery != "original":
        url = f"{url}?delivery={quote(delivery, safe='')}"
    return {
        "id": str(playable_id),
        "entityUid": entity_uid,
        "url": url,
        "title": row.get("title") or "Unknown",
        "artist": row.get("artist") or "",
        "album": row.get("album") or None,
        "durationMs": round(float(duration) * 1000) if duration else None,
    }


def _continuation_artwork(row: dict) -> str | None:
    """The album cover path of a continuation row, for native now-playing."""
    raw = str(row.get("album_entity_uid") or "")
    try:
        uid = str(UUID(raw))
    except ValueError:
        return None
    if row.get("has_cover") is False:
        return None
    return f"/api/albums/by-entity/{uid}/cover?size=512"


def _continuation_track(row: dict, delivery: str) -> ContinuationTrackResponse | None:
    fields = native_track_fields(row, delivery)
    if fields is None:
        return None
    return ContinuationTrackResponse(
        **fields, artwork=_continuation_artwork(row), source=row
    )


@router.post(
    "/playback/transition-plans",
    response_model=TransitionPlanBatchResponse,
    response_model_exclude_none=True,
    responses=COMMON_ERROR_RESPONSES,
    summary="Plan a bounded batch of Smart Mix queue transitions",
)
def transition_plans(
    request: Request,
    payload: TransitionPlanBatchRequest = Body(...),
) -> TransitionPlanBatchResponse:
    user = _require_transition_plan_access(request)
    return TransitionPlanBatchResponse.model_validate(
        {
            "plannerVersion": payload.planner_version,
            "plans": _plan_transition_edges(
                payload.edges, planner_version=payload.planner_version, user=user
            ),
        }
    )


def _plan_transition_edges(
    edges: list[TransitionEdgeRequest],
    *,
    planner_version: str = PLANNER_IDENTIFIER,
    user: dict | None = None,
) -> list[TransitionPlanResponse]:
    policy = _planner_policy(planner_version)
    unique_edges = _deduplicate_edges(edges)
    entity_uids = _ordered_entity_uids(unique_edges)
    # The cache key needs only the profile revisions (and, for v3, the stem analyses
    # that apply); the structure is read below for the edges the cache misses.
    profiles = get_track_mix_profiles_by_entity_uids(
        entity_uids, include_structure=False
    )
    # The user's own corrections of the tracks of decks edges (F8.SM): one read,
    # applied before the cache key and before planning.
    corrections = _user_corrections(unique_edges, user)
    stems = _applicable_stem_analyses(entity_uids, profiles, policy, edges=unique_edges)
    genre_priors = _genre_priors(unique_edges, stems, policy)
    edge_profiles = _corrected_edge_profiles(
        _edge_profiles(unique_edges, entity_uids, profiles), corrections
    )
    cache_keys = [
        _plan_cache_key(
            edge,
            outgoing,
            incoming,
            policy,
            stems=stems,
            genre_priors=genre_priors,
            corrections=_edge_corrections(edge, corrections),
        )
        for edge, outgoing, incoming in edge_profiles
    ]
    refinements = (
        _refinement_batch(edge_profiles, user, corrections)
        if user is not None and planner_reads_structure(policy.identifier)
        else None
    )
    if refinements is None:
        cached, cached_refinements = get_smart_mix_plan_caches(cache_keys), {}
    else:
        # One Redis round trip for the plans and their refinements (SM3-D5).
        cached, cached_refinements = get_smart_mix_plan_and_refinement_caches(
            cache_keys, list(refinements.keys.values())
        )
    missed = [
        index for index, cache_key in enumerate(cache_keys) if cache_key not in cached
    ]
    if missed and planner_reads_structure(policy.identifier):
        missed_edges = [unique_edges[index] for index in missed]
        missed_uids = _ordered_entity_uids(missed_edges)
        layered = _stems_of_edges(
            missed_edges, stems, genre_priors=genre_priors, policy=policy
        )
        structured = _corrected_edge_profiles(
            _edge_profiles(
                missed_edges, missed_uids, _structured_profiles(missed_uids, layered)
            ),
            corrections,
        )
        for index, (edge, outgoing, incoming) in zip(missed, structured, strict=True):
            edge_profiles[index] = (edge, outgoing, incoming)
            # A profile republished between the two reads keys its new plan.
            cache_keys[index] = _plan_cache_key(
                edge,
                outgoing,
                incoming,
                policy,
                stems=stems,
                genre_priors=genre_priors,
                corrections=_edge_corrections(edge, corrections),
            )
    computed: dict[str, dict] = {}
    plans = []
    statuses = refinements.resolve(cached_refinements) if refinements else {}
    for index, (cache_key, (edge, outgoing, incoming)) in enumerate(
        zip(cache_keys, edge_profiles, strict=True)
    ):
        serialized = cached.get(cache_key)
        if serialized is None:
            serialized = _plan_edge(
                edge,
                outgoing=outgoing,
                incoming=incoming,
                policy=policy,
                genre_priors=genre_priors,
            )
            computed[cache_key] = serialized
        if index in statuses:
            serialized = {**serialized, "refinement": statuses[index]}
        plans.append(TransitionPlanResponse.model_validate(serialized))
    set_smart_mix_plan_caches(computed)
    return plans


def _user_corrections(
    edges: list[TransitionEdgeRequest], user: dict | None
) -> dict[str, UserCorrection]:
    """The signed-in user's corrections (S7) of the tracks of the decks edges, by
    entity UID; one bounded read, none without a user or a decks edge. A cleared
    correction applies nothing and is left out (F8.SM)."""
    if user is None or user.get("id") is None:
        return {}
    uids = _ordered_entity_uids(
        [edge for edge in edges if _applies_user_corrections(edge.context)]
    )
    if not uids:
        return {}
    found = get_decks_corrections(int(user["id"]), uids).found
    return {
        uid: correction
        for uid, row in found.items()
        if not (correction := UserCorrection.from_row(row)).cleared
    }


def _edge_corrections(
    edge: TransitionEdgeRequest, corrections: Mapping[str, UserCorrection]
) -> tuple[UserCorrection | None, UserCorrection | None]:
    """The corrections that apply to the outgoing and incoming track of an edge:
    only on decks edges (Listen, Android and VirtualDJ keep the shared profile)."""
    if not corrections or not _applies_user_corrections(edge.context):
        return None, None
    return (
        corrections.get(str(edge.outgoing_track_entity_uid)),
        corrections.get(str(edge.incoming_track_entity_uid)),
    )


def _corrected_edge_profiles(
    edge_profiles: list[
        tuple[TransitionEdgeRequest, TrackMixProfile | None, TrackMixProfile | None]
    ],
    corrections: Mapping[str, UserCorrection],
) -> list[tuple[TransitionEdgeRequest, TrackMixProfile | None, TrackMixProfile | None]]:
    """Each edge's profiles with the corrections that apply to it. Per edge, not per
    track: a batch may hold the same track in a decks edge and in another."""
    if not corrections:
        return edge_profiles
    result = []
    for edge, outgoing, incoming in edge_profiles:
        outgoing_correction, incoming_correction = _edge_corrections(edge, corrections)
        result.append(
            (
                edge,
                None
                if outgoing is None
                else apply_user_correction(outgoing, outgoing_correction),
                None
                if incoming is None
                else apply_user_correction(incoming, incoming_correction),
            )
        )
    return result


def _applicable_stem_analyses(
    entity_uids: list[str],
    profiles: list[TrackMixProfile | None],
    policy: PlannerPolicy,
    *,
    edges: list[TransitionEdgeRequest],
) -> dict[str, StemAnalysis]:
    """The stem analysis that applies to each profile (STEM-D4), for a planner that
    scores with the stems layer; one bounded query, none for other planners or for
    a batch with no edge from a source the layer serves (Listen's, revision 5)."""
    if not (planner_reads_structure(policy.identifier) and policy.stems_layer):
        return {}
    if not any(edge.context.source in policy.stems_layer_sources for edge in edges):
        return {}
    current = {
        uid: profile
        for uid, profile in zip(entity_uids, profiles, strict=True)
        if profile is not None
    }
    if not current:
        return {}
    chosen: dict[str, StemAnalysis] = {}
    for uid, rows in get_stem_analyses_by_entity_uids(list(current)).items():
        profile = current.get(uid)
        if profile is None:
            continue
        analysis = choose_analysis(rows, source_revision=profile.source_revision)
        if analysis is not None and duration_matches(
            analysis.duration_ms, profile.duration_ms
        ):
            chosen[uid] = analysis
    return chosen


def _stems_of_edges(
    edges: list[TransitionEdgeRequest],
    stems: Mapping[str, StemAnalysis],
    *,
    genre_priors: Mapping[str, float | None] | None = None,
    policy: PlannerPolicy | None = None,
) -> dict[str, StemAnalysis]:
    """The analyses of the tracks of edges where both tracks have one; with a policy,
    only of the edges the stems layer scores (STEM-G1: the beatmatch family)."""
    result: dict[str, StemAnalysis] = {}
    for edge in edges:
        pair = (
            str(edge.outgoing_track_entity_uid),
            str(edge.incoming_track_entity_uid),
        )
        if not all(uid in stems for uid in pair):
            continue
        if policy is not None and not stems_layer_applies(
            policy,
            *((genre_priors or {}).get(uid) for uid in pair),
            source=edge.context.source,
        ):
            continue
        result.update((uid, stems[uid]) for uid in pair)
    return result


def _genre_priors(
    edges: list[TransitionEdgeRequest],
    stems: Mapping[str, StemAnalysis],
    policy: PlannerPolicy,
) -> dict[str, float | None]:
    """The gate prior (``stems_gate_prior``) of the tracks of the edges the stems layer
    may score: a client it serves (Crate Decks) and stems on both tracks (STEM-G1). One
    bounded query of their album and artist genres, none when no edge qualifies."""
    served = [
        edge for edge in edges if edge.context.source in policy.stems_layer_sources
    ]
    uids = list(_stems_of_edges(served, stems))
    if not uids:
        return {}
    genres = get_track_genres(uids)
    return {
        uid: stems_gate_prior(track.album, track.artist) if track else None
        for uid in uids
        for track in (genres.get(uid),)
    }


def _structured_profiles(
    entity_uids: list[str], stems: Mapping[str, StemAnalysis]
) -> list[TrackMixProfile | None]:
    """Profiles with their structure and, where an analysis applies, the stems layer.

    The beat grid is read only for those: it places the end of the last phrase (the
    outro) for the layer; the planner does not read it.
    """
    if not stems:
        return get_track_mix_profiles_by_entity_uids(
            entity_uids, include_structure=True
        )
    profiles = get_track_mix_profiles_by_entity_uids(
        entity_uids, include_structure=True, include_beat_grid=True
    )
    return [
        _with_stems_layer(profile, stems.get(uid))
        for uid, profile in zip(entity_uids, profiles, strict=True)
    ]


def _with_stems_layer(
    profile: TrackMixProfile | None, analysis: StemAnalysis | None
) -> TrackMixProfile | None:
    if profile is None or analysis is None:
        return profile
    layer = stem_phrase_layer(profile, analysis)
    return profile if layer is None else replace(profile, stems=layer)


def _stem_identity(analysis: StemAnalysis) -> str:
    """What the stems layer of a plan depends on: the analysis itself."""
    canonical = analysis.model_dump_json(by_alias=True, exclude={"drum_beats_ms"})
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _refinement_batch(
    edge_profiles: list[
        tuple[TransitionEdgeRequest, TrackMixProfile | None, TrackMixProfile | None]
    ],
    user: dict,
    corrections: Mapping[str, UserCorrection] | None = None,
) -> smart_mix_ai.RefinementBatch | None:
    """The refinements a v3 request asked for, or None when no edge did.

    An edge a user correction applies to is not refined: the refinement would be
    keyed and prompted on the shared profiles (F8.SM). AI refinement is off since
    SG3, so these edges simply carry no ``refinement``.
    """
    requests = [
        smart_mix_ai.RefinementRequest(
            position=index,
            outgoing_track_entity_uid=str(edge.outgoing_track_entity_uid),
            incoming_track_entity_uid=str(edge.incoming_track_entity_uid),
            outgoing_profile_revision=(
                outgoing.profile_revision if outgoing is not None else None
            ),
            incoming_profile_revision=(
                incoming.profile_revision if incoming is not None else None
            ),
            context=_refinement_context(edge.context),
            single_candidate=(
                not edge.context.automatic or edge.context.source == "album"
            ),
        )
        for index, (edge, outgoing, incoming) in enumerate(edge_profiles)
        if edge.context.ai_refinement
        and not any(_edge_corrections(edge, corrections or {}))
    ]
    if not requests:
        return None
    return smart_mix_ai.RefinementBatch(
        requests,
        actor_id=user.get("id"),
        access_reason=_refinement_access_reason(user),
    )


def _refinement_access_reason(user: dict) -> str | None:
    """Sessions need `smart_mix.ai`; access tokens the `vdj.smart_mix.ai` scope.

    A missing grant is a reason in the response, never a 403, so clients that
    ask for refinements keep their deterministic plans.
    """
    if user.get("auth_type") == "access_token":
        scopes = set(user.get("scopes") or [])
        return None if smart_mix_ai.REFINE_SCOPE in scopes else "scope_missing"
    return None if has_capability(user, "smart_mix.ai") else "permission_denied"


def _refinement_context(payload: TransitionContextRequest) -> dict:
    """The plan cache context plus the set history, which the prompt reads."""
    context = _cache_context(payload)
    if payload.set_history:
        context["setHistory"] = [
            entry.model_dump(mode="json", by_alias=True)
            for entry in payload.set_history
        ]
    return context


def _edge_profiles(
    edges: list[TransitionEdgeRequest],
    entity_uids: list[str],
    profiles: list[TrackMixProfile | None],
) -> list[tuple[TransitionEdgeRequest, TrackMixProfile | None, TrackMixProfile | None]]:
    by_uid = dict(zip(entity_uids, profiles, strict=True))
    return [
        (
            edge,
            by_uid.get(str(edge.outgoing_track_entity_uid)),
            by_uid.get(str(edge.incoming_track_entity_uid)),
        )
        for edge in edges
    ]


def _deduplicate_edges(
    edges: list[TransitionEdgeRequest],
) -> list[TransitionEdgeRequest]:
    unique: list[TransitionEdgeRequest] = []
    seen: set[str] = set()
    for edge in edges:
        key = _edge_identity(edge)
        if key in seen:
            continue
        seen.add(key)
        unique.append(edge)
    return unique


def _edge_identity(edge: TransitionEdgeRequest) -> str:
    return json.dumps(
        edge.model_dump(mode="json", by_alias=True),
        sort_keys=True,
        separators=(",", ":"),
    )


def _ordered_entity_uids(edges: list[TransitionEdgeRequest]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for edge in edges:
        for entity_uid in (
            str(edge.outgoing_track_entity_uid),
            str(edge.incoming_track_entity_uid),
        ):
            if entity_uid in seen:
                continue
            seen.add(entity_uid)
            result.append(entity_uid)
    return result


def _planner_policy(planner_version: str) -> PlannerPolicy:
    """The policy of a requested planner; read at call time so tests can swap it."""
    if planner_version == PLANNER_POLICY_V3.identifier:
        return PLANNER_POLICY_V3
    if planner_version == PLANNER_POLICY.identifier:
        return PLANNER_POLICY
    raise ValueError(f"Unsupported planner version: {planner_version!r}")


def _plan_edge(
    edge: TransitionEdgeRequest,
    *,
    outgoing: TrackMixProfile | None,
    incoming: TrackMixProfile | None,
    policy: PlannerPolicy | None = None,
    genre_priors: Mapping[str, float | None] | None = None,
) -> dict:
    policy = policy or PLANNER_POLICY
    context = _transition_context(edge.context)
    outgoing_uid = str(edge.outgoing_track_entity_uid)
    incoming_uid = str(edge.incoming_track_entity_uid)
    if planner_reads_structure(policy.identifier):
        priors = genre_priors or {}
        planned = plan_transition_v3(
            outgoing,
            incoming,
            context,
            outgoing_track_entity_uid=outgoing_uid,
            incoming_track_entity_uid=incoming_uid,
            policy=policy,
            outgoing_genre_prior=priors.get(outgoing_uid),
            incoming_genre_prior=priors.get(incoming_uid),
        )
        serialized = {
            **planned.plan.to_dict(),
            "structureUsed": planned.structure_used,
        }
        # Absent without stems, so those v3 plans keep their shape (STEM-D5).
        if planned.stems_used:
            serialized["stemsUsed"] = True
        if _local_refinement(edge.context):
            # Crate Decks refines the plan locally within these (STEM-D10).
            serialized["candidates"] = [
                candidate.to_dict() for candidate in planned.candidates
            ]
    else:
        serialized = plan_transition(
            outgoing,
            incoming,
            context,
            outgoing_track_entity_uid=outgoing_uid,
            incoming_track_entity_uid=incoming_uid,
            policy=policy,
        ).to_dict()
    if (
        _serves_policy_limits(edge.context)
        and outgoing is not None
        and incoming is not None
    ):
        # Crate Decks validates every plan it runs within the limits applied to it,
        # the assist mode's long-blend ceiling included (S5).
        serialized["policyLimits"] = policy_limits(
            outgoing, incoming, context, policy
        ).to_dict()
    return serialized


def _transition_context(payload: TransitionContextRequest) -> TransitionContext:
    return TransitionContext(
        source=payload.source,
        automatic=payload.automatic,
        offline=payload.offline,
        preferred_duration_ms=payload.preferred_duration_ms,
        user_cue_profile=payload.user_cue_profile,
        allow_beatmatch=payload.allow_beatmatch,
        allow_tempo_adjustment=payload.allow_tempo_adjustment,
        allow_bass_handoff=_bass_handoff_allowed(payload),
        allow_long_beatmatch=payload.allow_long_beatmatch,
        assist=_assist(payload),
    )


def _bass_handoff_allowed(payload: TransitionContextRequest) -> bool:
    if not payload.allow_bass_handoff:
        return False
    if payload.source == "decks":
        # Crate Decks has its own switch (S5), the one its capabilities advertise.
        return decks_bass_handoff_available()
    return android_bass_handoff_enabled()


def _assist(payload: TransitionContextRequest) -> bool:
    """Crate Decks' assist mode asked for its longer long blends (S5)."""
    return payload.source == "decks" and payload.assist


def _serves_policy_limits(payload: TransitionContextRequest) -> bool:
    """Every decks plan carries the policy limits applied to it (S5)."""
    return payload.source == "decks"


def _applies_user_corrections(payload: TransitionContextRequest) -> bool:
    """Only Crate Decks plans read the user's corrections (F8.SM)."""
    return payload.source == "decks"


def _local_refinement(payload: TransitionContextRequest) -> bool:
    """Crate Decks asked for the menu and the limits (STEM-D10)."""
    return payload.source == "decks" and payload.local_refinement


def _cache_context(payload: TransitionContextRequest) -> dict:
    context = payload.model_dump(mode="json", by_alias=True)
    if _bass_handoff_allowed(payload):
        context["allowBassHandoff"] = True
    else:
        context.pop("allowBassHandoff", None)
    if not payload.allow_long_beatmatch:
        context.pop("allowLongBeatmatch", None)
    # Only the decks context reads assist; elsewhere, or off, it must not split the
    # cache (Android, VirtualDJ and Decks' AutoDJ keep their keys).
    if not _assist(payload):
        context.pop("assist", None)
    # No deterministic planner reads the set history or the AI flag: they must
    # not split the cache.
    context.pop("setHistory", None)
    context.pop("aiRefinement", None)
    # The menu and limits only change the response in the decks context; elsewhere
    # the flag is ignored and must not split the cache either.
    if not _local_refinement(payload):
        context.pop("localRefinement", None)
    return context


def _plan_cache_key(
    edge: TransitionEdgeRequest,
    outgoing: TrackMixProfile | None,
    incoming: TrackMixProfile | None,
    policy: PlannerPolicy | None = None,
    *,
    stems: Mapping[str, StemAnalysis] | None = None,
    genre_priors: Mapping[str, float | None] | None = None,
    corrections: tuple[UserCorrection | None, UserCorrection | None] = (None, None),
) -> str:
    policy = policy or PLANNER_POLICY
    cache_identity: dict[str, object] = {
        "plannerVersion": policy.identifier,
        "plannerRules": policy.rules_revision,
        "outgoingTrackEntityUid": str(edge.outgoing_track_entity_uid),
        "outgoingProfileRevision": (
            outgoing.profile_revision if outgoing is not None else "missing"
        ),
        "incomingTrackEntityUid": str(edge.incoming_track_entity_uid),
        "incomingProfileRevision": (
            incoming.profile_revision if incoming is not None else "missing"
        ),
        "context": _cache_context(edge.context),
    }
    if _serves_policy_limits(edge.context):
        # Decks plans gained policyLimits (S5): plans cached without them must not
        # be served again. Other sources keep their keys.
        cache_identity["policyLimits"] = True
    stems = stems if stems and policy.stems_layer else {}
    outgoing_uid = str(edge.outgoing_track_entity_uid)
    incoming_uid = str(edge.incoming_track_entity_uid)
    outgoing_stems = stems.get(outgoing_uid)
    incoming_stems = stems.get(incoming_uid)
    priors = genre_priors or {}
    if (
        outgoing_stems is not None
        and incoming_stems is not None
        and stems_layer_applies(
            policy,
            priors.get(outgoing_uid),
            priors.get(incoming_uid),
            source=edge.context.source,
        )
    ):
        # Only edges the stems layer scores carry these, so other keys keep their
        # shape; the client and the genres gate it (STEM-G1). The key carries the
        # context's source, and a genre that moves an edge into or out of the
        # beatmatch family changes it.
        cache_identity["outgoingStems"] = _stem_identity(outgoing_stems)
        cache_identity["incomingStems"] = _stem_identity(incoming_stems)
    # A user's correction (F8.SM) keys the plans it changes by what it changes;
    # uncorrected edges keep their keys, so the shared plans stay shared.
    outgoing_correction, incoming_correction = corrections
    if outgoing_correction is not None:
        cache_identity["outgoingCorrection"] = outgoing_correction.identity()
    if incoming_correction is not None:
        cache_identity["incomingCorrection"] = incoming_correction.identity()
    canonical = json.dumps(
        cache_identity,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["full_mix_profile_response", "native_track_fields", "router"]
