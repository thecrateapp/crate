import type { NativePlaybackCapabilities } from "@/lib/native-playback-plugin";
import type { SmartMixCapabilities } from "@/lib/smart-mix";

/** The `smart_mix` block of `/api/capabilities`. */
export type SmartMixServerCapabilities = {
  available: boolean;
  planner_version: string | null;
  planner_versions?: string[];
  listen_planner_version?: string | null;
  android_native_crossfade: boolean;
  android_beatmatch: boolean;
  android_bass_handoff?: boolean;
  android_long_beatmatch?: boolean;
  // Platform-neutral names; older servers only send the android_* ones.
  native_beatmatch?: boolean;
  native_bass_handoff?: boolean;
  // iOS' own beatmatch rollout; never true while native_beatmatch is false.
  ios_beatmatch?: boolean;
};

export const UNAVAILABLE_NATIVE_SMART_MIX: Readonly<SmartMixCapabilities> =
  Object.freeze({
    available: false,
    plannerVersion: null,
    plannerVersions: [],
    listenPlannerVersion: null,
    nativeCrossfade: false,
    nativeBeatmatch: false,
    nativeBassHandoff: false,
    nativeLongBeatmatch: false,
  });

/**
 * The server allows each mode and the engine must also support it.
 *
 * Beatmatch follows the engine's platform: Android keeps `native_* ??
 * android_*`, iOS needs `ios_beatmatch`. Crossfade has a single server
 * rollout flag (`android_native_crossfade`) for every native engine; each
 * engine turns it on by reporting `crossfade` (iOS since its phase 5).
 */
export function selectNativeSmartMixCapabilities(
  server: SmartMixServerCapabilities,
  engine: NativePlaybackCapabilities,
): SmartMixCapabilities {
  const beatmatch =
    engine.platform === "ios"
      ? server.ios_beatmatch === true
      : (server.native_beatmatch ?? server.android_beatmatch) === true;
  const longBeatmatch =
    server.android_long_beatmatch === true &&
    (engine.platform !== "ios" || server.ios_beatmatch === true);
  const bassHandoff =
    engine.platform === "ios"
      ? server.ios_beatmatch === true && server.native_bass_handoff === true
      : (server.native_bass_handoff ?? server.android_bass_handoff) === true;
  return {
    available: server.available,
    plannerVersion: server.planner_version,
    plannerVersions: server.planner_versions ?? [],
    listenPlannerVersion: server.listen_planner_version ?? null,
    nativeCrossfade:
      server.android_native_crossfade === true && engine.crossfade,
    nativeBeatmatch: beatmatch && engine.beatmatch,
    nativeBassHandoff: bassHandoff && engine.bassHandoff,
    nativeLongBeatmatch: longBeatmatch && engine.beatmatch,
  };
}
