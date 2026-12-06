import { useCallback, useEffect, useRef } from "react";

import type { PlaySource, Track } from "@/contexts/player-types";
import { getTrackCacheKey } from "@/contexts/player-utils";
import { registerExitFlusher } from "@/lib/exit-flush";
import { getListenAppPlatform, getListenDeviceType } from "@/lib/listen-device";
import { postWithRetry } from "@/lib/play-event-queue";
import { toTrackReferencePayload } from "@/lib/track-reference";
import { getReportablePlaybackSession } from "@/lib/playback-provenance";

interface PlayEventSession {
  trackKey: string;
  track: Track;
  playSource: PlaySource | null;
  startedAt: string;
  trackDurationSeconds: number | null;
  lastKnownTime: number;
  listenedSeconds: number;
  maxProgressSeconds: number;
  // Opened while a Cast receiver played: never posted by JS.
  cast: boolean;
}

type FlushReason = "completed" | "skipped" | "interrupted";

const PLAY_EVENT_MIN_SECONDS = 2;
const PLAY_EVENT_DELTA_CAP_SECONDS = 5;

const neverReportedNatively = () => false;
const neverCasting = () => false;

function nowIso(): string {
  return new Date().toISOString();
}

function generateClientEventId(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `${Date.now().toString(36)}-${Math.random()
    .toString(36)
    .slice(2, 10)}`;
}

function buildSession(
  track: Track,
  source: PlaySource | null,
  snapshot: { currentTime: number; duration: number },
  cast: boolean,
): PlayEventSession {
  return {
    trackKey: getTrackCacheKey(track),
    track,
    playSource: source,
    startedAt: nowIso(),
    trackDurationSeconds:
      Number.isFinite(snapshot.duration) && snapshot.duration > 0
        ? snapshot.duration
        : null,
    lastKnownTime: snapshot.currentTime || 0,
    listenedSeconds: 0,
    maxProgressSeconds: snapshot.currentTime || 0,
    cast,
  };
}

// The API rejects started_at > ended_at; a wall clock that stepped back
// (sleep, NTP) mid-play would otherwise lose the whole event.
function endedAtIso(startedAt: string): string {
  return new Date(Math.max(Date.now(), Date.parse(startedAt))).toISOString();
}

function dispatchPlayEvent(
  session: PlayEventSession,
  reason: FlushReason,
): Promise<void> {
  if (session.track.offlineOnly) return Promise.resolve();

  const trackDurationSeconds = session.trackDurationSeconds;
  const playedSeconds = Math.max(0, session.listenedSeconds);
  const ref = toTrackReferencePayload(session.track);

  if (playedSeconds < PLAY_EVENT_MIN_SECONDS && reason !== "completed") {
    return Promise.resolve();
  }

  const completionRatio =
    trackDurationSeconds && trackDurationSeconds > 0
      ? Math.min(1, playedSeconds / trackDurationSeconds)
      : null;
  const wasCompleted = reason === "completed";
  const wasSkipped = reason === "skipped";

  return postWithRetry("/api/me/play-events", {
    client_event_id: generateClientEventId(),
    track_id: ref.track_id ?? null,
    global_track_uid: ref.global_track_uid ?? null,
    track_entity_uid: ref.entity_uid ?? null,
    track_path: ref.path || session.track.id,
    title: session.track.title,
    artist: session.track.artist,
    album: session.track.album || "",
    started_at: session.startedAt,
    ended_at: endedAtIso(session.startedAt),
    played_seconds: playedSeconds,
    track_duration_seconds: trackDurationSeconds,
    completion_ratio: completionRatio,
    was_skipped: wasSkipped,
    was_completed: wasCompleted,
    play_source_type: session.playSource?.type ?? null,
    play_source_id:
      session.playSource?.id != null ? String(session.playSource.id) : null,
    play_source_name: session.playSource?.name ?? null,
    context_artist: session.track.artist,
    context_album: session.track.album || null,
    context_playlist_id:
      session.playSource?.type === "playlist" &&
      typeof session.playSource.id === "number"
        ? session.playSource.id
        : null,
    device_type: getListenDeviceType(),
    app_platform: getListenAppPlatform(),
    playback_session: getReportablePlaybackSession(
      session.track,
      session.startedAt,
    ),
  });
}

/**
 * Tracks listening time + attribution for the currently active track.
 *
 * ## Session lifecycle is EXPLICIT
 *
 * Earlier versions rotated the session implicitly via a useEffect on
 * `currentTrack`. That was fragile: during a natural crossfade, Gapless
 * fires onnext BEFORE onfinishedtrack, so the engine (and our React
 * state) advances to the incoming track before the outgoing one has
 * emitted its completion event. If React processed the useEffect
 * between those two engine callbacks, the outgoing track's completion
 * would either be mis-attributed to the incoming song, or dropped by
 * the expectedTrack guard.
 *
 * Now the caller controls rotation explicitly:
 *   - `startSession(track, source)` — begin a new session. If one was
 *     already active for the same trackKey, updates its source only.
 *   - `flushCurrentPlayEvent(reason, expectedTrack?)` — end the current
 *     session and POST the event. expectedTrack stays as a defensive
 *     guard against bugs in the caller's lifecycle.
 *   - `rotateSession(reason, expectedTrack, nextTrack, nextSource)` —
 *     atomically flush the outgoing session and seed the next one
 *     without leaving a gap where incoming progress could be dropped.
 *
 * In practice the Context now calls `rotateSession(...)` from
 * `onTrackFinished`, keeping the completion flush and the next session
 * handoff in a single step.
 */
export function usePlayEventTracker(
  getPlaybackSnapshot: () => { currentTime: number; duration: number },
  isReportedNatively: () => boolean = neverReportedNatively,
  isCastPlayback: () => boolean = neverCasting,
) {
  const sessionRef = useRef<PlayEventSession | null>(null);
  // Whoever owns the queue revision reports its plays (Android Auto D4):
  // native posts the plays of the queues it owns (`native:*`), adopted ones
  // included. Decided when a play ends, so a play JS flushes right before it
  // loads a queue of its own still counts as native's, and the first track
  // of JS's queue (started before the native load assigns its revision)
  // counts as JS's.
  const dispatch = useCallback(
    (session: PlayEventSession, reason: FlushReason): Promise<void> => {
      // Plays on a Cast receiver are never JS's: on Android native reports
      // them from the receiver's status (CastPlayReporter); elsewhere no
      // progress reaches JS while it casts.
      if (session.cast) return Promise.resolve();
      if (isReportedNatively()) return Promise.resolve();
      return dispatchPlayEvent(session, reason);
    },
    [isReportedNatively],
  );

  const newSession = useCallback(
    (track: Track, source: PlaySource | null) =>
      buildSession(track, source, getPlaybackSnapshot(), isCastPlayback()),
    [getPlaybackSnapshot, isCastPlayback],
  );

  /**
   * Hands the open play over when a Cast session starts or ends. Starting
   * one ends the local play here, as interrupted (posted as usual, unless
   * native owns it): what the receiver plays from then on is not JS's. Ending
   * one drops the receiver's session; the next local play opens a fresh one.
   * Called when the Cast session changes and before every tracker step, so a
   * change JS heard late is still handed over before anything is counted.
   */
  const syncCastPlayback = useCallback(() => {
    const session = sessionRef.current;
    if (!session || session.cast === isCastPlayback()) return;
    sessionRef.current = null;
    void dispatch(session, "interrupted");
  }, [dispatch, isCastPlayback]);

  const startSession = useCallback(
    (track: Track | undefined, source: PlaySource | null) => {
      syncCastPlayback();
      if (!track) {
        sessionRef.current = null;
        return;
      }
      const trackKey = getTrackCacheKey(track);
      const existing = sessionRef.current;
      if (existing?.trackKey === trackKey) {
        // Same track — just refresh the source context.
        existing.playSource = source;
        return;
      }
      sessionRef.current = newSession(track, source);
    },
    [newSession, syncCastPlayback],
  );

  const flushCurrentPlayEvent = useCallback(
    (reason: FlushReason, expectedTrack?: Track) => {
      syncCastPlayback();
      const session = sessionRef.current;
      if (!session) return;
      if (expectedTrack) {
        // Defensive: if the caller names the track it expects to flush
        // and the active session is for a different track, drop the flush
        // rather than credit the wrong song. A passing guard means our
        // session rotation is correctly ordered.
        const expectedKey = getTrackCacheKey(expectedTrack);
        if (session.trackKey !== expectedKey) return;
      }
      sessionRef.current = null;
      void dispatch(session, reason);
    },
    [dispatch, syncCastPlayback],
  );

  // The app is about to quit: the open play lives only in this ref, so close
  // it now and let the caller wait for the POST.
  const flushOpenPlayForExit = useCallback((): Promise<void> => {
    syncCastPlayback();
    const session = sessionRef.current;
    if (!session) return Promise.resolve();
    sessionRef.current = null;
    return dispatch(session, "interrupted");
  }, [dispatch, syncCastPlayback]);

  useEffect(
    () => registerExitFlusher(flushOpenPlayForExit),
    [flushOpenPlayForExit],
  );

  const rotateSession = useCallback(
    (
      reason: FlushReason,
      expectedTrack: Track | undefined,
      nextTrack: Track | undefined,
      nextSource: PlaySource | null,
    ) => {
      syncCastPlayback();
      const session = sessionRef.current;
      if (!session) {
        if (nextTrack) sessionRef.current = newSession(nextTrack, nextSource);
        return;
      }
      if (expectedTrack) {
        const expectedKey = getTrackCacheKey(expectedTrack);
        if (session.trackKey !== expectedKey) return;
      }

      const nextSession = nextTrack ? newSession(nextTrack, nextSource) : null;
      sessionRef.current = nextSession;
      void dispatch(session, reason);
    },
    [dispatch, newSession, syncCastPlayback],
  );

  const recordProgress = useCallback(
    (nextTime: number, maxDeltaSeconds = PLAY_EVENT_DELTA_CAP_SECONDS) => {
      syncCastPlayback();
      const session = sessionRef.current;
      if (!session) return;
      const snapshot = getPlaybackSnapshot();
      if (
        session.trackDurationSeconds === null &&
        Number.isFinite(snapshot.duration) &&
        snapshot.duration > 0
      ) {
        session.trackDurationSeconds = snapshot.duration;
      }

      const delta = nextTime - session.lastKnownTime;
      if (delta > 0 && delta <= maxDeltaSeconds) {
        session.listenedSeconds += delta;
      }
      session.lastKnownTime = nextTime;
      session.maxProgressSeconds = Math.max(
        session.maxProgressSeconds,
        nextTime,
      );
    },
    [getPlaybackSnapshot, syncCastPlayback],
  );

  const markSeekPosition = useCallback(
    (nextTime: number) => {
      const session = sessionRef.current;
      if (!session) return;
      const snapshot = getPlaybackSnapshot();
      if (
        session.trackDurationSeconds === null &&
        Number.isFinite(snapshot.duration) &&
        snapshot.duration > 0
      ) {
        session.trackDurationSeconds = snapshot.duration;
      }
      session.lastKnownTime = nextTime;
      session.maxProgressSeconds = Math.max(
        session.maxProgressSeconds,
        nextTime,
      );
    },
    [getPlaybackSnapshot],
  );

  /**
   * Start a session only if none is active. Safe to call from engine
   * callbacks where the caller may or may not have already initialized
   * a session (e.g. restore-on-mount autoplay, where onPlay fires but
   * the Context didn't drive the transition).
   */
  const ensureSession = useCallback(
    (track: Track | undefined, source: PlaySource | null) => {
      syncCastPlayback();
      if (sessionRef.current) return;
      startSession(track, source);
    },
    [startSession, syncCastPlayback],
  );

  return {
    startSession,
    ensureSession,
    flushCurrentPlayEvent,
    rotateSession,
    markSeekPosition,
    recordProgress,
    syncCastPlayback,
  };
}
