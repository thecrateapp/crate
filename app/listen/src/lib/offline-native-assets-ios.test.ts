import { beforeEach, describe, expect, it, vi } from "vitest";

const {
  statMock,
  deleteFileMock,
  downloadFileMock,
  renameFileMock,
  ensureAssetIndexMock,
  updateAssetIndexMock,
  background,
} = vi.hoisted(() => ({
  statMock: vi.fn(),
  deleteFileMock: vi.fn(),
  downloadFileMock: vi.fn(),
  renameFileMock: vi.fn(),
  ensureAssetIndexMock: vi.fn(),
  updateAssetIndexMock: vi.fn(),
  background: {
    available: vi.fn(() => true),
    download: vi.fn(),
    enqueue: vi.fn(async () => {}),
    cancel: vi.fn(async () => {}),
    cancelProfile: vi.fn(async () => {}),
  },
}));

vi.mock(import("@capacitor/core"), async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    Capacitor: {
      ...actual.Capacitor,
      convertFileSrc: (uri: string) => `capacitor://${uri}`,
      isNativePlatform: () => true,
      getPlatform: () => "ios",
    },
  };
});

vi.mock("@capacitor/filesystem", () => ({
  Directory: { Data: "DATA" },
  Filesystem: {
    stat: statMock,
    deleteFile: deleteFileMock,
    downloadFile: downloadFileMock,
    rename: renameFileMock,
    mkdir: vi.fn(async () => undefined),
  },
}));

vi.mock("@/lib/api", () => ({
  api: vi.fn(),
  apiUrl: (path: string) => `https://api.example.test${path}`,
  getApiAuthHeaders: () => ({ Authorization: "Bearer test" }),
}));

vi.mock("@/lib/offline-storage", () => ({
  ensureOfflineNativeAssetIndexLoaded: ensureAssetIndexMock,
  getActiveOfflineProfileKey: vi.fn(),
  loadOfflineNativeAssetIndex: vi.fn(() => ({})),
  updateOfflineNativeAssetIndex: updateAssetIndexMock,
}));

vi.mock("@/lib/offline-native", () => ({
  excludeNativeOfflineAssetFromBackup: vi.fn(async () => undefined),
  verifyNativeOfflineAssets: vi.fn(),
  removeNativeOfflineAssetFiles: vi.fn(async () => undefined),
}));

vi.mock("@/lib/offline-native-downloads", () => ({
  nativeBackgroundDownloadsAvailable: background.available,
  downloadWithNativeBackgroundSession: background.download,
  enqueueNativeBackgroundDownloads: background.enqueue,
  cancelNativeBackgroundDownloads: background.cancel,
  cancelNativeBackgroundDownloadsForProfile: background.cancelProfile,
}));

import {
  cacheNativeTrackAsset,
  clearNativeOfflineAssets,
  enqueueNativeTrackDownloads,
} from "@/lib/offline-native-assets";

const track = {
  entity_uid: "track-1",
  title: "Track",
  artist: "Artist",
  format: "flac",
  stream_url: "/api/tracks/by-entity/track-1/stream",
  download_url: "/api/tracks/by-entity/track-1/download",
  byte_length: 4096,
};

const STAGE_PATH = /^offline-media\/profile\/\.track-1\.[^/]+\.part\.flac$/;

describe("iOS background offline downloads", () => {
  let index: Record<string, unknown>;

  beforeEach(() => {
    vi.clearAllMocks();
    index = {};
    background.available.mockReturnValue(true);
    background.download.mockResolvedValue({ path: "", size: 4096 });
    deleteFileMock.mockResolvedValue(undefined);
    renameFileMock.mockResolvedValue(undefined);
    statMock.mockResolvedValue({ size: 4096, uri: "file:///Documents/x" });
    ensureAssetIndexMock.mockImplementation(async () => index);
    updateAssetIndexMock.mockImplementation(async (_profile, mutate) => {
      index = await mutate(index);
    });
  });

  it("downloads to the same staging path through the background session", async () => {
    const controller = new AbortController();

    await cacheNativeTrackAsset("profile", track, controller.signal);

    expect(downloadFileMock).not.toHaveBeenCalled();
    expect(background.download).toHaveBeenCalledOnce();
    const [request, signal] = background.download.mock.calls[0]!;
    expect(request).toMatchObject({
      url: "https://api.example.test/api/tracks/by-entity/track-1/stream",
      headers: { Authorization: "Bearer test" },
      expectedBytes: 4096,
      path: expect.stringMatching(STAGE_PATH),
    });
    expect(request.key).toMatch(/^profile\|track-1\|original\|/);
    expect(signal).toBe(controller.signal);
    expect(renameFileMock).toHaveBeenCalledWith(
      expect.objectContaining({ from: request.path }),
    );
    expect(Object.values(index)[0]).toMatchObject({ state: "ready" });
  });

  it("claims with the key it enqueued", async () => {
    const keys = await enqueueNativeTrackDownloads("profile", [track]);
    await cacheNativeTrackAsset("profile", track);

    expect(background.enqueue).toHaveBeenCalledWith([
      expect.objectContaining({ key: keys[0]!.key, expectedBytes: 4096 }),
    ]);
    expect(keys).toEqual([{ assetKey: "track-1", key: keys[0]!.key }]);
    expect(background.download.mock.calls[0]![0].key).toBe(keys[0]!.key);
  });

  it("publishes nothing when the native download fails", async () => {
    background.download.mockRejectedValue(
      Object.assign(new Error("Offline download failed (unauthorized)"), {
        code: "unauthorized",
      }),
    );

    await expect(cacheNativeTrackAsset("profile", track)).rejects.toMatchObject(
      { code: "unauthorized" },
    );

    expect(renameFileMock).not.toHaveBeenCalled();
    expect(updateAssetIndexMock).not.toHaveBeenCalled();
    expect(deleteFileMock).toHaveBeenCalledWith({
      path: expect.stringMatching(STAGE_PATH),
      directory: "DATA",
    });
  });

  it("keeps Filesystem.downloadFile when the shell has no background plugin", async () => {
    background.available.mockReturnValue(false);
    downloadFileMock.mockResolvedValue({});

    await cacheNativeTrackAsset("profile", track);
    const keys = await enqueueNativeTrackDownloads("profile", [track]);

    expect(background.download).not.toHaveBeenCalled();
    expect(downloadFileMock).toHaveBeenCalledOnce();
    expect(keys).toEqual([]);
    expect(background.enqueue).not.toHaveBeenCalled();
  });

  it("cancels only the cleared profile's background downloads", async () => {
    await clearNativeOfflineAssets("profile");

    expect(background.cancelProfile).toHaveBeenCalledWith("profile");
    expect(background.cancel).not.toHaveBeenCalled();
  });

  it("enqueues one download per asset when a playlist repeats a track", async () => {
    const keys = await enqueueNativeTrackDownloads("profile", [track, track]);

    expect(keys).toHaveLength(1);
    expect(background.enqueue).toHaveBeenCalledWith([
      expect.objectContaining({ key: keys[0]!.key }),
    ]);
  });
});
