export type EngineRepeatMode = "off" | "one" | "all";
export type EnginePlaybackState =
  "idle" | "buffering" | "ready" | "playing" | "paused" | "ended";
export type EngineTransitionType =
  "gapless" | "crossfade" | "manual-skip" | "seek";

export interface NativeEventMetadata {
  nativeSequence?: number;
  nativeTimeMs?: number;
}

/** Discrete native execution telemetry; this never describes a planned blend. */
export interface EngineMixState {
  revision: string;
  executionId: number;
  mode: "gapless" | "crossfade" | "beatmatch";
  phase: "idle" | "mixing";
  bassHandoff: boolean;
  outgoingTrackId?: string;
  incomingTrackId?: string;
  durationMs?: number;
}

export interface EngineMixStateChangedEvent extends NativeEventMetadata {
  revision: string;
  mixState: EngineMixState | null;
}

export interface EngineTrack {
  id: string;
  url: string;
  authorization?: string;
  artworkAuthorization?: string;
  title: string;
  artist: string;
  album?: string;
  artwork?: string;
  durationMs?: number;
  storageId?: string;
  entityUid?: string;
  sourcePath?: string;
  offlineUrl?: string;
  eqGains?: number[];
}

export interface EngineTransitionPlan {
  plannerVersion: number;
  outgoingTrackId: string;
  incomingTrackId: string;
  mode: "gapless" | "adaptive" | "beatmatch";
  durationMs: number;
  outgoingCueMs?: number;
  incomingCueMs?: number;
  incomingTempoRatio?: number;
  beatPhaseOffsetMs?: number;
  handoffProgress: number;
  outgoingGainDb: number;
  incomingGainDb: number;
  curve: "equal-power" | "dj-blend";
  bassHandoff: "none" | "balanced";
  confidence: number;
  fallbackReason?: string;
}

export type EngineContinuationDescriptor =
  | {
      kind: "shaped_radio";
      sessionId: string;
      batchIndex?: number;
    }
  | {
      kind: "seeded_radio";
      seedType: "artist" | "track" | "album" | "playlist" | "home_playlist";
      seedId: string;
      sessionId?: string;
      batchIndex?: number;
    };

export interface EngineContinuationContext {
  source: string;
  preferredDurationMs: number;
  allowBeatmatch: boolean;
  allowBassHandoff: boolean;
  allowLongBeatmatch: boolean;
  delivery: string;
  descriptor: EngineContinuationDescriptor | null;
  // The planner the native background continuation asks for (LV-D1).
  plannerVersion: "smart-mix-v2" | "smart-mix-v3";
}

export interface EngineAppendedTrack {
  sequence: number;
  id: string;
  entityUid: string;
  durationMs: number;
  source: Record<string, unknown>;
}

export interface EngineQueueSnapshot {
  revision: string;
  tracks: EngineTrack[];
  currentIndex: number;
  positionMs: number;
  autoplay: boolean;
  repeat: EngineRepeatMode;
  crossfadeMs: number;
  volume: number;
  transitionPlans?: EngineTransitionPlan[];
  pendingTransitionPlans?: Promise<EngineTransitionPlan[] | undefined>;
  replanTransitionPlans?: (
    currentIndex?: number,
  ) => Promise<EngineTransitionPlan[] | undefined>;
  continuation?: EngineContinuationContext;
}

export interface EngineState extends NativeEventMetadata {
  revision: string;
  playbackState: EnginePlaybackState;
  isPlaying: boolean;
  index: number;
  positionMs: number;
  durationMs: number;
  queueSize: number;
  crossfadeMs: number;
  eqEnabled: boolean;
  mixState?: EngineMixState | null;
}

export interface EnginePositionEvent extends NativeEventMetadata {
  revision: string;
  trackId?: string;
  index: number;
  positionMs: number;
  durationMs: number;
  isPlaying: boolean;
}

export interface EngineTransitionEvent extends NativeEventMetadata {
  revision: string;
  type: EngineTransitionType;
  /** Native mix execution the event belongs to. */
  executionId?: number;
  outgoingTrackId?: string;
  incomingTrackId?: string;
  outgoingIndex?: number;
  incomingIndex?: number;
  durationMs?: number;
  startedAtNativeMs?: number;
  progress?: number;
  outgoingVolume?: number;
  incomingVolume?: number;
  finalIndex?: number;
}

export interface EngineErrorEvent extends NativeEventMetadata {
  revision: string;
  code?: number;
  message: string;
  trackId?: string;
  index?: number;
  url?: string;
  cause?: string;
  causeMessage?: string;
  httpStatus?: number;
  /**
   * The network was gone (no DNS answer, no route). Native keeps retrying and
   * resumes on its own once Android reports a network; older shells omit it.
   */
  networkRecoverable?: boolean;
}

export interface EngineTransitionCancelledEvent extends NativeEventMetadata {
  revision: string;
  executionId?: number;
  reason: string;
  afterHandoff: boolean;
}

export interface EngineEventMap {
  ready: EngineState;
  stateChanged: EngineState;
  mixStateChanged: EngineMixStateChangedEvent;
  positionChanged: EnginePositionEvent;
  playEventCheckpoint: EnginePositionEvent & { checkpointMs?: number };
  trackChanged: EnginePositionEvent & { reason?: string };
  transitionStarted: EngineTransitionEvent;
  transitionProgress: EngineTransitionEvent;
  transitionEnded: EngineTransitionEvent;
  transitionCancelled: EngineTransitionCancelledEvent;
  bufferingChanged: NativeEventMetadata & {
    revision: string;
    isBuffering: boolean;
  };
  queueEnded: NativeEventMetadata & { revision: string };
  nearQueueEnd: NativeEventMetadata & {
    revision: string;
    remainingTracks: number;
  };
  resumeAuthorizationRequired: NativeEventMetadata & {
    revision: string;
    index: number;
    positionMs: number;
    playWhenReady: boolean;
  };
  error: EngineErrorEvent;
  /** The background continuation token was rejected; JS mints a new one. */
  continuationAuthorizationRequired: NativeEventMetadata & {
    revision: string;
  };
  crossfadeChanged: NativeEventMetadata & {
    revision: string;
    crossfadeMs: number;
  };
  eqChanged: EngineEqChangedEvent;
}

export interface EngineEqChangedEvent extends NativeEventMetadata {
  revision: string;
  enabled: boolean;
  /** False when the platform effect could not be attached (flat gains, failure). */
  applied: boolean;
  trackId: string;
  source: "track" | "global";
  /** Android's audio session; other platforms may omit it. */
  audioSessionId?: number;
  gains: number[];
}

export type EngineEventName = keyof EngineEventMap;
export type EngineEventListener<K extends EngineEventName> = (
  event: EngineEventMap[K],
) => void;

export interface PlaybackEngine {
  loadQueue(snapshot: EngineQueueSnapshot): Promise<EngineState | void>;
  play(): Promise<EngineState | void>;
  pause(): Promise<EngineState | void>;
  stop(): Promise<EngineState | void>;
  seekTo(positionMs: number): Promise<EngineState | void>;
  next(): Promise<EngineState | void>;
  previous(): Promise<EngineState | void>;
  jumpTo(index: number, autoplay: boolean): Promise<EngineState | void>;
  appendTracks(tracks: EngineTrack[]): Promise<EngineState | void>;
  insertTrack(index: number, track: EngineTrack): Promise<EngineState | void>;
  removeTrack(index: number): Promise<EngineState | void>;
  reorderTrack(fromIndex: number, toIndex: number): Promise<EngineState | void>;
  setRepeat(repeat: EngineRepeatMode): Promise<EngineState | void>;
  setCrossfadeMs(ms: number): Promise<EngineState | void>;
  setVolume(volume: number): Promise<EngineState | void>;
  setPlaybackRate(rate: number): Promise<EngineState | void>;
  setEq(
    enabled: boolean,
    gains: number[],
    rampMs?: number,
  ): Promise<EngineState | void>;
  getState(): Promise<EngineState | null>;
  drainEvents(): Promise<
    Array<{ event: EngineEventName; payload: EngineEventMap[EngineEventName] }>
  >;
  on<K extends EngineEventName>(
    event: K,
    listener: EngineEventListener<K>,
  ): Promise<() => void>;
  destroy(): Promise<void>;
}

export function createQueueRevision(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
