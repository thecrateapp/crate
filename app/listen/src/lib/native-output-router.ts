import {
  isAndroidNative,
  isIosNative,
  isNative,
} from "@/lib/capacitor-runtime";
import { getNativePlaybackPlugin } from "@/lib/native-playback-plugin";
import { nativePlayerPlatform } from "@/lib/native-playback-runtime";
import {
  getNativeMediaSessionBridge,
  type NativeOutputCapabilities,
  type NativeOutputPickerResult,
  type NativeOutputRoute,
} from "@/lib/native-media-session-bridge";

export type {
  NativeOutputCapabilities,
  NativeOutputRoute,
} from "@/lib/native-media-session-bridge";

const IOS_OUTPUT_CAPABILITIES: NativeOutputCapabilities = {
  platform: "ios",
  canShowSystemOutputSwitcher: false,
  canPresentRoutePicker: true,
  canReportCurrentRoute: true,
  routePickerKind: "ios-route-picker",
};

function unavailableCapabilities(
  platform: NativeOutputCapabilities["platform"],
): NativeOutputCapabilities {
  return {
    platform,
    canShowSystemOutputSwitcher: false,
    canPresentRoutePicker: false,
    canReportCurrentRoute: false,
  };
}

/** iOS routes outputs through the native engine, which owns the audio session. */
function routesThroughIosEngine(): boolean {
  return nativePlayerPlatform() === "ios";
}

export function isNativeOutputRoutingAvailable(): boolean {
  return isNative && (isAndroidNative || isIosNative);
}

export async function getNativeOutputCapabilities(): Promise<NativeOutputCapabilities> {
  if (!isNativeOutputRoutingAvailable()) {
    return unavailableCapabilities("unknown");
  }
  if (isIosNative) {
    return routesThroughIosEngine()
      ? IOS_OUTPUT_CAPABILITIES
      : unavailableCapabilities("ios");
  }
  try {
    return await getNativeMediaSessionBridge().getOutputCapabilities();
  } catch {
    return unavailableCapabilities("android");
  }
}

export async function getNativeCurrentOutputRoute(): Promise<NativeOutputRoute | null> {
  if (!isNativeOutputRoutingAvailable()) return null;
  if (isIosNative && !routesThroughIosEngine()) return null;
  try {
    const response = isIosNative
      ? await getNativePlaybackPlugin().getCurrentRoute()
      : await getNativeMediaSessionBridge().getCurrentRoute();
    return response.route ?? null;
  } catch {
    return null;
  }
}

export async function showNativeOutputPicker(
  options: { accessibilityLabel?: string } = {},
): Promise<NativeOutputPickerResult> {
  if (
    !isNativeOutputRoutingAvailable() ||
    (isIosNative && !routesThroughIosEngine())
  ) {
    return { shown: false, reason: "Native output routing is unavailable." };
  }
  try {
    if (isIosNative) {
      return await getNativePlaybackPlugin().showOutputPicker(options);
    }
    return await getNativeMediaSessionBridge().showSystemOutputSwitcher();
  } catch {
    return { shown: false, reason: "Could not open the system output picker." };
  }
}

/**
 * Android reports route changes live. iOS has no route event yet: the output
 * menu reads the current route again whenever it opens or the window regains
 * focus.
 */
export async function onNativeOutputRouteChanged(
  listener: (route: NativeOutputRoute | null) => void,
): Promise<() => void> {
  if (!isNativeOutputRoutingAvailable() || !isAndroidNative) return () => {};
  const handle = await getNativeMediaSessionBridge().addListener(
    "routeChanged",
    (event) => {
      listener(event.route ?? null);
    },
  );
  return () => {
    void handle.remove();
  };
}
