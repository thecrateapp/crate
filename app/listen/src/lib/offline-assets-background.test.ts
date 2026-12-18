import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  available: vi.fn(() => true),
  enqueue: vi.fn(async (): Promise<string[]> => ["key-1"]),
  estimate: vi.fn(async () => 0),
  wait: vi.fn(async () => {}),
}));

vi.mock("@/lib/capacitor-runtime", () => ({
  isIosBrowser: false,
  isNative: true,
}));

vi.mock("@/lib/offline-runtime", () => ({ isOfflineNativeRuntime: true }));

vi.mock("@/lib/offline-native-downloads", () => ({
  nativeBackgroundDownloadsAvailable: mocks.available,
}));

vi.mock("@/lib/offline-scheduler", () => ({
  waitForOfflineTransferPermission: mocks.wait,
}));

vi.mock("@/lib/offline-native-assets", () => ({
  cacheNativeTrackAsset: vi.fn(),
  cancelNativeTrackDownloads: vi.fn(),
  clearNativeOfflineAssets: vi.fn(),
  deleteNativeCachedTrackAsset: vi.fn(),
  enqueueNativeTrackDownloads: mocks.enqueue,
  estimateNativeOfflineBytes: mocks.estimate,
  getNativeOfflineAssetsNeedingRefresh: vi.fn(),
  getNativeOfflinePlaybackUrl: vi.fn(),
  hasCachedNativeTrackAssets: vi.fn(),
  offlineTrackFromIdentity: vi.fn(),
}));

import { startBackgroundTrackDownloads } from "@/lib/offline-assets";

const track = (bytes: number) => ({
  entity_uid: `track-${bytes}`,
  title: "Track",
  artist: "Artist",
  stream_url: "/stream",
  download_url: "/download",
  byte_length: bytes,
});

describe("startBackgroundTrackDownloads", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.available.mockReturnValue(true);
    mocks.estimate.mockResolvedValue(0);
  });

  it("enqueues the whole set once transfers are allowed", async () => {
    const tracks = [track(10), track(20)];

    await expect(
      startBackgroundTrackDownloads("profile", tracks),
    ).resolves.toEqual(["key-1"]);

    expect(mocks.wait).toHaveBeenCalledOnce();
    expect(mocks.enqueue).toHaveBeenCalledWith("profile", tracks);
  });

  it("enqueues nothing above the storage budget", async () => {
    mocks.estimate.mockResolvedValue(9 * 1024 * 1024 * 1024);

    await expect(
      startBackgroundTrackDownloads("profile", [track(10)]),
    ).resolves.toEqual([]);
    expect(mocks.enqueue).not.toHaveBeenCalled();
  });

  it("does nothing, and does not wait, without background downloads", async () => {
    mocks.available.mockReturnValue(false);

    await expect(
      startBackgroundTrackDownloads("profile", [track(10)]),
    ).resolves.toEqual([]);
    expect(mocks.wait).not.toHaveBeenCalled();
    expect(mocks.estimate).not.toHaveBeenCalled();
    expect(mocks.enqueue).not.toHaveBeenCalled();
  });
});
