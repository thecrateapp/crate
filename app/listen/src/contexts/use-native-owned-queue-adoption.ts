import { useCallback, useRef, type MutableRefObject } from "react";

import type { PlaySource, Track } from "@/contexts/player-types";
import {
  androidNativeEngine,
  shouldUseAndroidNativePlayer,
  type NativeQueueTrack,
} from "@/lib/android-native-engine";

import type { PlaybackQueueReadiness } from "./playback-intelligence-model";

type ValueRef<T> = { readonly current: T };

/**
 * Native lists artwork as an absolute URL on the profile's server; Listen
 * keeps API paths so CrateImage authorizes and resizes them itself.
 */
export function nativeArtworkPath(
  artwork: string | undefined,
): string | undefined {
  if (!artwork) return undefined;
  if (artwork.startsWith("/api/")) return artwork;
  try {
    const url = new URL(artwork);
    return url.pathname.startsWith("/api/")
      ? `${url.pathname}${url.search}`
      : undefined;
  } catch {
    return undefined;
  }
}

export function nativeQueueTrackToTrack(track: NativeQueueTrack): Track {
  const durationMs = track.durationMs ?? 0;
  return {
    id: track.id || track.entityUid || "",
    entityUid: track.entityUid || undefined,
    title: track.title ?? "",
    artist: track.artist ?? "",
    album: track.album || undefined,
    albumCover: nativeArtworkPath(track.artwork),
    duration: durationMs > 0 ? durationMs / 1000 : undefined,
  };
}

/**
 * Adopts a queue native started itself (Android Auto, a voice request) when
 * the WebView finds one playing that it did not load: on a cold start, on
 * app resume, or live when native reports a native-owned revision JS does
 * not know. The app's queue becomes the car's queue, persisted under its
 * native revision; JS stops treating its stored queue as authoritative.
 * Returns whether it adopted one.
 *
 * Native keeps that queue's continuation (radio refill, Smart Mix plans)
 * with the device token. Edits from the app address the adopted revision
 * like any other; playing something else loads a JS queue and revision.
 */
export function useNativeOwnedQueueAdoption({
  queueRef,
  queueReadinessRef,
  jamQueueLockedRef,
  unshuffledQueueRef,
  shuffleRef,
  setShuffleState,
  setPlaySource,
  commitQueue,
  commitCurrentIndex,
  commitCurrentTime,
  commitDuration,
  commitIsPlaying,
  rememberActiveTrack,
  endPlaySession,
}: {
  queueRef: ValueRef<Track[]>;
  queueReadinessRef?: MutableRefObject<PlaybackQueueReadiness>;
  jamQueueLockedRef?: ValueRef<boolean>;
  unshuffledQueueRef: MutableRefObject<Track[] | null>;
  shuffleRef: MutableRefObject<boolean>;
  setShuffleState: (shuffle: boolean) => void;
  setPlaySource: (source: PlaySource | null) => void;
  commitQueue: (queue: Track[]) => void;
  commitCurrentIndex: (index: number) => void;
  commitCurrentTime: (time: number) => void;
  commitDuration: (duration: number) => void;
  commitIsPlaying: (isPlaying: boolean) => void;
  rememberActiveTrack: (track: Track | undefined) => void;
  /**
   * Ends the play JS was counting for its own queue. Called while JS's
   * revision is still current, so JS reports that play; native reports the
   * car queue's plays from here on (D4).
   */
  endPlaySession?: () => void;
}) {
  const inFlightRef = useRef<Promise<boolean> | null>(null);

  return useCallback((): Promise<boolean> => {
    if (!shouldUseAndroidNativePlayer()) return Promise.resolve(false);
    if (inFlightRef.current) return inFlightRef.current;
    const adopt = async (): Promise<boolean> => {
      const revisionAtStart = androidNativeEngine.currentQueueRevision();
      const queueAtStart = queueRef.current;
      const snapshot = await androidNativeEngine.getNativeOwnedQueueSnapshot();
      if (!snapshot) return false;
      // Already adopted: appended tracks follow through the continuation
      // adoption instead.
      if (snapshot.revision === revisionAtStart && queueAtStart.length > 0)
        return false;
      // The listener started something else while native answered, a queue
      // is being prepared, or a Jam owns the queue.
      const revisionNow = androidNativeEngine.currentQueueRevision();
      if (
        queueRef.current !== queueAtStart ||
        // A state read may have taken the same native revision meanwhile.
        (revisionNow !== revisionAtStart &&
          revisionNow !== snapshot.revision) ||
        queueReadinessRef?.current.ready === false ||
        jamQueueLockedRef?.current
      )
        return false;
      const tracks = snapshot.tracks.map(nativeQueueTrackToTrack);
      const index = Math.max(0, Math.min(snapshot.index, tracks.length - 1));
      const current = tracks[index];
      endPlaySession?.();
      androidNativeEngine.adoptNativeOwnedQueue(
        snapshot.revision,
        snapshot.appendedSequence,
      );
      // The car's order is the queue's order: nothing to unshuffle.
      unshuffledQueueRef.current = null;
      shuffleRef.current = false;
      setShuffleState(false);
      setPlaySource(null);
      commitQueue(tracks);
      commitCurrentIndex(index);
      commitCurrentTime(Math.max(0, snapshot.positionMs / 1000));
      const durationMs =
        snapshot.durationMs > 0
          ? snapshot.durationMs
          : (current?.duration ?? 0) * 1000;
      commitDuration(Math.max(0, durationMs / 1000));
      commitIsPlaying(snapshot.isPlaying);
      rememberActiveTrack(current);
      return true;
    };
    const run = adopt()
      .catch((error) => {
        console.warn("[native-player] native queue not adopted:", error);
        return false;
      })
      .finally(() => {
        inFlightRef.current = null;
      });
    inFlightRef.current = run;
    return run;
  }, [
    commitCurrentIndex,
    commitCurrentTime,
    commitDuration,
    commitIsPlaying,
    commitQueue,
    endPlaySession,
    jamQueueLockedRef,
    queueReadinessRef,
    queueRef,
    rememberActiveTrack,
    setPlaySource,
    setShuffleState,
    shuffleRef,
    unshuffledQueueRef,
  ]);
}
