import {
  registerPlugin,
  type PermissionState,
  type PluginListenerHandle,
} from "@capacitor/core";

import { isAndroidNative } from "@/lib/capacitor-runtime";
import type {
  EngineAppendedTrack,
  EngineContinuationContext,
  EngineEventListener,
  EngineEventMap,
  EngineEventName,
  EngineQueueSnapshot,
  EngineRepeatMode,
  EngineState,
  EngineTrack,
  EngineTransitionPlan,
  PlaybackEngine,
} from "@/lib/playback-engine";
import {
  beginNativePlaybackIntent,
  cancelNativePlaybackRecoveryIntent,
} from "@/lib/native-playback-intent";
import {
  getPlaybackContinuationToken,
  invalidatePlaybackContinuationToken,
} from "@/lib/playback-continuation";
import {
  getSmartMixCapabilities,
  continuationLongBeatmatch,
  continuationPlanner,
  keepServerPlans,
  setSmartMixCapabilities,
  subscribeSmartMixCapabilities,
  type SmartMixCapabilities,
  type SmartMixPlannerIdentifier,
} from "@/lib/smart-mix";
import {
  getCrossfadeDurationPreference,
  NATIVE_PLAYER_DISABLED_KEY,
  registerNativeMixRuntime,
} from "@/lib/player-playback-prefs";
import { actualNativeMixState } from "./native-mix-state";

const NATIVE_PLAYER_CROSSFADE_KEY = "crate-native-player-crossfade-enabled";
const NATIVE_SMART_MIX_KILL_SWITCH_KEY = "crate-native-smart-mix-kill-switch";
const NATIVE_PLAYER_EQ_KEY = "crate-native-player-eq-enabled";
const NATIVE_READY_PROBE_DELAYS_MS = [0, 100, 250] as const;
const LOCAL_SMART_MIX_TEST_ENABLED =
  import.meta.env.VITE_CRATE_SMART_MIX_LOCAL_TEST === "true";
const LOCAL_SMART_MIX_CROSSFADE_MS = (() => {
  const parsed = Number.parseInt(
    import.meta.env.VITE_CRATE_SMART_MIX_LOCAL_CROSSFADE_MS ?? "",
    10,
  );
  return Number.isFinite(parsed)
    ? Math.max(250, Math.min(parsed, 12_000))
    : 3000;
})();

export type AndroidNativeSmartMixCapabilities = SmartMixCapabilities;

type NativeEventEnvelope = {
  event?: EngineEventName;
  payload?: EngineEventMap[EngineEventName];
};

type NativePlaybackPermissionStatus = {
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

/** A native-owned queue (a car started it) with what JS needs to adopt it. */
export type NativeOwnedQueueSnapshot = EngineState & {
  tracks: NativeQueueTrack[];
  appendedSequence: number;
};

type CrateNativePlaybackPlugin = {
  checkPermissions(): Promise<NativePlaybackPermissionStatus>;
  getQueue(): Promise<
    EngineState & { tracks?: NativeQueueTrack[]; appendedSequence?: number }
  >;
  requestPermissions(options?: {
    permissions?: string[];
  }): Promise<NativePlaybackPermissionStatus>;
  getState(): Promise<EngineState>;
  drainEvents(): Promise<{ events?: NativeEventEnvelope[] }>;
  getDurableEvents(): Promise<{ events?: NativeEventEnvelope[] }>;
  ackEvents(options: { sequence: number }): Promise<void>;
  setQueue(options: EngineQueueSnapshot): Promise<EngineState>;
  setTransitionPlans(options: {
    revision: string;
    transitionPlans: EngineTransitionPlan[];
  }): Promise<{ accepted: boolean }>;
  setContinuation(
    options:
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
        },
  ): Promise<void>;
  getAppendedTracks(options: {
    revision: string;
    afterSequence: number;
  }): Promise<{
    revision: string;
    tracks?: EngineAppendedTrack[];
    continuationSessionId?: string;
    continuationBatchIndex?: number;
  }>;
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
  addListener(
    event: "continuationAuthorizationRequired",
    listener: (event: { revision: string }) => void,
  ): Promise<PluginListenerHandle>;
  addListener<K extends EngineEventName>(
    event: K,
    listener: EngineEventListener<K>,
  ): Promise<PluginListenerHandle>;
};

/**
 * Dispatched on window after a queue load installs a new native revision,
 * so the persisted queue snapshot can record which native queue it is.
 */
export const NATIVE_QUEUE_REVISION_EVENT = "crate:native-queue-revision";

/**
 * Revisions of queues native started itself (Android Auto and other media
 * browsers resolve them through the device API). JS never loaded them, so it
 * must not replace one with its persisted queue; it adopts them instead
 * (getNativeOwnedQueueSnapshot + adoptNativeOwnedQueue), and the revision
 * stays native-owned until JS loads a queue of its own.
 */
export const NATIVE_OWNED_REVISION_PREFIX = "native:";

export function isNativeOwnedQueueRevision(
  revision: string | null | undefined,
): boolean {
  return (
    typeof revision === "string" &&
    revision.startsWith(NATIVE_OWNED_REVISION_PREFIX)
  );
}

/**
 * True while the Android native player holds a queue native owns, adopted
 * or not: native reports its plays (`NativePlayReporter`, Android Auto D4),
 * so JS's play tracker must not.
 */
export function isPlayReportedNatively(): boolean {
  return (
    shouldUseAndroidNativePlayer() &&
    isNativeOwnedQueueRevision(androidNativeEngine.currentQueueRevision())
  );
}

const nativePlayback = registerPlugin<CrateNativePlaybackPlugin>(
  "CrateNativePlayback",
);

export function isAndroidNativePlayerAvailable(): boolean {
  return isAndroidNative;
}

registerNativeMixRuntime(isAndroidNativePlayerAvailable);

export function shouldUseAndroidNativePlayer(): boolean {
  if (!isAndroidNativePlayerAvailable()) return false;
  try {
    localStorage.removeItem(NATIVE_PLAYER_CROSSFADE_KEY);
    return localStorage.getItem(NATIVE_PLAYER_DISABLED_KEY) !== "true";
  } catch {
    return true;
  }
}

export function setAndroidNativePlayerEnabled(enabled: boolean): void {
  try {
    if (enabled) {
      localStorage.removeItem(NATIVE_PLAYER_DISABLED_KEY);
    } else {
      localStorage.setItem(NATIVE_PLAYER_DISABLED_KEY, "true");
    }
    window.dispatchEvent(new CustomEvent("crate:native-player-pref-changed"));
  } catch {
    // Preference changes are best-effort in constrained storage modes.
  }
}

export function continuationWithModes(
  context: EngineContinuationContext | undefined,
  capabilities: SmartMixCapabilities,
): EngineContinuationContext | null {
  const plannerVersion = continuationPlanner(capabilities);
  const allowLongBeatmatch = continuationLongBeatmatch(capabilities);
  if (
    !context ||
    (context.allowBeatmatch === capabilities.androidBeatmatch &&
      context.allowBassHandoff === capabilities.androidBassHandoff &&
      context.allowLongBeatmatch === allowLongBeatmatch &&
      context.plannerVersion === plannerVersion)
  ) {
    return null;
  }
  return {
    ...context,
    allowBeatmatch: capabilities.androidBeatmatch,
    allowBassHandoff: capabilities.androidBassHandoff,
    allowLongBeatmatch,
    plannerVersion,
  };
}

export function setAndroidNativeSmartMixCapabilities(
  capabilities: AndroidNativeSmartMixCapabilities,
): void {
  setSmartMixCapabilities(capabilities);
}

export function setAndroidNativeSmartMixKillSwitch(enabled: boolean): void {
  try {
    if (enabled) {
      localStorage.setItem(NATIVE_SMART_MIX_KILL_SWITCH_KEY, "true");
    } else {
      localStorage.removeItem(NATIVE_SMART_MIX_KILL_SWITCH_KEY);
    }
  } catch {
    // The kill switch fails closed through the other rollout gates.
  }
}

function isAndroidNativeSmartMixKilled(): boolean {
  try {
    return localStorage.getItem(NATIVE_SMART_MIX_KILL_SWITCH_KEY) === "true";
  } catch {
    return true;
  }
}

function effectiveNativeCrossfadeMs(requestedMs: number): number {
  if (requestedMs <= 0 || isAndroidNativeSmartMixKilled()) return 0;
  if (LOCAL_SMART_MIX_TEST_ENABLED) return LOCAL_SMART_MIX_CROSSFADE_MS;
  const capabilities = getSmartMixCapabilities();
  if (!capabilities.available || !capabilities.androidNativeCrossfade) {
    return 0;
  }
  return requestedMs;
}

export function isAndroidNativeEqEnabled(): boolean {
  try {
    return localStorage.getItem(NATIVE_PLAYER_EQ_KEY) !== "false";
  } catch {
    return true;
  }
}

export class AndroidNativeEngine implements PlaybackEngine {
  private readyPromise: Promise<void> | null = null;
  private queueRevision = "";
  private queueGeneration = 0;
  private notificationPermissionPrompted = false;
  private queueMixRequested = false;
  private appliedCrossfadeMs: number | null = null;
  private replanTransitionPlans:
    | ((currentIndex?: number) => Promise<EngineTransitionPlan[] | undefined>)
    | undefined;
  private planInstallGeneration = 0;
  private installedPlans: EngineTransitionPlan[] = [];
  private continuationContext: EngineContinuationContext | undefined;
  private adoptedSequence = 0;
  private continuationGeneration = 0;
  private backgroundContinuationConfigured = false;
  private continuationExpiresAtMs = 0;
  private repeatMode: EngineRepeatMode = "off";
  private continuationAuthorizationRenewed = false;
  private continuationAuthorizationListener: PluginListenerHandle | undefined;
  private continuationListenerPromise: Promise<void> | undefined;
  private continuationCursor: {
    sessionId: string;
    batchIndex: number;
  } | null = null;
  private readonly clearContinuationAuthorization = () => {
    this.queueGeneration += 1;
    this.planInstallGeneration += 1;
    this.continuationGeneration += 1;
    this.backgroundContinuationConfigured = false;
    this.continuationContext = undefined;
    this.continuationCursor = null;
    invalidatePlaybackContinuationToken();
    if (isAndroidNativePlayerAvailable()) {
      void Promise.resolve(nativePlayback.setContinuation({ token: "" })).catch(
        (error) => {
          console.warn(
            "[native-playback] continuation authorization not cleared:",
            error,
          );
        },
      );
    }
  };

  constructor() {
    subscribeSmartMixCapabilities((capabilities) => {
      void this.applySmartMixPreference();
      this.replanForCapabilities();
      const context = continuationWithModes(
        this.continuationContext,
        capabilities,
      );
      if (context) {
        this.continuationContext = context;
        void this.configureContinuation();
      }
    });
    if (typeof window !== "undefined") {
      window.addEventListener("crate:app-resumed", () => {
        if (
          this.continuationContext &&
          (this.queueMixRequested ||
            this.continuationContext.descriptor !== null) &&
          this.continuationExpiresAtMs <= Date.now()
        )
          void this.configureContinuation();
      });
      window.addEventListener(
        "crate:auth-runtime-reset",
        this.clearContinuationAuthorization,
      );
    }
  }

  planAhead(currentIndex: number): void {
    this.replanForCapabilities(currentIndex);
  }

  private replanForCapabilities(currentIndex?: number): void {
    const replan = this.replanTransitionPlans;
    if (!replan || !this.queueMixRequested) return;
    const revision = this.queueRevision;
    void replan(currentIndex)
      .then((transitionPlans) => {
        if (!transitionPlans?.length) return;
        return this.installTransitionPlans(
          revision,
          Promise.resolve(transitionPlans),
        );
      })
      .catch((error) => {
        console.warn(
          "[native-playback] transition plans not replanned:",
          error,
        );
      });
  }

  private async applySmartMixPreference(): Promise<void> {
    if (!this.queueMixRequested) return;
    const crossfadeMs = effectiveNativeCrossfadeMs(
      getCrossfadeDurationPreference() * 1000,
    );
    if (crossfadeMs === this.appliedCrossfadeMs) return;
    this.appliedCrossfadeMs = crossfadeMs;
    try {
      await this.ensureReady();
      await nativePlayback.setCrossfadeMs({ crossfadeMs });
    } catch (error) {
      console.warn(
        "[native-playback] Smart Mix preference not applied:",
        error,
      );
    }
  }

  private async ensureReady(): Promise<void> {
    for (const delayMs of NATIVE_READY_PROBE_DELAYS_MS) {
      if (delayMs > 0) {
        await new Promise<void>((resolve) => {
          window.setTimeout(resolve, delayMs);
        });
      }
      try {
        await nativePlayback.getState();
        return;
      } catch {
        // The Capacitor plugin may still be binding the service after WebView load.
      }
    }

    if (!this.readyPromise) {
      this.readyPromise = new Promise((resolve, reject) => {
        let settled = false;
        let handle: PluginListenerHandle | null = null;
        const timeout = window.setTimeout(() => {
          if (settled) return;
          settled = true;
          void handle?.remove();
          this.readyPromise = null;
          reject(new Error("Native playback service did not become ready"));
        }, 3000);

        void nativePlayback
          .addListener("ready", () => {
            if (settled) return;
            settled = true;
            window.clearTimeout(timeout);
            void handle?.remove();
            this.readyPromise = null;
            resolve();
          })
          .then((listenerHandle) => {
            handle = listenerHandle;
          })
          .catch((error) => {
            if (settled) return;
            settled = true;
            window.clearTimeout(timeout);
            this.readyPromise = null;
            reject(error);
          });
      });
    }

    await this.readyPromise;
  }

  private async ensureNotificationPermission(): Promise<void> {
    if (this.notificationPermissionPrompted) return;
    this.notificationPermissionPrompted = true;

    try {
      const permissions = await nativePlayback.checkPermissions();
      if (permissions.notifications === "granted") return;
      await nativePlayback.requestPermissions({
        permissions: ["notifications"],
      });
    } catch {
      // Notification permission is best-effort; playback must keep working if declined.
    }
  }

  async loadQueue(snapshot: EngineQueueSnapshot): Promise<EngineState> {
    this.queueRevision = snapshot.revision;
    const generation = ++this.queueGeneration;
    const pendingGeneration = ++this.planInstallGeneration;
    await this.ensureReady();
    if (generation !== this.queueGeneration)
      throw new Error("Native queue load superseded");
    if (snapshot.autoplay) {
      await this.ensureNotificationPermission();
    }
    if (generation !== this.queueGeneration)
      throw new Error("Native queue load superseded");
    const {
      pendingTransitionPlans,
      replanTransitionPlans,
      continuation,
      ...queue
    } = snapshot;
    this.replanTransitionPlans = replanTransitionPlans;
    this.installedPlans = [];
    this.continuationContext = continuation;
    this.continuationCursor = null;
    this.backgroundContinuationConfigured = false;
    this.repeatMode = queue.repeat;
    this.continuationAuthorizationRenewed = false;
    this.continuationGeneration += 1;
    this.adoptedSequence = 0;
    await this.ensureContinuationAuthorizationListener();
    if (generation !== this.queueGeneration)
      throw new Error("Native queue load superseded");
    this.queueMixRequested = queue.crossfadeMs > 0;
    this.appliedCrossfadeMs = effectiveNativeCrossfadeMs(queue.crossfadeMs);
    const state = await nativePlayback.setQueue({
      ...queue,
      crossfadeMs: this.appliedCrossfadeMs,
    });
    if (generation !== this.queueGeneration)
      throw new Error("Native queue load superseded");
    if (typeof window !== "undefined") {
      window.dispatchEvent(new Event(NATIVE_QUEUE_REVISION_EVENT));
    }
    if (pendingTransitionPlans) {
      void this.installTransitionPlans(
        queue.revision,
        pendingTransitionPlans,
        pendingGeneration,
      );
    }
    this.replanForCapabilities();
    void this.configureContinuation();
    return {
      ...state,
      mixState: actualNativeMixState(state.mixState, state.revision),
    };
  }

  async takeAppendedTracks(): Promise<EngineAppendedTrack[]> {
    const revision = this.queueRevision;
    const result = await nativePlayback.getAppendedTracks({
      revision,
      afterSequence: this.adoptedSequence,
    });
    if (result.revision !== revision || revision !== this.queueRevision) {
      return [];
    }
    const descriptor = this.continuationContext?.descriptor;
    if (
      descriptor?.sessionId &&
      result.continuationSessionId === descriptor.sessionId &&
      typeof result.continuationBatchIndex === "number"
    ) {
      const known = this.continuationCursor;
      this.continuationCursor = {
        sessionId: descriptor.sessionId,
        batchIndex: Math.max(
          known?.sessionId === descriptor.sessionId ? known.batchIndex : 0,
          descriptor.batchIndex ?? (descriptor.kind === "shaped_radio" ? 1 : 0),
          result.continuationBatchIndex,
        ),
      };
    }
    const tracks = result.tracks ?? [];
    for (const track of tracks) {
      this.adoptedSequence = Math.max(this.adoptedSequence, track.sequence);
    }
    return tracks;
  }

  getContinuationCursor() {
    return this.continuationCursor;
  }

  hasBackgroundContinuation(): boolean {
    return (
      this.backgroundContinuationConfigured &&
      this.repeatMode === "off" &&
      Date.now() < this.continuationExpiresAtMs
    );
  }

  async setContinuationCursor(
    cursor: { sessionId: string; batchIndex: number },
    authoritative = false,
  ): Promise<void> {
    const context = this.continuationContext;
    if (
      !context?.descriptor ||
      context.descriptor.sessionId !== cursor.sessionId
    )
      return;
    const known = this.continuationCursor;
    const sameSession = known?.sessionId === cursor.sessionId;
    const batchIndex =
      !authoritative && sameSession
        ? Math.max(known.batchIndex, cursor.batchIndex)
        : cursor.batchIndex;
    this.continuationCursor = { sessionId: cursor.sessionId, batchIndex };
    this.continuationContext = {
      ...context,
      descriptor: { ...context.descriptor, ...this.continuationCursor },
    };
    await this.configureContinuation(authoritative);
  }

  async setContinuationContext(
    context?: EngineContinuationContext,
  ): Promise<void> {
    this.continuationContext = context;
    await this.configureContinuation();
  }

  private async ensureContinuationAuthorizationListener(): Promise<void> {
    if (!this.continuationListenerPromise) {
      this.continuationListenerPromise = (async () => {
        this.continuationAuthorizationListener =
          await nativePlayback.addListener(
            "continuationAuthorizationRequired",
            (event) => {
              if (
                event.revision !== this.queueRevision ||
                !this.continuationContext
              )
                return;
              this.backgroundContinuationConfigured = false;
              invalidatePlaybackContinuationToken();
              if (this.continuationAuthorizationRenewed) return;
              this.continuationAuthorizationRenewed = true;
              void this.configureContinuation();
            },
          );
      })();
    }
    await this.continuationListenerPromise;
  }

  private async configureContinuation(
    authoritativeCursor = false,
  ): Promise<void> {
    const context = this.continuationContext;
    const generation = ++this.continuationGeneration;
    if (isNativeOwnedQueueRevision(this.queueRevision)) {
      // Native continues the queues it started with the device token and
      // ignores JS configurations for them: mint no continuation token.
      this.backgroundContinuationConfigured = false;
      return;
    }
    try {
      if (
        !context ||
        (!this.queueMixRequested && context.descriptor === null) ||
        (typeof navigator !== "undefined" && navigator.onLine === false)
      ) {
        this.backgroundContinuationConfigured = false;
        this.continuationExpiresAtMs = 0;
        await nativePlayback.setContinuation({ token: "" });
        return;
      }
      const continuationToken = await getPlaybackContinuationToken(
        context.descriptor,
      );
      if (
        context !== this.continuationContext ||
        generation !== this.continuationGeneration
      )
        return;
      const descriptor = context.descriptor;
      const cursor =
        descriptor?.sessionId === this.continuationCursor?.sessionId
          ? this.continuationCursor
          : null;
      await nativePlayback.setContinuation({
        ...continuationToken,
        source: context.source,
        preferredDurationMs: context.preferredDurationMs,
        allowBeatmatch: context.allowBeatmatch,
        allowBassHandoff: context.allowBassHandoff,
        allowLongBeatmatch: context.allowLongBeatmatch,
        delivery: context.delivery,
        refill: context.descriptor !== null && this.repeatMode === "off",
        plannerVersion: context.plannerVersion,
        ...(authoritativeCursor ? { authoritativeCursor: true } : {}),
        ...(descriptor?.sessionId
          ? {
              sessionId: descriptor.sessionId,
              batchIndex: Math.max(
                cursor?.batchIndex ?? 0,
                descriptor.batchIndex ??
                  (descriptor.kind === "shaped_radio" ? 1 : 0),
              ),
            }
          : {}),
      });
      if (
        generation === this.continuationGeneration &&
        context === this.continuationContext
      ) {
        this.backgroundContinuationConfigured =
          descriptor !== null && this.repeatMode === "off";
        this.continuationExpiresAtMs = continuationToken.expiresAtMs;
      }
    } catch (error) {
      if (generation === this.continuationGeneration)
        this.backgroundContinuationConfigured = false;
      console.warn("[native-playback] continuation not configured:", error);
    }
  }

  private async installTransitionPlans(
    revision: string,
    pendingPlans: Promise<EngineTransitionPlan[] | undefined>,
    generation = ++this.planInstallGeneration,
  ): Promise<void> {
    try {
      const transitionPlans = await pendingPlans;
      if (
        !transitionPlans?.length ||
        revision !== this.queueRevision ||
        generation !== this.planInstallGeneration
      ) {
        return;
      }
      const mergedPlans = keepServerPlans(this.installedPlans, transitionPlans);
      await nativePlayback.setTransitionPlans({
        revision,
        transitionPlans: mergedPlans,
      });
      if (revision === this.queueRevision) {
        this.installedPlans = mergedPlans;
      }
    } catch (error) {
      console.warn("[native-playback] transition plans not installed:", error);
    }
  }

  async play(): Promise<EngineState> {
    beginNativePlaybackIntent();
    await this.ensureReady();
    await this.ensureNotificationPermission();
    return nativePlayback.play();
  }

  async pause(): Promise<EngineState> {
    cancelNativePlaybackRecoveryIntent("pause");
    await this.ensureReady();
    return nativePlayback.pause();
  }

  async stop(): Promise<EngineState> {
    cancelNativePlaybackRecoveryIntent("stop");
    await this.ensureReady();
    return nativePlayback.stop();
  }

  async seekTo(positionMs: number): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.seekTo({ positionMs });
  }

  async next(): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.next();
  }

  async previous(): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.previous();
  }

  async jumpTo(index: number, autoplay: boolean): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.jumpTo({ index, autoplay });
  }

  async appendTracks(tracks: EngineTrack[]): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.appendTracks({
      revision: this.queueRevision,
      tracks,
    });
  }

  async insertTrack(index: number, track: EngineTrack): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.insertTrack({
      revision: this.queueRevision,
      index,
      track,
    });
  }

  async removeTrack(index: number): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.removeTrack({ revision: this.queueRevision, index });
  }

  async reorderTrack(fromIndex: number, toIndex: number): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.reorderTrack({
      revision: this.queueRevision,
      fromIndex,
      toIndex,
    });
  }

  async setRepeat(repeat: EngineRepeatMode): Promise<EngineState> {
    this.repeatMode = repeat;
    await this.ensureReady();
    const state = await nativePlayback.setRepeat({ repeat });
    await this.configureContinuation();
    return state;
  }

  async setCrossfadeMs(crossfadeMs: number): Promise<EngineState> {
    await this.ensureReady();
    const mixRequested = crossfadeMs > 0;
    const mixChanged = mixRequested !== this.queueMixRequested;
    this.queueMixRequested = mixRequested;
    this.appliedCrossfadeMs = effectiveNativeCrossfadeMs(crossfadeMs);
    const state = await nativePlayback.setCrossfadeMs({
      crossfadeMs: this.appliedCrossfadeMs,
    });
    if (mixChanged) void this.configureContinuation();
    return state;
  }

  async setVolume(volume: number): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.setVolume({ volume });
  }

  async setPlaybackRate(rate: number): Promise<EngineState> {
    await this.ensureReady();
    return nativePlayback.setPlaybackRate({ rate });
  }

  async setEq(
    enabled: boolean,
    gains: number[],
    rampMs?: number,
  ): Promise<EngineState> {
    await this.ensureReady();
    if (!isAndroidNativeEqEnabled()) {
      return nativePlayback.setEq({ enabled: false, gains: [], rampMs: 0 });
    }
    return nativePlayback.setEq({ enabled, gains, rampMs });
  }

  async getState(): Promise<EngineState | null> {
    const generation = this.queueGeneration;
    try {
      await this.ensureReady();
      const state = await nativePlayback.getState();
      if (
        generation !== this.queueGeneration ||
        (this.queueRevision && state.revision !== this.queueRevision)
      )
        return null;
      if (state.revision) this.queueRevision = state.revision;
      return {
        ...state,
        mixState: actualNativeMixState(state.mixState, state.revision),
      };
    } catch {
      return null;
    }
  }

  currentQueueRevision(): string {
    return this.queueRevision;
  }

  /**
   * On a cold start the WebView knows which native queue its persisted
   * snapshot came from before anything is loaded. Adopting that revision
   * makes state reads and events from any other native queue stale, so the
   * native checkpoint can only win when it describes the same queue.
   */
  adoptPersistedQueueRevision(revision: string): void {
    if (!revision || this.queueRevision) return;
    this.queueRevision = revision;
  }

  /**
   * The queue native is holding when native started it itself (a car), read
   * past the adopted revision filter of getState(). Null when native holds
   * nothing, a JS-loaded queue, or the shell is too old to say.
   */
  async getNativeOwnedQueue(): Promise<{
    revision: string;
    queueSize: number;
  } | null> {
    try {
      await this.ensureReady();
      const state = await nativePlayback.getState();
      if (!isNativeOwnedQueueRevision(state.revision) || !(state.queueSize > 0))
        return null;
      return { revision: state.revision, queueSize: state.queueSize };
    } catch {
      return null;
    }
  }

  /**
   * A native-owned queue with its tracks, for JS to adopt. Null when native
   * holds nothing or a JS-loaded queue, or the shell predates getQueue.
   */
  async getNativeOwnedQueueSnapshot(): Promise<NativeOwnedQueueSnapshot | null> {
    try {
      await this.ensureReady();
      const queue = await nativePlayback.getQueue();
      const tracks = Array.isArray(queue.tracks) ? queue.tracks : [];
      if (!isNativeOwnedQueueRevision(queue.revision) || tracks.length === 0)
        return null;
      return {
        ...queue,
        mixState: actualNativeMixState(queue.mixState, queue.revision),
        tracks,
        appendedSequence:
          typeof queue.appendedSequence === "number"
            ? queue.appendedSequence
            : 0,
      };
    } catch {
      return null;
    }
  }

  /**
   * JS takes over a queue native started itself: its events become current
   * and later edits (next, reorder, append) address it. Nothing JS planned
   * or configured for its previous queue carries over. Native keeps that
   * queue's continuation (device token) until JS loads a queue of its own,
   * which gets a JS revision again.
   */
  adoptNativeOwnedQueue(revision: string, appendedSequence = 0): void {
    if (!isNativeOwnedQueueRevision(revision)) return;
    this.queueRevision = revision;
    this.queueGeneration += 1;
    this.planInstallGeneration += 1;
    this.continuationGeneration += 1;
    this.replanTransitionPlans = undefined;
    this.installedPlans = [];
    this.continuationContext = undefined;
    this.continuationCursor = null;
    this.backgroundContinuationConfigured = false;
    this.continuationExpiresAtMs = 0;
    this.adoptedSequence = Math.max(0, appendedSequence);
  }

  /**
   * Play-relevant events native kept on disk because the WebView may never
   * have processed them (frozen in the background, then the process died).
   * They survive until acknowledged, so a cold start can replay them.
   */
  async getDurableEvents(): Promise<
    Array<{ event: EngineEventName; payload: EngineEventMap[EngineEventName] }>
  > {
    try {
      await this.ensureReady();
      const response = await nativePlayback.getDurableEvents();
      return (response.events ?? []).flatMap((event) => {
        if (!event.event || !event.payload) return [];
        return [{ event: event.event, payload: event.payload }];
      });
    } catch {
      // Older native shells have no durable log.
      return [];
    }
  }

  async acknowledgeEvents(sequence: number): Promise<void> {
    if (!Number.isFinite(sequence) || sequence <= 0) return;
    try {
      await nativePlayback.ackEvents({ sequence });
    } catch {
      // Older native shells have no durable log to prune.
    }
  }

  isCurrentQueueRevision(revision: string): boolean {
    if (!this.queueRevision) return true;
    return revision === this.queueRevision;
  }

  async drainEvents(): Promise<
    Array<{ event: EngineEventName; payload: EngineEventMap[EngineEventName] }>
  > {
    await this.ensureReady();
    const response = await nativePlayback.drainEvents();
    return (response.events ?? []).flatMap((event) => {
      if (!event.event || !event.payload) return [];
      return [{ event: event.event, payload: event.payload }];
    });
  }

  async on<K extends EngineEventName>(
    event: K,
    listener: EngineEventListener<K>,
  ): Promise<() => void> {
    const handle = await nativePlayback.addListener(event, listener);
    return () => {
      void handle.remove();
    };
  }

  async destroy(): Promise<void> {
    this.clearContinuationAuthorization();
    window.removeEventListener(
      "crate:auth-runtime-reset",
      this.clearContinuationAuthorization,
    );
    await this.continuationAuthorizationListener?.remove();
    this.continuationAuthorizationListener = undefined;
    this.continuationListenerPromise = undefined;
    cancelNativePlaybackRecoveryIntent("stop");
    await this.ensureReady();
    await nativePlayback.stop();
  }
}

export const androidNativeEngine = new AndroidNativeEngine();
