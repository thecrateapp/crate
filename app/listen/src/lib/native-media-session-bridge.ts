import { registerPlugin, type PluginListenerHandle } from "@capacitor/core";

export interface NativeOutputCapabilities {
  platform: "android" | "ios" | "unknown";
  canShowSystemOutputSwitcher: boolean;
  canPresentRoutePicker: boolean;
  canReportCurrentRoute: boolean;
  routePickerKind?: "android-output-switcher" | "ios-route-picker";
}

export interface NativeOutputRoute {
  id: string;
  name: string;
  type: string;
  platform: "android" | "ios" | "unknown";
}

export interface NativeOutputPickerResult {
  shown?: boolean;
  reason?: string;
}

/**
 * The output routing half of Android's `CrateMediaSession` plugin. Now Playing
 * and remote commands belong to the native engine on every native shell, and
 * iOS routes outputs through `CrateNativePlayback`.
 */
type CrateMediaSessionBridge = {
  getOutputCapabilities(): Promise<NativeOutputCapabilities>;
  getCurrentRoute(): Promise<{ route?: NativeOutputRoute | null }>;
  showSystemOutputSwitcher(): Promise<NativeOutputPickerResult>;
  addListener(
    eventName: "routeChanged",
    listener: (event: { route?: NativeOutputRoute | null }) => void,
  ): Promise<PluginListenerHandle>;
};

const nativeMediaSessionBridge =
  registerPlugin<CrateMediaSessionBridge>("CrateMediaSession");

export function getNativeMediaSessionBridge(): CrateMediaSessionBridge {
  return nativeMediaSessionBridge;
}
