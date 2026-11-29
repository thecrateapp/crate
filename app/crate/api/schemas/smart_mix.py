from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


# Planner identifiers the plan batch accepts (SM3-D3); smart-mix-v2 is the default.
PlannerIdentifier = Literal["smart-mix-v2", "smart-mix-v3"]


class SmartMixApiModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class SmartMixRequestModel(SmartMixApiModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class StemPhraseLevelsResponse(SmartMixApiModel):
    start_ms: int = Field(alias="startMs", ge=0)
    end_ms: int = Field(alias="endMs", ge=0)
    drums: int = Field(ge=0, le=255)
    bass: int = Field(ge=0, le=255)
    other: int = Field(ge=0, le=255)
    vocals: int = Field(ge=0, le=255)
    vocal_present: bool = Field(
        alias="vocalPresent",
        description="The vocal stem says the phrase has vocals (detector stem-vocals-1).",
    )
    bass_present: bool = Field(
        alias="bassPresent", description="The phrase has a bassline."
    )
    drums_present: bool = Field(
        alias="drumsPresent", description="The phrase has drums."
    )


class StemsLayerResponse(SmartMixApiModel):
    """Per-phrase stem levels of a profile (Smart Mix Stems, STEM-D4)."""

    producer: str = Field(
        description="Producer of the analysis: crate-server/<version> or "
        "crate-decks/<version>."
    )
    separator_model: Literal["htdemucs", "htdemucs_ft"] = Field(alias="separatorModel")
    separator_version: str = Field(alias="separatorVersion")
    vocal_detector: str = Field(
        alias="vocalDetector",
        description=(
            "Detector of the per-phrase vocal presence: stem-vocals-1, the vocal stem. "
            "It replaces the profile's YAMNet voice where both tracks of an edge "
            "have a stems layer."
        ),
    )
    phrases: list[StemPhraseLevelsResponse] = Field(
        description=(
            "One entry per phrase of the profile, in order: the mean level byte of each "
            "stem over the phrase (RMS dBFS, linear from -60 dB at 0 to 0 dB at 255)."
        )
    )


class StemAnalysisUploadResponse(SmartMixApiModel):
    result: Literal["stored", "replaced", "kept_stronger"] = Field(
        description=(
            "stored or replaced: the upload is the track's Decks analysis. "
            "kept_stronger: nothing was stored, because the server keeps a stronger "
            "analysis of the same file, or an equal one of its own."
        )
    )


class SmartMixPlaylistUpdateRequest(SmartMixRequestModel):
    enabled: bool


class SmartMixPlaylistResponse(SmartMixApiModel):
    """A playlist's Smart Mix state (STEM-D2).

    The dates and the revision are null for a playlist that was never turned on.
    """

    playlist_id: int = Field(serialization_alias="playlistId")
    enabled: bool
    enabled_at: datetime | None = Field(
        default=None,
        serialization_alias="enabledAt",
        description="When it was last turned on.",
    )
    disabled_at: datetime | None = Field(
        default=None,
        serialization_alias="disabledAt",
        description="When it was turned off.",
    )
    last_used_at: datetime | None = Field(
        default=None, serialization_alias="lastUsedAt"
    )
    revision: int | None = Field(
        default=None,
        ge=1,
        description=(
            "The owner's Smart Mix playlist revision of its last change: turned on "
            "or off, or tracks changed while on."
        ),
    )
    updated_at: datetime | None = Field(default=None, serialization_alias="updatedAt")


class SmartMixPlaylistsResponse(SmartMixApiModel):
    revision: int = Field(
        ge=0,
        description=(
            "The revision to send as sinceRevision next time: the latest listed, or "
            "the one sent when nothing changed since."
        ),
    )
    playlists: list[SmartMixPlaylistResponse]


class SmartMixTrackStateResponse(SmartMixApiModel):
    track_id: int = Field(serialization_alias="trackId")
    track_entity_uid: str | None = Field(serialization_alias="trackEntityUid")
    title: str | None = None
    artist: str | None = None
    state: Literal["pending", "analyzing", "ready", "failed"] = Field(
        description=(
            "ready: a server stem analysis of the track's current file exists. "
            "pending: waiting for separation. analyzing: being separated. failed: "
            "the separation failed for this file."
        )
    )
    attempts: int = Field(ge=0)
    started_at: datetime | None = Field(
        default=None,
        serialization_alias="startedAt",
        description="When its latest separation started.",
    )
    finished_at: datetime | None = Field(
        default=None,
        serialization_alias="finishedAt",
        description="When its latest separation ended.",
    )
    last_error: str | None = Field(
        default=None,
        serialization_alias="lastError",
        description="Why the last attempt failed; only for library.analysis.manage.",
    )


class SmartMixPlaylistStateCounts(SmartMixApiModel):
    pending: int = Field(ge=0)
    analyzing: int = Field(ge=0)
    ready: int = Field(ge=0)
    failed: int = Field(ge=0)


class SmartMixPlaylistStatusResponse(SmartMixPlaylistResponse):
    """The playlist's Smart Mix state and, while it is on, each local track's state."""

    total: int = Field(ge=0, description="Distinct local tracks, while on.")
    counts: SmartMixPlaylistStateCounts
    tracks: list[SmartMixTrackStateResponse]
    estimated_seconds_left: int | None = Field(
        default=None,
        serialization_alias="estimatedSecondsLeft",
        ge=0,
        description=(
            "Time left for this playlist's pending and analysing tracks at the "
            "server's recent pace, not counting other queued work; null while off."
        ),
    )


class MixProfileResponse(SmartMixApiModel):
    track_entity_uid: UUID = Field(alias="trackEntityUid")
    profile_version: int = Field(alias="profileVersion", ge=1)
    profile_revision: str = Field(alias="profileRevision")
    analyzer: str
    analyzer_version: str = Field(alias="analyzerVersion")
    source_revision: str = Field(alias="sourceRevision")
    duration_ms: int = Field(alias="durationMs", ge=0)
    quality: Literal["full", "partial", "legacy", "unavailable"]
    analyzed_at: datetime = Field(alias="analyzedAt")
    bpm: float | None = Field(
        default=None,
        gt=0,
        description=(
            "Global tempo. From analyzer v6, a whole (or half) BPM when the track keeps "
            "a constant tempo that rounds to it within 25 ms over the track; otherwise "
            "the fitted tempo."
        ),
    )
    bpm_confidence: float | None = Field(
        default=None,
        alias="bpmConfidence",
        ge=0.0,
        le=1.0,
    )
    tempo_stability: float | None = Field(
        default=None,
        alias="tempoStability",
        ge=0.0,
        le=1.0,
    )
    beat_anchor_ms: int | None = Field(default=None, alias="beatAnchorMs", ge=0)
    downbeat_anchor_ms: int | None = Field(
        default=None,
        alias="downbeatAnchorMs",
        ge=0,
    )
    time_signature: int | None = Field(
        default=None,
        alias="timeSignature",
        ge=1,
    )
    beat_grid_format: str | None = Field(default=None, alias="beatGridFormat")
    beat_grid_ms: list[int] | None = Field(
        default=None,
        alias="beatGridMs",
        description=(
            "Absolute beat positions in ms. From analyzer v6, a constant grid at `bpm` "
            "when the track keeps one tempo, otherwise the tracked beats."
        ),
    )
    key: str | None = None
    scale: str | None = None
    camelot: str | None = None
    key_confidence: float | None = Field(
        default=None,
        alias="keyConfidence",
        ge=0.0,
        le=1.0,
    )
    intro_cue_ms: int | None = Field(default=None, alias="introCueMs", ge=0)
    outro_cue_ms: int | None = Field(default=None, alias="outroCueMs", ge=0)
    intro_bpm: float | None = Field(default=None, alias="introBpm", gt=0)
    intro_beat_ms: int | None = Field(default=None, alias="introBeatMs", ge=0)
    outro_bpm: float | None = Field(default=None, alias="outroBpm", gt=0)
    outro_beat_ms: int | None = Field(default=None, alias="outroBeatMs", ge=0)
    intro_tempo_stability: float | None = Field(
        default=None, alias="introTempoStability", ge=0.0, le=1.0
    )
    outro_tempo_stability: float | None = Field(
        default=None, alias="outroTempoStability", ge=0.0, le=1.0
    )
    intro_downbeat_ms: int | None = Field(default=None, alias="introDownbeatMs", ge=0)
    outro_downbeat_ms: int | None = Field(default=None, alias="outroDownbeatMs", ge=0)
    intro_lufs: float | None = Field(default=None, alias="introLufs")
    outro_lufs: float | None = Field(default=None, alias="outroLufs")
    true_peak_dbfs: float | None = Field(default=None, alias="truePeakDbfs")
    integrated_lufs: float | None = Field(default=None, alias="integratedLufs")
    measurement_version: str | None = Field(default=None, alias="measurementVersion")
    active_start_ms: int | None = Field(
        default=None,
        alias="activeStartMs",
        ge=0,
        description=(
            "Musical start: first 50 ms RMS frame (25 ms hop) within 35 dB of the "
            "loudest frame and above -55 dBFS. Not a -60 dB silence threshold."
        ),
    )
    active_end_ms: int | None = Field(
        default=None,
        alias="activeEndMs",
        ge=0,
        description=(
            "Musical end: end of the last 50 ms RMS frame within 35 dB of the loudest "
            "frame and above -55 dBFS (for long tracks, of the last 120 s). A fade or "
            "reverb tail can continue after it, so it usually falls 1-6 s before a "
            "-60 dB end of sound such as Mixxx's."
        ),
    )
    duration_source: Literal["decoder", "library"] = Field(
        default="decoder", alias="durationSource"
    )
    intro_energy: float | None = Field(
        default=None,
        alias="introEnergy",
        ge=0.0,
        le=1.0,
    )
    outro_energy: float | None = Field(
        default=None,
        alias="outroEnergy",
        ge=0.0,
        le=1.0,
    )
    intro_spectral_density: float | None = Field(
        default=None,
        alias="introSpectralDensity",
        ge=0.0,
        le=1.0,
    )
    outro_spectral_density: float | None = Field(
        default=None,
        alias="outroSpectralDensity",
        ge=0.0,
        le=1.0,
    )
    global_energy: float | None = Field(
        default=None,
        alias="globalEnergy",
        ge=0.0,
        le=1.0,
    )
    danceability: float | None = Field(default=None, ge=0.0, le=1.0)
    valence: float | None = Field(default=None, ge=0.0, le=1.0)
    bliss_vector_revision: str | None = Field(
        default=None,
        alias="blissVectorRevision",
    )
    stems: StemsLayerResponse | None = Field(
        default=None,
        description=(
            "Stems layer, with detail=full only, when a stem analysis of the profile's "
            "file applies: the same source revision and a duration within 2 %."
        ),
    )


class SetHistoryEntryRequest(SmartMixRequestModel):
    """One of the last transitions a client played, as numbers only (SM3-D6)."""

    mode: Literal["gapless", "adaptive", "beatmatch"]
    duration_bars: int = Field(alias="durationBars", ge=0, le=128)
    delta_energy: float = Field(alias="deltaEnergy", ge=-1.0, le=1.0)


class TransitionContextRequest(SmartMixRequestModel):
    source: Literal[
        "album",
        "playlist",
        "radio",
        "shuffle",
        "infinite",
        "manual",
        "decks",
    ] = Field(
        description=(
            "Where the queue comes from. `decks` is Crate Decks (AutoDJ and the "
            "assist mode, S5); it plans like `playlist`, but its bass handoff "
            "follows `capabilities.decks.features` (bass_handoff) instead of the "
            "Android switch, and it may ask for `assist`."
        )
    )
    automatic: bool
    offline: bool
    preferred_duration_ms: int = Field(
        alias="preferredDurationMs",
        ge=0,
        le=12_000,
    )
    user_cue_profile: str = Field(
        alias="userCueProfile",
        min_length=1,
        max_length=64,
    )
    allow_beatmatch: bool = Field(alias="allowBeatmatch")
    allow_tempo_adjustment: bool = Field(alias="allowTempoAdjustment")
    allow_bass_handoff: bool = Field(default=False, alias="allowBassHandoff")
    allow_long_beatmatch: bool = Field(default=False, alias="allowLongBeatmatch")
    set_history: list[SetHistoryEntryRequest] | None = Field(
        default=None,
        alias="setHistory",
        max_length=3,
        description=(
            "Up to the last three transitions the client played, oldest first, for "
            "the energy arc of the set. The deterministic planners do not read it, "
            "so it does not change the plan or its cache."
        ),
    )
    ai_refinement: bool = Field(
        default=False,
        alias="aiRefinement",
        description=(
            "smart-mix-v3 only: also return `refinement`, the plan an AI model "
            "chose from the planner's candidates (SM3-D4). The deterministic plan "
            "is always returned and does not depend on this flag. smart-mix-v2 "
            "ignores it."
        ),
    )
    assist: bool = Field(
        default=False,
        description=(
            "Source `decks` only: Crate Decks' assist mode, where a DJ mixing by "
            "hand runs the plan. A long beatmatch (`allowLongBeatmatch`) may then "
            "last longer, up to `policyLimits.maximumLongBeatmatchMs`; the "
            "preferred duration and the tempo limits do not change. Ignored "
            "otherwise; it does not change the plan or its cache."
        ),
    )
    local_refinement: bool = Field(
        default=False,
        alias="localRefinement",
        description=(
            "smart-mix-v3 with source `decks` only: also return `candidates`, so "
            "Crate Decks can refine the plan locally (STEM-D10). Ignored "
            "otherwise; it does not change the plan."
        ),
    )


class TransitionEdgeRequest(SmartMixRequestModel):
    outgoing_track_entity_uid: UUID = Field(alias="outgoingTrackEntityUid")
    incoming_track_entity_uid: UUID = Field(alias="incomingTrackEntityUid")
    context: TransitionContextRequest


class TransitionPlanBatchRequest(SmartMixRequestModel):
    planner_version: PlannerIdentifier = Field(
        default="smart-mix-v2",
        alias="plannerVersion",
        description=(
            "smart-mix-v3 places the mix on the analyzed phrases when both "
            "profiles have them and falls back to smart-mix-v2's bar heuristic "
            "otherwise. Each plan keeps plannerVersion 2: the plan format is the "
            "same."
        ),
    )
    edges: list[TransitionEdgeRequest] = Field(min_length=1, max_length=32)


class _TransitionPlanFields(SmartMixApiModel):
    planner_version: Literal[2] = Field(alias="plannerVersion")
    outgoing_track_entity_uid: UUID = Field(alias="outgoingTrackEntityUid")
    incoming_track_entity_uid: UUID = Field(alias="incomingTrackEntityUid")
    mode: Literal["gapless", "adaptive", "beatmatch"]
    duration_ms: int = Field(alias="durationMs", ge=0)
    outgoing_cue_ms: int = Field(alias="outgoingCueMs", ge=0)
    incoming_cue_ms: int = Field(alias="incomingCueMs", ge=0)
    incoming_tempo_ratio: float = Field(
        alias="incomingTempoRatio",
        ge=0.94,
        le=1.06,
    )
    beat_phase_offset_ms: int = Field(
        alias="beatPhaseOffsetMs",
        ge=0,
        description=(
            "Beatmatch only, in output time (the outgoing tempo), below one outgoing "
            "beat. The incoming track starts this much after `incomingCueMs` when the "
            "outgoing reaches `outgoingCueMs`: in incoming track time, start at "
            "incomingCueMs + beatPhaseOffsetMs * incomingTempoRatio. Never subtract it."
        ),
    )
    handoff_progress: float = Field(
        alias="handoffProgress",
        ge=0.0,
        le=1.0,
    )
    outgoing_gain_db: float = Field(alias="outgoingGainDb")
    incoming_gain_db: float = Field(alias="incomingGainDb")
    curve: Literal["equal-power", "dj-blend"]
    bass_handoff: Literal["none", "balanced"] = Field(alias="bassHandoff")
    confidence: float = Field(ge=0.0, le=1.0)
    fallback_reason: (
        Literal[
            "missing_profile",
            "low_confidence",
            "unstable_tempo",
            "incompatible_tempo",
            "incompatible_meter",
            "preload_deadline",
            "offline_unavailable",
            "insufficient_window",
        ]
        | None
    ) = Field(default=None, alias="fallbackReason")


class RefinedTransitionPlanResponse(_TransitionPlanFields):
    """A plan rebuilt from the candidate an AI model chose and validated again."""


class CandidatePlanResponse(_TransitionPlanFields):
    """The complete, valid plan of a menu candidate."""


class StemScoreResponse(SmartMixApiModel):
    """The stems terms of a candidate (Smart Mix Stems, STEM-D5)."""

    vocal_overlap_ms: int = Field(
        alias="vocalOverlapMs",
        ge=0,
        description="Full-level mix time with stem vocals on both decks.",
    )
    bass_overlap_ms: int = Field(
        alias="bassOverlapMs",
        ge=0,
        description=(
            "Mix time with both basses at full level (crossfade and bass handoff) "
            "and a bassline on both decks."
        ),
    )
    drums_only_entry: float = Field(
        alias="drumsOnlyEntry",
        ge=0.0,
        le=1.0,
        description=(
            "Share of the mix before the handoff with the incoming on drums "
            "without bass or vocals."
        ),
    )
    vocal_free_exit: float = Field(
        alias="vocalFreeExit",
        ge=0.0,
        le=1.0,
        description="Share of the mix with the outgoing on a phrase without vocals.",
    )


class CandidateScoreResponse(SmartMixApiModel):
    """The components of a candidate's score, each in [0, 1] (SM3-D3)."""

    alignment: float = Field(ge=0.0, le=1.0)
    energy: float = Field(ge=0.0, le=1.0)
    harmonic: float = Field(ge=0.0, le=1.0)
    stability: float = Field(ge=0.0, le=1.0)
    bass: float = Field(ge=0.0, le=1.0)
    position: float = Field(ge=0.0, le=1.0)
    vocal: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Voice over voice at full level over 48 s, the base of a penalty; absent "
            "unless both tracks carry the voice per phrase."
        ),
    )
    stems: StemScoreResponse | None = Field(
        default=None,
        description="Absent unless both tracks have a stems layer.",
    )


class TransitionCandidateResponse(SmartMixApiModel):
    """One entry of the v3 candidate menu (SM3-D3), best first."""

    index: int = Field(ge=0, description="Rank in the menu; 0 is the served plan.")
    outgoing_phrase: int | None = Field(
        default=None,
        alias="outgoingPhrase",
        ge=0,
        description="Index of the outgoing phrase; absent on the bar heuristic.",
    )
    incoming_phrase: int | None = Field(default=None, alias="incomingPhrase", ge=0)
    length_bars: Literal[8, 16, 32] | None = Field(
        default=None,
        alias="lengthBars",
        description="Mix length in outgoing bars; absent for the preferred duration.",
    )
    structure_used: bool = Field(alias="structureUsed")
    stems_used: bool | None = Field(
        default=None,
        alias="stemsUsed",
        description="Only true: the stems layer of both tracks scored the candidate.",
    )
    score: float = Field(ge=0.0, le=1.0)
    breakdown: CandidateScoreResponse
    plan: CandidatePlanResponse


class PolicyLimitsResponse(SmartMixApiModel):
    """The planner policy resolved for the edge (STEM-D10).

    A plan that mixes is valid when it keeps every bound (inclusive): duration from
    `minimumTransitionMs` to `maximumTransitionMs`, or up to `maximumLongBeatmatchMs`
    as a beatmatched `dj-blend` when `longBeatmatchAllowed` and
    `longBeatmatchEligible`; `|incomingTempoRatio - 1|` within
    `maximumTempoAdjustment` in beatmatch (1 otherwise, and within 0.001 without
    `tempoAdjustmentAllowed`); each deck's gain from `-maximumCutDb` to the lower of
    `maximumBoostDb` and its peak-limited gain, or exactly that peak-limited gain;
    the outgoing cue from `outgoingEarliestCueMs` and cue + duration up to
    `outgoingLatestEndMs`; the incoming cue plus the duration at the incoming tempo
    up to `incomingLatestEndMs`; a `balanced` bass handoff only with
    `bassHandoffAllowed` and beatmatch only with `beatmatchAllowed`.
    """

    rules_revision: int = Field(alias="rulesRevision")
    beatmatch_allowed: bool = Field(alias="beatmatchAllowed")
    tempo_adjustment_allowed: bool = Field(alias="tempoAdjustmentAllowed")
    bass_handoff_allowed: bool = Field(alias="bassHandoffAllowed")
    long_beatmatch_allowed: bool = Field(alias="longBeatmatchAllowed")
    long_beatmatch_eligible: bool = Field(
        alias="longBeatmatchEligible",
        description="Both tracks' tempo is stable enough for a long blend.",
    )
    maximum_tempo_adjustment: float = Field(alias="maximumTempoAdjustment", ge=0.0)
    minimum_transition_ms: int = Field(alias="minimumTransitionMs", ge=0)
    maximum_transition_ms: int = Field(alias="maximumTransitionMs", ge=0)
    maximum_long_beatmatch_ms: int = Field(alias="maximumLongBeatmatchMs", ge=0)
    maximum_boost_db: float = Field(alias="maximumBoostDb")
    maximum_cut_db: float = Field(alias="maximumCutDb")
    outgoing_peak_limited_gain_db: float = Field(alias="outgoingPeakLimitedGainDb")
    incoming_peak_limited_gain_db: float = Field(alias="incomingPeakLimitedGainDb")
    outgoing_earliest_cue_ms: int = Field(alias="outgoingEarliestCueMs")
    outgoing_latest_end_ms: int = Field(alias="outgoingLatestEndMs")
    incoming_latest_end_ms: int = Field(alias="incomingLatestEndMs")
    phrase_lengths: list[int] = Field(alias="phraseLengths")


RefinementReasonCode = Literal[
    "disabled",
    "no_model",
    "budget",
    "missing_profile",
    "single_candidate",
    "permission_denied",
    "scope_missing",
    "rate_limited",
    "rejected",
    "failed",
]


class TransitionRefinementResponse(SmartMixApiModel):
    status: Literal["ready", "pending", "unavailable"] = Field(
        description=(
            "ready: `plan` is the refined plan. pending: queued; request the same "
            "edge again, at most every 5 s. unavailable: keep the deterministic "
            "plan; `reasonCode` says why."
        )
    )
    reason_code: RefinementReasonCode | None = Field(default=None, alias="reasonCode")
    plan: RefinedTransitionPlanResponse | None = None
    source: Literal["ai"] | None = None
    model_label: str | None = Field(default=None, alias="modelLabel", max_length=200)
    reason: str | None = Field(default=None, max_length=240)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    prompt_version: str | None = Field(default=None, alias="promptVersion")
    candidate_index: int | None = Field(default=None, alias="candidateIndex", ge=0)


class TransitionPlanResponse(_TransitionPlanFields):
    structure_used: bool | None = Field(
        default=None,
        alias="structureUsed",
        description=(
            "smart-mix-v3 only: whether the plan was chosen on the stored phrases of "
            "both tracks. False when either track has none and the bar heuristic "
            "planned the edge. Absent from smart-mix-v2 plans."
        ),
    )
    stems_used: bool | None = Field(
        default=None,
        alias="stemsUsed",
        description=(
            "smart-mix-v3 only, and only true: the stems layer of both tracks (stem "
            "analyses of Smart Mix playlists or Crate Decks) scored the plan. Absent "
            "otherwise."
        ),
    )

    refinement: TransitionRefinementResponse | None = Field(
        default=None,
        description=(
            "Only when the edge asked for `aiRefinement` with smart-mix-v3 "
            "(SM3-D4). Absent otherwise."
        ),
    )
    candidates: list[TransitionCandidateResponse] | None = Field(
        default=None,
        description=(
            "smart-mix-v3 with source `decks` and `localRefinement` only: the "
            "candidate menu, best first, with each score breakdown (STEM-D10). The "
            "first candidate is this plan. Absent otherwise."
        ),
    )
    policy_limits: PolicyLimitsResponse | None = Field(
        default=None,
        alias="policyLimits",
        description=(
            "Source `decks` only (smart-mix-v2 and v3, with or without "
            "`localRefinement`), when both tracks have a profile: the limits "
            "applied to the plan, which a plan Crate Decks runs or refines "
            "locally must keep (`maximumLongBeatmatchMs` is the assist ceiling "
            "with `assist`). Absent otherwise."
        ),
    )


class TransitionPlanBatchResponse(SmartMixApiModel):
    planner_version: PlannerIdentifier = Field(alias="plannerVersion")
    plans: list[TransitionPlanResponse]


class ContinuationDescriptor(SmartMixRequestModel):
    batch_index: int | None = Field(default=None, alias="batchIndex", ge=0)
    kind: Literal["shaped_radio", "seeded_radio"]
    session_id: str | None = Field(
        default=None, alias="sessionId", min_length=1, max_length=128
    )
    seed_type: (
        Literal["artist", "track", "album", "playlist", "home_playlist"] | None
    ) = Field(default=None, alias="seedType")
    seed_id: str | None = Field(
        default=None, alias="seedId", min_length=1, max_length=256
    )

    @model_validator(mode="after")
    def _require_kind_fields(self) -> "ContinuationDescriptor":
        if self.kind == "shaped_radio" and not self.session_id:
            raise ValueError("shaped_radio needs sessionId")
        if self.session_id:
            self.session_id = str(UUID(self.session_id))
        if self.kind == "seeded_radio" and not (self.seed_type and self.seed_id):
            raise ValueError("seeded_radio needs seedType and seedId")
        return self


class PlaybackContinuationTokenRequest(SmartMixRequestModel):
    descriptor: ContinuationDescriptor | None = None


class PlaybackContinuationRequest(SmartMixRequestModel):
    batch_index: int | None = Field(default=None, alias="batchIndex", ge=0)
    planner_version: PlannerIdentifier = Field(alias="plannerVersion")
    after_track_entity_uid: UUID | None = Field(
        default=None, alias="afterTrackEntityUid"
    )
    recent_entity_uids: list[UUID] = Field(
        default_factory=list, alias="recentEntityUids", max_length=200
    )
    limit: int = Field(default=10, ge=1, le=30)
    delivery: str = Field(
        default="original", min_length=1, max_length=32, pattern=r"^[a-z_]+$"
    )
    context: TransitionContextRequest


class ContinuationTrackResponse(SmartMixApiModel):
    id: str
    entity_uid: UUID = Field(alias="entityUid")
    url: str
    title: str
    artist: str
    album: str | None = None
    artwork: str | None = None
    duration_ms: int | None = Field(default=None, alias="durationMs")
    source: dict


class PlaybackContinuationResponse(SmartMixApiModel):
    status: Literal["ok", "retryable_empty", "exhausted", "auth_required"] = "ok"
    session_id: str | None = Field(default=None, alias="sessionId")
    batch_index: int | None = Field(default=None, alias="batchIndex")
    tracks: list[ContinuationTrackResponse]
    plans: list[TransitionPlanResponse]
    exhausted: bool


class PlaybackContinuationTokenResponse(SmartMixApiModel):
    token: str
    expires_at: datetime = Field(alias="expiresAt")


class CompatibilityScoreResponse(SmartMixApiModel):
    planner_version: int = Field(serialization_alias="plannerVersion")
    overall: float = Field(ge=0.0, le=1.0)
    signal_confidence: float = Field(
        ge=0.0,
        le=1.0,
        serialization_alias="signalConfidence",
    )
    tempo: float = Field(ge=0.0, le=1.0)
    harmonic: float = Field(ge=0.0, le=1.0)
    harmonic_relationship: Literal[
        "same",
        "adjacent",
        "relative",
        "incompatible",
        "unknown",
    ] = Field(serialization_alias="harmonicRelationship")
    energy: float = Field(ge=0.0, le=1.0)
    danceability: float = Field(ge=0.0, le=1.0)
    valence: float = Field(ge=0.0, le=1.0)
    bliss: float = Field(ge=0.0, le=1.0)
    genre: float = Field(ge=0.0, le=1.0)
    transition: float | None = Field(default=None, ge=0.0, le=1.0)
    beatmatch_affinity: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        serialization_alias="beatmatchAffinity",
    )
    beatmatchable: bool | None = None
    tempo_flow: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        serialization_alias="tempoFlow",
    )
    level: float | None = Field(default=None, ge=0.0, le=1.0)
    brightness: float | None = Field(default=None, ge=0.0, le=1.0)
    silence: float | None = Field(default=None, ge=0.0, le=1.0)


class CompatibleTrackResponse(SmartMixApiModel):
    track_id: int = Field(serialization_alias="trackId")
    track_entity_uid: str = Field(serialization_alias="trackEntityUid")
    title: str
    artist: str
    album: str
    score: float = Field(ge=0.0, le=1.0)
    confidence: float = Field(ge=0.0, le=1.0)
    score_breakdown: CompatibilityScoreResponse = Field(
        serialization_alias="scoreBreakdown"
    )
    fallback_reasons: list[str] = Field(
        default_factory=list,
        serialization_alias="fallbackReasons",
    )
    duration: float | None = None
    bpm: float | None = None
    camelot: str | None = None
    energy: float | None = Field(default=None, ge=0.0, le=1.0)
    year: str | None = None
    genre: str | None = None
    cover_url: str | None = Field(default=None, serialization_alias="coverUrl")
    album_id: int | None = Field(default=None, serialization_alias="albumId")


class CompatibleTracksResponse(SmartMixApiModel):
    seed_track_entity_uid: str = Field(serialization_alias="seedTrackEntityUid")
    scope: Literal["local"]
    planner_version: Literal["smart-mix-v2"] = Field(
        serialization_alias="plannerVersion"
    )
    context: Literal["auto", "beatmatch", "smooth"] | None = None
    items: list[CompatibleTrackResponse]


__all__ = [
    "CompatibilityScoreResponse",
    "CompatibleTrackResponse",
    "CompatibleTracksResponse",
    "MixProfileResponse",
    "PlannerIdentifier",
    "SetHistoryEntryRequest",
    "StemAnalysisUploadResponse",
    "StemPhraseLevelsResponse",
    "StemsLayerResponse",
    "TransitionContextRequest",
    "TransitionEdgeRequest",
    "TransitionPlanBatchRequest",
    "TransitionPlanBatchResponse",
    "TransitionPlanResponse",
]
