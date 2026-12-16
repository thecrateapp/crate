import { beforeEach, describe, expect, it, vi } from "vitest";

import type { NativePlayerPlatform } from "@/lib/native-playback-plugin";

const engine = vi.hoisted(() => ({
  platform: null as NativePlayerPlatform | null,
}));

vi.mock("@/lib/offline-runtime", () => ({ isOfflineNativeRuntime: true }));

vi.mock("@/lib/native-playback-runtime", () => ({
  nativePlayerPlatform: () => engine.platform,
}));

vi.mock("@/lib/offline-storage", () => ({
  ensureOfflineNativeAssetIndexLoaded: vi.fn(),
  getActiveOfflineProfileKey: () => "profile-1",
  loadOfflineNativeAssetIndex: () => ({
    trackA: {
      assetKey: "trackA",
      path: "offline-media/track-a.flac",
      uri: "file:///var/mobile/Containers/Data/Application/A/Library/NoCloud/offline-media/track-a.flac",
      playbackUrl:
        "capacitor://localhost/_capacitor_file_/offline-media/track-a.flac",
    },
  }),
  saveOfflineNativeAssetIndex: vi.fn(),
  updateOfflineNativeAssetIndex: vi.fn(),
}));

import { getNativeOfflinePlaybackUrl } from "@/lib/offline-native-assets";

describe("native offline playback URLs", () => {
  beforeEach(() => {
    engine.platform = null;
  });

  it.each(["android", "ios"] as const)(
    "hands the %s native engine the local file",
    (platform) => {
      engine.platform = platform;

      expect(
        getNativeOfflinePlaybackUrl("trackA", null, { target: "native" }),
      ).toBe(
        "file:///var/mobile/Containers/Data/Application/A/Library/NoCloud/offline-media/track-a.flac",
      );
    },
  );

  it("gives the WebView its bridged URL", () => {
    engine.platform = "ios";

    expect(getNativeOfflinePlaybackUrl("trackA")).toBe(
      "capacitor://localhost/_capacitor_file_/offline-media/track-a.flac",
    );
  });

  it("gives the bridged URL to a native target when the web engine plays", () => {
    expect(
      getNativeOfflinePlaybackUrl("trackA", null, { target: "native" }),
    ).toBe("capacitor://localhost/_capacitor_file_/offline-media/track-a.flac");
  });
});
