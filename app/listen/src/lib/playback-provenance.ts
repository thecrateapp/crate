import type { Track } from "@/contexts/player-types";

const playbackSessions = new Map<string, string>();
const playbackDeliveryProvenance = new Map<
  string,
  PlaybackDeliveryProvenance
>();

export interface PlaybackDeliveryProvenance {
  requestedPolicy: "original" | "balanced" | "data_saver";
  effectivePolicy: "original" | "balanced" | "data_saver";
  origin: "local" | "remote" | "imported";
}

function playbackSessionKey(track: Track): string {
  return (
    track.globalTrackUid ||
    track.entityUid ||
    track.remote?.remoteEntityUid ||
    track.id
  );
}

export function setPlaybackSession(
  track: Track,
  playbackSession: string | null | undefined,
): void {
  if (!playbackSession) return;
  playbackSessions.set(playbackSessionKey(track), playbackSession);
}

export function getPlaybackSession(track: Track): string | null {
  return (
    track.remote?.playbackSession ||
    playbackSessions.get(playbackSessionKey(track)) ||
    null
  );
}

// Same window the API applies to a session at the moment the play started.
const PLAYBACK_SESSION_LEEWAY_MS = 5 * 60 * 1000;

function playbackSessionCovers(token: string, atMs: number): boolean {
  try {
    const payload = token.split(".")[1];
    if (!payload) return true;
    const claims = JSON.parse(
      atob(payload.replace(/-/g, "+").replace(/_/g, "/")),
    ) as { iat?: unknown; exp?: unknown };
    if (typeof claims.iat !== "number" || typeof claims.exp !== "number") {
      return true;
    }
    return (
      claims.iat * 1000 - PLAYBACK_SESSION_LEEWAY_MS <= atMs &&
      atMs <= claims.exp * 1000 + PLAYBACK_SESSION_LEEWAY_MS
    );
  } catch {
    return true;
  }
}

/**
 * The session to report with a play that started at `startedAt`. The API
 * rejects (400) a session that was not valid then, which would drop the whole
 * play. For a local track the session adds nothing the API does not already
 * assume, so an expired one is left out; a remote track keeps it because it
 * carries the origin.
 */
export function getReportablePlaybackSession(
  track: Track,
  startedAt: string,
): string | null {
  const session = getPlaybackSession(track);
  if (!session || track.origin === "remote") return session;
  const startedAtMs = Date.parse(startedAt);
  if (Number.isNaN(startedAtMs)) return session;
  return playbackSessionCovers(session, startedAtMs) ? session : null;
}

function isPlaybackPolicy(
  value: unknown,
): value is PlaybackDeliveryProvenance["requestedPolicy"] {
  return value === "original" || value === "balanced" || value === "data_saver";
}

function isPlaybackOrigin(
  value: unknown,
): value is PlaybackDeliveryProvenance["origin"] {
  return value === "local" || value === "remote" || value === "imported";
}

export function setPlaybackDeliveryProvenance(
  track: Track,
  resolution: {
    requested_policy?: unknown;
    effective_policy?: unknown;
    content_origin?: unknown;
  },
): void {
  if (
    !isPlaybackPolicy(resolution.requested_policy) ||
    !isPlaybackPolicy(resolution.effective_policy) ||
    !isPlaybackOrigin(resolution.content_origin)
  ) {
    return;
  }
  playbackDeliveryProvenance.set(playbackSessionKey(track), {
    requestedPolicy: resolution.requested_policy,
    effectivePolicy: resolution.effective_policy,
    origin: resolution.content_origin,
  });
}

export function getPlaybackDeliveryProvenance(
  track: Track,
): PlaybackDeliveryProvenance | null {
  return playbackDeliveryProvenance.get(playbackSessionKey(track)) ?? null;
}
