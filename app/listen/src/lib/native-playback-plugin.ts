import {
  registerPlugin,
  type PermissionState,
  type PluginListenerHandle,
} from "@capacitor/core";

import type {
  EngineAppendedTrack,
  EngineEventListener,
  EngineEventMap,
  EngineEventName,
  EngineQueueSnapshot,
  EngineRepeatMode,
  EngineState,
  EngineTrack,
  EngineTransitionPlan,
} from "@/lib/playback-engine";
import type { SmartMixPlannerIdentifier } from "@/lib/smart-mix";
import type { NativeOutputRoute } from "@/lib/native-media-session-bridge";

/**
 * The `CrateNativePlayback` Capacitor contract every native engine (Android
 * and iOS) implements. Example payloads of each method and event live
 * in `native-playback-contract.fixtures.json`, validated by Vitest and by the
 * native unit tests so the platforms cannot drift apart.
 */

export type NativeEventEnvelope = {
  event?: EngineEventName;
  payload?: EngineEventMap[EngineEventName];
};

export type NativePlaybackPermissionStatus = {
  notifications?: PermissionState;
};

/** A track of a queue native started itself, as getQueue lists it. */
export type NativeQueueTrack = {
  id: string;
  entityUid?: string;
  title?: string;
  artist?: string;
  album?: string;
  artwork?: string;
  durationMs?: number;
};

export type NativeContinuationConfig =
  | { token: "" }
  | {
      token: string;
      apiBase: string;
      expiresAtMs: number;
      source: string;
      preferredDurationMs: number;
      allowBeatmatch: boolean;
      allowBassHandoff: boolean;
      allowLongBeatmatch: boolean;
      delivery: string;
      refill: boolean;
      plannerVersion: SmartMixPlannerIdentifier;
      sessionId?: string;
      batchIndex?: number;
      authoritativeCursor?: boolean;
    };

export type NativeAppendedTracksResult = {
  revision: string;
  tracks?: EngineAppendedTrack[];
  continuationSessionId?: string;
  continuationBatchIndex?: number;
};

export type NativePlayerPlatform = "android" | "ios";

/** What a native engine supports, as its getCapabilities reports it. */
export type NativePlaybackCapabilities = {
  platform: NativePlayerPlatform;
  contractVersion: number;
  crossfade: boolean;
  eq: boolean;
  beatmatch: boolean;
  bassHandoff: boolean;
  streamCache: boolean;
  nativePlayReporting: boolean;
};

export type CrateNativePlaybackPlugin = {
  checkPermissions(): Promise<NativePlaybackPermissionStatus>;
  requestPermissions(options?: {
    permissions?: string[];
  }): Promise<NativePlaybackPermissionStatus>;
  /** Missing on shells older than the contract fixtures (Android before phase 2). */
  getCapabilities(): Promise<NativePlaybackCapabilities>;
  getState(): Promise<EngineState>;
  getQueue(): Promise<
    EngineState & { tracks?: NativeQueueTrack[]; appendedSequence?: number }
  >;
  drainEvents(): Promise<{ events?: NativeEventEnvelope[] }>;
  getDurableEvents(): Promise<{ events?: NativeEventEnvelope[] }>;
  ackEvents(options: { sequence: number }): Promise<void>;
  setQueue(options: EngineQueueSnapshot): Promise<EngineState>;
  setTransitionPlans(options: {
    revision: string;
    transitionPlans: EngineTransitionPlan[];
  }): Promise<{ accepted: boolean }>;
  setContinuation(options: NativeContinuationConfig): Promise<void>;
  getAppendedTracks(options: {
    revision: string;
    afterSequence: number;
  }): Promise<NativeAppendedTracksResult>;
  appendTracks(options: {
    revision: string;
    tracks: EngineTrack[];
  }): Promise<EngineState>;
  insertTrack(options: {
    revision: string;
    index: number;
    track: EngineTrack;
  }): Promise<EngineState>;
  removeTrack(options: {
    revision: string;
    index: number;
  }): Promise<EngineState>;
  reorderTrack(options: {
    revision: string;
    fromIndex: number;
    toIndex: number;
  }): Promise<EngineState>;
  play(): Promise<EngineState>;
  pause(): Promise<EngineState>;
  stop(): Promise<EngineState>;
  seekTo(options: { positionMs: number }): Promise<EngineState>;
  jumpTo(options: { index: number; autoplay: boolean }): Promise<EngineState>;
  next(): Promise<EngineState>;
  previous(): Promise<EngineState>;
  setRepeat(options: { repeat: EngineRepeatMode }): Promise<EngineState>;
  setCrossfadeMs(options: { crossfadeMs: number }): Promise<EngineState>;
  setVolume(options: { volume: number }): Promise<EngineState>;
  setPlaybackRate(options: { rate: number }): Promise<EngineState>;
  setEq(options: {
    enabled: boolean;
    gains: number[];
    rampMs?: number;
  }): Promise<EngineState>;
  /** iOS: opens the system AirPlay and output picker. */
  showOutputPicker(options: {
    accessibilityLabel?: string;
  }): Promise<{ shown: boolean }>;
  /** iOS: the audio session's current output. */
  getCurrentRoute(): Promise<{ route?: NativeOutputRoute | null }>;
  addListener<K extends EngineEventName>(
    event: K,
    listener: EngineEventListener<K>,
  ): Promise<PluginListenerHandle>;
};

/** Methods only the iOS plugin implements (`iosMethods` in the fixtures). */
export type IosNativePlaybackMethodName =
  "showOutputPicker" | "getCurrentRoute";

export type NativePlaybackMethodName = Exclude<
  keyof CrateNativePlaybackPlugin,
  "addListener" | IosNativePlaybackMethodName
>;

let plugin: CrateNativePlaybackPlugin | undefined;

/** The plugin proxy, registered on first use so importing this module is free. */
export function getNativePlaybackPlugin(): CrateNativePlaybackPlugin {
  plugin ??= registerPlugin<CrateNativePlaybackPlugin>("CrateNativePlayback");
  return plugin;
}
