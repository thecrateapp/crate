import { Capacitor } from "@capacitor/core";
import { useSyncExternalStore } from "react";

import { isAndroidNative, isIosNative } from "@/lib/capacitor-runtime";
import {
  getNativePlaybackPlugin,
  type NativePlaybackCapabilities,
  type NativePlayerPlatform,
} from "@/lib/native-playback-plugin";
import { registerNativeMixRuntime } from "@/lib/player-playback-prefs";

// Retired preferences: a platform with a native engine never falls back to
// the web engine, so the switch to disable it (set by hand in localStorage,
// never in the UI) and the old native crossfade flag are dropped at startup.
const RETIRED_NATIVE_PLAYER_KEYS = [
  "crate-native-player-disabled",
  "crate-native-player-crossfade-enabled",
] as const;

/**
 * What the Android engine supported before it reported capabilities. Shells
 * that predate getCapabilities are Android shells, so they keep these values.
 */
export const LEGACY_ANDROID_NATIVE_CAPABILITIES: Readonly<NativePlaybackCapabilities> =
  Object.freeze({
    platform: "android",
    contractVersion: 1,
    crossfade: true,
    eq: true,
    beatmatch: true,
    bassHandoff: true,
    streamCache: true,
    nativePlayReporting: true,
  });

/**
 * What any other engine is assumed to support until it reports otherwise:
 * nothing beyond plain playback.
 */
const UNREPORTED_NATIVE_CAPABILITIES: Readonly<NativePlaybackCapabilities> =
  Object.freeze({
    platform: "ios",
    contractVersion: 0,
    crossfade: false,
    eq: false,
    beatmatch: false,
    bassHandoff: false,
    streamCache: false,
    nativePlayReporting: false,
  });

const NATIVE_PLAYBACK_PLUGIN = "CrateNativePlayback";

let reportedCapabilities: NativePlaybackCapabilities | null = null;
let capabilitiesRequest: Promise<NativePlaybackCapabilities | null> | null =
  null;
const capabilityListeners = new Set<() => void>();

/**
 * iOS plays through its native engine only in builds made with
 * VITE_IOS_NATIVE_PLAYER=true (development builds; release builds refuse the
 * flag) whose shell registers the plugin, until the engine replaces the web
 * one for good.
 */
function isIosNativePlayerEnabled(): boolean {
  return (
    isIosNative &&
    import.meta.env.VITE_IOS_NATIVE_PLAYER === "true" &&
    Capacitor.isPluginAvailable(NATIVE_PLAYBACK_PLUGIN)
  );
}

/**
 * The platform whose native engine plays in this runtime, or null where the
 * web engine plays.
 */
export function nativePlayerPlatform(): NativePlayerPlatform | null {
  if (isAndroidNative) return "android";
  return isIosNativePlayerEnabled() ? "ios" : null;
}

export function isNativePlayerAvailable(): boolean {
  return nativePlayerPlatform() !== null;
}

function clearRetiredNativePlayerPreferences(): void {
  try {
    for (const key of RETIRED_NATIVE_PLAYER_KEYS) localStorage.removeItem(key);
  } catch {
    // Storage may be unavailable; the keys are ignored anyway.
  }
}

/**
 * The native engine's capabilities: what getCapabilities reported or, until
 * it answers (or when the shell predates it), the legacy values on Android
 * and nothing anywhere else. The same object is returned until it changes.
 */
export function nativeCapabilities(): NativePlaybackCapabilities {
  if (reportedCapabilities) return reportedCapabilities;
  return nativePlayerPlatform() === "android"
    ? LEGACY_ANDROID_NATIVE_CAPABILITIES
    : UNREPORTED_NATIVE_CAPABILITIES;
}

export function subscribeNativeCapabilities(listener: () => void): () => void {
  capabilityListeners.add(listener);
  return () => {
    capabilityListeners.delete(listener);
  };
}

/** nativeCapabilities() that re-renders when getCapabilities answers. */
export function useNativeCapabilities(): NativePlaybackCapabilities {
  return useSyncExternalStore(
    subscribeNativeCapabilities,
    nativeCapabilities,
    nativeCapabilities,
  );
}

function parseCapabilities(value: unknown): NativePlaybackCapabilities | null {
  if (!value || typeof value !== "object") return null;
  const reported = value as Partial<
    Record<keyof NativePlaybackCapabilities, unknown>
  >;
  // Another platform's answer would describe an engine that does not play here.
  if (reported.platform !== nativePlayerPlatform()) return null;
  const flag = (key: keyof NativePlaybackCapabilities) =>
    reported[key] === true;
  return Object.freeze({
    platform: reported.platform as NativePlayerPlatform,
    contractVersion:
      typeof reported.contractVersion === "number"
        ? reported.contractVersion
        : 0,
    crossfade: flag("crossfade"),
    eq: flag("eq"),
    beatmatch: flag("beatmatch"),
    bassHandoff: flag("bassHandoff"),
    streamCache: flag("streamCache"),
    nativePlayReporting: flag("nativePlayReporting"),
  });
}

/** Asks the native engine once per session; null where none plays. */
export function loadNativeCapabilities(): Promise<NativePlaybackCapabilities | null> {
  if (!isNativePlayerAvailable()) return Promise.resolve(null);
  capabilitiesRequest ??= (async () => {
    try {
      const plugin = getNativePlaybackPlugin();
      if (typeof plugin.getCapabilities === "function") {
        const parsed = parseCapabilities(await plugin.getCapabilities());
        if (parsed) {
          reportedCapabilities = parsed;
          for (const listener of capabilityListeners) listener();
        }
      }
    } catch {
      // Shells older than getCapabilities keep the defaults.
    }
    return nativeCapabilities();
  })();
  return capabilitiesRequest;
}

clearRetiredNativePlayerPreferences();

registerNativeMixRuntime(
  () => isNativePlayerAvailable() && nativeCapabilities().crossfade,
);
