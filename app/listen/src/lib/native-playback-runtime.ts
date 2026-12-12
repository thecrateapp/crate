import { isAndroidNative } from "@/lib/capacitor-runtime";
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

let reportedCapabilities: NativePlaybackCapabilities | null = null;
let capabilitiesRequest: Promise<NativePlaybackCapabilities | null> | null =
  null;

/**
 * The platform whose native engine plays in this runtime, or null where the
 * web engine plays. iOS joins once its engine implements the contract.
 */
export function nativePlayerPlatform(): NativePlayerPlatform | null {
  return isAndroidNative ? "android" : null;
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
 * The native engine's capabilities: what getCapabilities reported, or the
 * legacy Android values until it answers (or when the shell predates it).
 * Only meaningful while the native player plays.
 */
export function nativeCapabilities(): NativePlaybackCapabilities {
  return reportedCapabilities ?? { ...LEGACY_ANDROID_NATIVE_CAPABILITIES };
}

function parseCapabilities(value: unknown): NativePlaybackCapabilities | null {
  if (!value || typeof value !== "object") return null;
  const reported = value as Partial<
    Record<keyof NativePlaybackCapabilities, unknown>
  >;
  if (reported.platform !== "android" && reported.platform !== "ios")
    return null;
  const flag = (key: keyof NativePlaybackCapabilities) =>
    reported[key] === true;
  return {
    platform: reported.platform,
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
  };
}

/** Asks the native engine once per session; null where none plays. */
export function loadNativeCapabilities(): Promise<NativePlaybackCapabilities | null> {
  if (!isNativePlayerAvailable()) return Promise.resolve(null);
  capabilitiesRequest ??= (async () => {
    try {
      const plugin = getNativePlaybackPlugin();
      if (typeof plugin.getCapabilities === "function") {
        reportedCapabilities =
          parseCapabilities(await plugin.getCapabilities()) ??
          reportedCapabilities;
      }
    } catch {
      // Shells older than getCapabilities keep the legacy Android values.
    }
    return nativeCapabilities();
  })();
  return capabilitiesRequest;
}

clearRetiredNativePlayerPreferences();

registerNativeMixRuntime(
  () => isNativePlayerAvailable() && nativeCapabilities().crossfade,
);
