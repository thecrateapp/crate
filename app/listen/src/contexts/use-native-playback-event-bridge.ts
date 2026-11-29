import { useCallback, useEffect, useEffectEvent, useRef } from "react";
import { useTranslation } from "react-i18next";

import type { CrossfadeTransition } from "@/contexts/player-context";
import type { Track } from "@/contexts/player-types";
import { createNativeEventAcknowledger } from "@/contexts/native-event-acknowledger";
import { subscribeNativePlayerEvents } from "@/contexts/subscribe-native-player-events";
import {
  androidNativeEngine,
  isNativeOwnedQueueRevision,
  shouldUseAndroidNativePlayer,
} from "@/lib/android-native-engine";
import type {
  EngineEventMap,
  EngineEventName,
  EnginePositionEvent,
  EngineState,
  EngineMixState,
  EngineMixStateChangedEvent,
  EngineTransitionEvent,
  NativeEventMetadata,
} from "@/lib/playback-engine";
import { resolveNativeCrossfadeTransition } from "@/lib/native-transition-visual";
import {
  nativePlaybackErrorMessage,
  persistNativePlaybackDiagnostic,
  redactDiagnosticUrl,
} from "@/contexts/use-native-buffering-recovery";
import { recordDevLog } from "@/lib/dev-logs";
import {
  beginNativePlaybackIntent,
  captureNativePlaybackRecoveryIntent,
  isNativePlaybackRecoveryIntentCurrent,
} from "@/lib/native-playback-intent";
import { notify } from "@crate/ui/lib/notify";

type ValueRef<T> = { readonly current: T };
type MutableValueRef<T> = { current: T };

export function shouldHandleNativeSideEffectEvent(
  payload: NativeEventMetadata,
  isNativeEventStale: (event: NativeEventMetadata) => boolean,
): boolean {
  return !isNativeEventStale(payload);
}

/**
 * A queue native started itself (a car) that the app does not show yet:
 * a native-owned revision JS has not adopted, or more of its tracks than
 * the app holds (native refilled it). The caller adopts, then reconciles.
 */
export function nativeQueueNeedsAdoption(
  event: { revision?: string; queueSize?: number },
  queueLength: number,
): boolean {
  if (!isNativeOwnedQueueRevision(event.revision)) return false;
  if (!androidNativeEngine.isCurrentQueueRevision(event.revision ?? ""))
    return true;
  return typeof event.queueSize === "number" && event.queueSize > queueLength;
}

// The most common trigger for resumeAuthorizationRequired is Android
// killing the whole process (not just the service) while a foreground
// media notification is alive — the native side restores a checkpoint
// with placeholder URIs and asks JS to re-supply the real queue as soon
// as it attaches an event sink, which happens right on app relaunch,
// often before the app's own persisted queue has been rehydrated into
// React state. A single immediate attempt loses that race silently
// (recoverNativeBuffering resolves to `false`, not a thrown error, so
// nothing surfaced it): retry a few times as the queue catches up
// before giving up and telling the user to open the app.
const RESUME_AUTHORIZATION_RETRY_DELAYS_MS = [0, 500, 1500, 3000];

// Play-relevant events native keeps on disk until JS acknowledges them.
const DURABLE_NATIVE_EVENTS = new Set<string>([
  "trackChanged",
  "playEventCheckpoint",
]);
const NATIVE_EVENT_ACK_DELAY_MS = 2000;
const NATIVE_NETWORK_LOST_NOTICE_ID = "native-network-lost";

type RecoverNativeBuffering = (options: {
  forceRefresh: boolean;
  probeStatus: string;
  autoplay?: boolean;
  intentGeneration?: number;
  index?: number;
  positionMs?: number;
}) => Promise<boolean>;

export async function recoverNativeResumeAuthorizationWithRetry(
  recoverNativeBuffering: RecoverNativeBuffering,
  autoplay: boolean,
  shouldContinue: () => boolean = () => true,
  cursor?: { index: number; positionMs: number },
  intentGeneration = captureNativePlaybackRecoveryIntent(),
): Promise<boolean> {
  for (const delay of RESUME_AUTHORIZATION_RETRY_DELAYS_MS) {
    if (
      !shouldContinue() ||
      !isNativePlaybackRecoveryIntentCurrent(intentGeneration)
    ) {
      return false;
    }
    if (delay > 0) {
      await new Promise((resolve) => window.setTimeout(resolve, delay));
    }
    if (
      !shouldContinue() ||
      !isNativePlaybackRecoveryIntentCurrent(intentGeneration)
    ) {
      return false;
    }
    const recovered = await recoverNativeBuffering({
      forceRefresh: false,
      probeStatus: "resume-authorization",
      autoplay,
      intentGeneration,
      index: cursor?.index,
      positionMs: cursor?.positionMs,
    });
    if (
      recovered &&
      shouldContinue() &&
      isNativePlaybackRecoveryIntentCurrent(intentGeneration)
    ) {
      return true;
    }
  }
  return false;
}

type NativeResumeAuthorizationOutcome = "recovered" | "failed" | "cancelled";

export function createNativeResumeAuthorizationCoordinator(
  recoverNativeBuffering: RecoverNativeBuffering,
) {
  let disposed = false;
  const activeRevisions = new Map<
    string,
    {
      autoplay: boolean;
      index: number;
      positionMs: number;
      promise: Promise<NativeResumeAuthorizationOutcome>;
    }
  >();

  const start = (
    event: EngineEventMap["resumeAuthorizationRequired"],
  ): Promise<NativeResumeAuthorizationOutcome> | null => {
    const autoplay = Boolean(event.playWhenReady);
    const active = activeRevisions.get(event.revision);
    if (
      disposed ||
      (active?.autoplay === autoplay &&
        active.index === event.index &&
        active.positionMs === event.positionMs)
    ) {
      return null;
    }
    const intentGeneration = beginNativePlaybackIntent();
    const recovery = recoverNativeResumeAuthorizationWithRetry(
      recoverNativeBuffering,
      autoplay,
      () => !disposed,
      { index: event.index, positionMs: event.positionMs },
      intentGeneration,
    )
      .then((recovered): NativeResumeAuthorizationOutcome => {
        if (disposed) return "cancelled";
        return recovered ? "recovered" : "failed";
      })
      .catch((error): NativeResumeAuthorizationOutcome => {
        if (disposed) return "cancelled";
        throw error;
      });
    const tracked = recovery.finally(() => {
      if (activeRevisions.get(event.revision)?.promise === tracked) {
        activeRevisions.delete(event.revision);
      }
    });
    activeRevisions.set(event.revision, {
      autoplay,
      index: event.index,
      positionMs: event.positionMs,
      promise: tracked,
    });
    return tracked;
  };

  return {
    start,
    dispose: () => {
      disposed = true;
      activeRevisions.clear();
    },
  };
}

type PlaybackStateOptions = {
  rotateIndexChange?: boolean;
  passiveLifecycle?: boolean;
};

export interface UseNativePlaybackEventBridgeParams {
  recoverAtEnd?: () => boolean;
  resumePlaybackIntelligence?: () => void;
  resetPlaybackIntelligence?: () => void;
  adoptNativeAppendedTracks?: () => Promise<void>;
  applyNativePosition: (event: EnginePositionEvent) => void;
  applyNativeState: (
    state: EngineState,
    options?: PlaybackStateOptions,
  ) => void;
  applyNativeTrackChange: (
    event: EnginePositionEvent & { reason?: string },
  ) => void;
  /** Applies a durable event replayed from a previous process. */
  applyReplayedNativeEvent?: (
    eventName: string,
    event: EnginePositionEvent & { reason?: string },
  ) => void;
  beginSoftInterruption: (reason: "stream") => void;
  bufferingIntentRef: MutableValueRef<boolean>;
  clearNativeBufferingWatchdog: () => void;
  commitIsBuffering: (isBuffering: boolean) => void;
  commitIsPlaying: (isPlaying: boolean) => void;
  crossfadeTimerRef: MutableValueRef<number | null>;
  currentIndexRef: ValueRef<number>;
  durationRef: ValueRef<number>;
  flushCurrentPlayEvent: (
    reason: "completed" | "skipped",
    track?: Track,
  ) => void;
  isNativeEventStale: (event: NativeEventMetadata) => boolean;
  queueRef: ValueRef<Track[]>;
  recoverNativeBuffering: RecoverNativeBuffering;
  retryNativePlaybackAfterAuthError: (
    nativeError: EngineEventMap["error"],
  ) => boolean;
  scheduleNativeBufferingWatchdog: () => void;
  setCrossfadeTransition: (transition: CrossfadeTransition | null) => void;
  applyNativeMixState?: (event: EngineMixStateChangedEvent) => void;
  setMixState?: (state: EngineMixState | null) => void;
}

export function useNativePlaybackEventBridge({
  recoverAtEnd,
  resumePlaybackIntelligence,
  resetPlaybackIntelligence,
  adoptNativeAppendedTracks,
  applyNativePosition,
  applyNativeState,
  applyNativeTrackChange,
  applyReplayedNativeEvent,
  beginSoftInterruption,
  bufferingIntentRef,
  clearNativeBufferingWatchdog,
  commitIsBuffering,
  commitIsPlaying,
  crossfadeTimerRef,
  currentIndexRef,
  durationRef,
  flushCurrentPlayEvent,
  isNativeEventStale,
  queueRef,
  recoverNativeBuffering,
  retryNativePlaybackAfterAuthError,
  scheduleNativeBufferingWatchdog,
  setCrossfadeTransition,
  applyNativeMixState,
  setMixState,
}: UseNativePlaybackEventBridgeParams) {
  const { t } = useTranslation();
  const tRef = useRef(t);
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const resumeAuthorizationCoordinatorRef = useRef<ReturnType<
    typeof createNativeResumeAuthorizationCoordinator
  > | null>(null);
  const handleNativeEvent = useCallback(
    <K extends EngineEventName>(eventName: K, payload: EngineEventMap[K]) => {
      if (
        setMixState &&
        androidNativeEngine.isCurrentQueueRevision &&
        !androidNativeEngine.isCurrentQueueRevision(payload.revision)
      )
        return;
      if (eventName === "positionChanged") {
        applyNativePosition(payload as EnginePositionEvent);
        return;
      }
      if (eventName === "playEventCheckpoint") {
        applyNativePosition(payload as EnginePositionEvent);
        return;
      }
      if (eventName === "stateChanged") {
        applyNativeState(payload as EngineState);
        return;
      }
      if (eventName === "mixStateChanged") {
        applyNativeMixState?.(payload as EngineMixStateChangedEvent);
        return;
      }
      if (eventName === "trackChanged") {
        applyNativeTrackChange(
          payload as EnginePositionEvent & { reason?: string },
        );
        return;
      }
      if (
        !shouldHandleNativeSideEffectEvent(
          payload as NativeEventMetadata,
          isNativeEventStale,
        )
      ) {
        return;
      }
      if (eventName === "transitionStarted") {
        const transition = resolveNativeCrossfadeTransition(
          payload as EngineTransitionEvent,
          queueRef.current,
          performance.now(),
          durationRef.current,
        );
        if (!transition) return;
        if (crossfadeTimerRef.current != null) {
          window.clearTimeout(crossfadeTimerRef.current);
        }
        setCrossfadeTransition(transition);
        crossfadeTimerRef.current = window.setTimeout(() => {
          setCrossfadeTransition(null);
          crossfadeTimerRef.current = null;
        }, transition.durationMs);
        return;
      }
      if (eventName === "transitionProgress") {
        return;
      }
      if (
        eventName === "transitionEnded" ||
        eventName === "transitionCancelled"
      ) {
        if (crossfadeTimerRef.current != null) {
          window.clearTimeout(crossfadeTimerRef.current);
          crossfadeTimerRef.current = null;
        }
        setCrossfadeTransition(null);
        // Actual technique is authoritative in mixStateChanged/snapshots. An
        // ended/cancelled visual transition may follow a newer Gapless reading.
        return;
      }
      if (eventName === "bufferingChanged") {
        const isNativeBuffering = (payload as { isBuffering: boolean })
          .isBuffering;
        commitIsBuffering(isNativeBuffering);
        if (isNativeBuffering) {
          scheduleNativeBufferingWatchdog();
        } else {
          clearNativeBufferingWatchdog();
        }
        return;
      }
      if (eventName === "nearQueueEnd") {
        // Native near-end is only a signal that the queue is getting short.
        // The regular playback-intelligence effect handles prefetching without
        // moving the cursor; advancing here skips the rest of the album/playlist.
        return;
      }
      if (eventName === "queueEnded") {
        setMixState?.(null);
        const endedTrack = queueRef.current[currentIndexRef.current];
        clearNativeBufferingWatchdog();
        flushCurrentPlayEvent("completed", endedTrack);
        commitIsPlaying(false);
        if (recoverAtEnd?.()) {
          bufferingIntentRef.current = true;
          return;
        }
        bufferingIntentRef.current = false;
        commitIsBuffering(false);
        return;
      }
      if (eventName === "resumeAuthorizationRequired") {
        const resumeEvent =
          payload as EngineEventMap["resumeAuthorizationRequired"];
        const recovery =
          resumeAuthorizationCoordinatorRef.current?.start(resumeEvent);
        if (!recovery) return;
        void recovery
          .then((outcome) => {
            if (outcome !== "failed") return;
            notify.error(tRef.current("player.native.resumeTitle"), {
              description: tRef.current("player.native.resumeDescription"),
            });
          })
          .catch((error) => {
            console.error(
              "[native-player] failed to authorize restored playback:",
              error,
            );
            notify.error(tRef.current("player.native.resumeTitle"), {
              description: tRef.current("player.native.resumeDescription"),
            });
          });
        return;
      }
      if (eventName === "error") {
        setMixState?.(null);
        const nativeError = payload as EngineEventMap["error"];
        const summary = nativePlaybackErrorMessage(nativeError);
        persistNativePlaybackDiagnostic({
          type: "error",
          ...nativeError,
          url: redactDiagnosticUrl(nativeError.url),
        });
        clearNativeBufferingWatchdog();
        console.error("[native-player] playback error:", payload);
        if (retryNativePlaybackAfterAuthError(nativeError)) {
          return;
        }
        if (nativeError.networkRecoverable) {
          // Native re-prepares the stream itself once the network is back
          // (also with the WebView frozen), so JS neither shows the raw
          // resolver error nor starts a competing recovery. The fixed id
          // keeps one notice through repeated failures of one outage.
          notify.info(tRef.current("player.native.networkLostTitle"), {
            id: NATIVE_NETWORK_LOST_NOTICE_ID,
            description: tRef.current("player.native.networkLostDescription"),
            duration: 9000,
          });
          bufferingIntentRef.current = false;
          commitIsPlaying(false);
          commitIsBuffering(false);
          return;
        }
        notify.error(tRef.current("player.native.playbackFailed"), {
          description: summary,
          duration: 9000,
        });
        bufferingIntentRef.current = false;
        commitIsPlaying(false);
        commitIsBuffering(false);
        beginSoftInterruption("stream");
      }
    },
    [
      recoverAtEnd,
      applyNativePosition,
      applyNativeState,
      applyNativeTrackChange,
      beginSoftInterruption,
      bufferingIntentRef,
      clearNativeBufferingWatchdog,
      commitIsBuffering,
      commitIsPlaying,
      crossfadeTimerRef,
      currentIndexRef,
      durationRef,
      flushCurrentPlayEvent,
      isNativeEventStale,
      queueRef,
      retryNativePlaybackAfterAuthError,
      scheduleNativeBufferingWatchdog,
      setCrossfadeTransition,
      applyNativeMixState,
      setMixState,
    ],
  );

  const reconcileNativePlayback = useCallback(
    (options: PlaybackStateOptions = {}) => {
      if (!shouldUseAndroidNativePlayer()) return;
      setMixState?.(null);
      void androidNativeEngine.getState().then((state) => {
        // getState() itself swallows native-bridge failures and resolves
        // null rather than rejecting — nothing else surfaces that, so
        // reconciliation would otherwise fail silently on every foreground.
        if (!state) {
          recordDevLog(
            "native-player",
            "foreground reconciliation failed to read native state",
            {},
            "warn",
          );
          return;
        }
        applyNativeState(state, options);
      });
    },
    [applyNativeState, setMixState],
  );

  const onNativePosition = useEffectEvent(
    (event: Parameters<typeof applyNativePosition>[0]) =>
      applyNativePosition(event),
  );
  const onNativeState = useEffectEvent(
    (event: Parameters<typeof applyNativeState>[0]) => {
      if (isNativeEventStale(event)) return;
      applyNativeState(event);
      if (event.isPlaying) resumePlaybackIntelligence?.();
      else if (event.playbackState === "paused") resetPlaybackIntelligence?.();
    },
  );
  const onNativeTrackChange = useEffectEvent(
    (event: Parameters<typeof applyNativeTrackChange>[0]) =>
      applyNativeTrackChange(event),
  );
  const onNativeEvent = useEffectEvent(
    (...args: Parameters<typeof handleNativeEvent>) =>
      handleNativeEvent(...args),
  );
  const onReplayedNativeEvent = useEffectEvent(
    (eventName: string, payload: EnginePositionEvent & { reason?: string }) =>
      applyReplayedNativeEvent?.(eventName, payload),
  );
  const onAdoptAppended = useEffectEvent(() => adoptNativeAppendedTracks?.());
  const onReconcile = useEffectEvent(
    (...args: Parameters<typeof reconcileNativePlayback>) =>
      reconcileNativePlayback(...args),
  );
  const onRecoverBuffering = useEffectEvent(
    (...args: Parameters<typeof recoverNativeBuffering>) =>
      recoverNativeBuffering(...args),
  );
  const onClearBufferingWatchdog = useEffectEvent(() =>
    clearNativeBufferingWatchdog(),
  );

  useEffect(() => {
    if (!shouldUseAndroidNativePlayer()) return;
    let disposed = false;
    const resumeAuthorizationCoordinator =
      createNativeResumeAuthorizationCoordinator(
        (...args: Parameters<typeof recoverNativeBuffering>) =>
          onRecoverBuffering(...args),
      );
    resumeAuthorizationCoordinatorRef.current = resumeAuthorizationCoordinator;
    const acknowledger = createNativeEventAcknowledger((sequence) => {
      void androidNativeEngine.acknowledgeEvents(sequence);
    }, NATIVE_EVENT_ACK_DELAY_MS);
    const observeDurable = (eventName: string, payload: unknown) => {
      if (DURABLE_NATIVE_EVENTS.has(eventName)) {
        acknowledger.observe(payload as NativeEventMetadata);
      }
    };
    let subscription: ReturnType<typeof subscribeNativePlayerEvents> | null =
      null;
    const attach = () =>
      subscribeNativePlayerEvents(androidNativeEngine, {
        positionChanged: (event) => {
          if (disposed) return;
          onNativePosition(event);
        },
        playEventCheckpoint: (event) => {
          if (disposed) return;
          onNativePosition(event);
          observeDurable("playEventCheckpoint", event);
        },
        stateChanged: (event) => {
          if (disposed) return;
          if (nativeQueueNeedsAdoption(event, queueRef.current.length)) {
            adoptThenReconcile();
            return;
          }
          onNativeState(event);
        },
        mixStateChanged: (event) => {
          if (disposed) return;
          onNativeEvent("mixStateChanged", event);
        },
        trackChanged: (event) => {
          if (disposed) return;
          if (nativeQueueNeedsAdoption(event, queueRef.current.length)) {
            adoptThenReconcile();
            observeDurable("trackChanged", event);
            return;
          }
          onNativeTrackChange(event);
          androidNativeEngine.planAhead(event.index);
          observeDurable("trackChanged", event);
        },
        transitionStarted: (event) => {
          if (disposed) return;
          onNativeEvent("transitionStarted", event);
        },
        transitionProgress: (event) => {
          if (disposed) return;
          onNativeEvent("transitionProgress", event);
        },
        transitionEnded: (event) => {
          if (disposed) return;
          onNativeEvent("transitionEnded", event);
        },
        transitionCancelled: (event) => {
          if (disposed) return;
          onNativeEvent("transitionCancelled", event);
        },
        bufferingChanged: (event) => {
          if (disposed) return;
          onNativeEvent("bufferingChanged", event);
        },
        nearQueueEnd: (event) => {
          if (disposed) return;
          onNativeEvent("nearQueueEnd", event);
        },
        queueEnded: (event) => {
          if (disposed) return;
          onNativeEvent("queueEnded", event);
        },
        resumeAuthorizationRequired: (event) => {
          if (disposed) return;
          onNativeEvent("resumeAuthorizationRequired", event);
        },
        error: (event) => {
          if (disposed) return;
          onNativeEvent("error", event);
        },
      });

    // Durable events from a previous process (the WebView froze, then the
    // process died) replay before any live listener exists. Capacitor holds
    // live events until a listener attaches, so nothing newer can advance
    // the sequence watermark or replace the queue revision under them.
    void androidNativeEngine
      .getDurableEvents()
      .then((events) => {
        if (disposed) return;
        for (const event of events) {
          onReplayedNativeEvent(
            event.event,
            event.payload as EnginePositionEvent & { reason?: string },
          );
          observeDurable(event.event, event.payload);
        }
        acknowledger.flush();
      })
      .catch((error) => {
        console.warn("[native-player] durable events not replayed:", error);
      })
      .then(() => {
        if (disposed) return;
        const attached = attach();
        subscription = attached;
        // Listeners attach one event at a time (subscription.ready), each a
        // native round trip — draining or reconciling before that finishes
        // could ask native to flush events into a listener that isn't wired
        // up yet and silently lose them. Reconciling (getState) only after
        // the drain also ensures the freshest snapshot is applied last,
        // instead of racing a stale buffered event for who gets applied
        // second.
        return attached.ready
          .then(() => {
            if (disposed) return;
            return androidNativeEngine
              .drainEvents()
              .then((events) => {
                if (disposed) return;
                for (const event of events) {
                  onNativeEvent(event.event, event.payload);
                  observeDurable(event.event, event.payload);
                }
              })
              .catch(() => {});
          })
          .then(() => {
            if (disposed) return;
            onReconcile();
          });
      })
      .catch((error) => {
        console.error("[native-player] failed to attach listeners:", error);
      });

    const adoptThenReconcile = () => {
      void Promise.resolve(onAdoptAppended())
        .catch((error) => {
          console.warn("[native-player] appended tracks not adopted:", error);
        })
        .then(() => {
          if (disposed) return;
          onReconcile({
            rotateIndexChange: true,
            passiveLifecycle: true,
          });
        });
    };
    const onNativeResume = () => {
      adoptThenReconcile();
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        adoptThenReconcile();
      } else {
        // The WebView may freeze next: acknowledge what was handled so a
        // later cold start does not replay (and double count) it.
        acknowledger.flush();
      }
    };
    window.addEventListener("crate:app-resumed", onNativeResume);
    document.addEventListener("visibilitychange", onVisibilityChange);

    return () => {
      disposed = true;
      resumeAuthorizationCoordinator.dispose();
      if (
        resumeAuthorizationCoordinatorRef.current ===
        resumeAuthorizationCoordinator
      ) {
        resumeAuthorizationCoordinatorRef.current = null;
      }
      window.removeEventListener("crate:app-resumed", onNativeResume);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      onClearBufferingWatchdog();
      acknowledger.dispose();
      subscription?.dispose();
    };
  }, []);
}
