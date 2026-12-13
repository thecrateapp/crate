import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const getKeyMock = vi.hoisted(() =>
  vi.fn<(track: unknown) => string>(() => "track-1"),
);

const artworkMocks = vi.hoisted(() => ({
  cache: vi.fn(async () => {}),
  prune: vi.fn(async () => {}),
}));
vi.mock("@/lib/offline-artwork", () => ({
  cacheOfflineArtwork: artworkMocks.cache,
  pruneOfflineArtwork: artworkMocks.prune,
}));

const {
  apiMock,
  cacheTrackAssetMock,
  commitSnapshotMock,
  snapshotRef,
  startBackgroundMock,
  cancelBackgroundMock,
  backgroundAvailableMock,
} = vi.hoisted(() => ({
  startBackgroundMock: vi.fn<
    (...args: unknown[]) => Promise<Array<{ assetKey: string; key: string }>>
  >(async () => []),
  backgroundAvailableMock: vi.fn(() => false),
  cancelBackgroundMock: vi.fn(async () => {}),
  apiMock: vi.fn(),
  cacheTrackAssetMock: vi.fn(),
  commitSnapshotMock: vi.fn(),
  snapshotRef: { current: { items: {} as Record<string, unknown> } },
}));

vi.mock("@/lib/api", () => ({ api: apiMock }));

vi.mock("@/lib/offline", () => ({
  buildAssetUsage: vi.fn(() => new Map()),
  cacheTrackAsset: cacheTrackAssetMock,
  cancelBackgroundTrackDownloads: cancelBackgroundMock,
  deleteCachedTrackAsset: vi.fn(),
  ensureOfflineStorageBudget: vi.fn(),
  getOfflineAssetsNeedingRefresh: vi.fn(async () => new Set(["track-1"])),
  getOfflineItemKey: () => "album:1",
  getOfflineTrackAssetKey: getKeyMock,
  hasCachedTrackAssets: vi.fn(async () => new Set(["track-1"])),
  startBackgroundTrackDownloads: startBackgroundMock,
}));

vi.mock("@/lib/offline-native-downloads", () => ({
  nativeBackgroundDownloadsAvailable: backgroundAvailableMock,
}));

vi.mock("@/lib/offline-scheduler", () => ({
  runBoundedOfflineTasks: async (
    tracks: unknown[],
    task: (track: unknown) => Promise<void>,
  ) => {
    for (const track of tracks) await task(track);
    return { cancelled: false };
  },
  waitForOfflineTransferPermission: vi.fn(),
}));

import { useOfflineManifestSync } from "@/contexts/use-offline-manifest-sync";

describe("useOfflineManifestSync", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    backgroundAvailableMock.mockReturnValue(false);
    cacheTrackAssetMock.mockReset();
    getKeyMock.mockImplementation(() => "track-1");
    snapshotRef.current = {
      items: {
        "album:1": {
          key: "album:1",
          kind: "album",
          entityId: "1",
          title: "Album",
          state: "ready",
          trackCount: 1,
          readyTrackCount: 1,
          contentVersion: "old-version",
          updatedAt: "2026-01-01T00:00:00Z",
          totalBytes: 100,
          readyAssetKeys: ["track-1"],
          tracks: [],
        },
      },
    };
    commitSnapshotMock.mockImplementation((next) => {
      snapshotRef.current = {
        ...snapshotRef.current,
        ...next,
        items: { ...snapshotRef.current.items, ...next.items },
      };
    });
    apiMock.mockResolvedValue({
      kind: "album",
      id: 1,
      title: "Album",
      content_version: "new-version",
      updated_at: "2026-09-29T00:00:00Z",
      track_count: 1,
      total_bytes: 128,
      tracks: [
        {
          entity_uid: "track-1",
          title: "Track",
          artist: "Artist",
          stream_url: "/stream/track-1",
          download_url: "/download/track-1",
          byte_length: 128,
        },
      ],
    });
  });

  it("refreshes a cached stale asset before advancing the manifest version", async () => {
    const { result } = renderHook(() =>
      useOfflineManifestSync({
        supported: true,
        profileKey: "profile",
        snapshotRef: snapshotRef as never,
        transferAbortRef: { current: null },
        commitSnapshot: commitSnapshotMock,
      }),
    );

    await act(async () => {
      await result.current("album", 1, "/manifest");
    });

    expect(cacheTrackAssetMock).toHaveBeenCalledOnce();
    expect(snapshotRef.current.items["album:1"]).toMatchObject({
      state: "ready",
      contentVersion: "new-version",
      updatedAt: "2026-09-29T00:00:00Z",
    });
  });

  it("starts the background downloads of the pending tracks before transferring each one", async () => {
    const calls: string[] = [];
    startBackgroundMock.mockImplementationOnce(async () => {
      calls.push("start");
      return [{ assetKey: "track-1", key: "key-1" }];
    });
    cacheTrackAssetMock.mockImplementationOnce(async () => {
      calls.push("cache");
    });
    const { result } = renderHook(() =>
      useOfflineManifestSync({
        supported: true,
        profileKey: "profile",
        snapshotRef: snapshotRef as never,
        transferAbortRef: { current: null },
        commitSnapshot: commitSnapshotMock,
      }),
    );

    await act(async () => {
      await result.current("album", 1, "/manifest");
    });

    expect(calls).toEqual(["start", "cache"]);
    expect(startBackgroundMock).toHaveBeenCalledWith(
      "profile",
      [expect.objectContaining({ entity_uid: "track-1" })],
      expect.any(AbortSignal),
    );
    expect(cancelBackgroundMock).toHaveBeenCalledOnce();
  });

  it("cancels the background downloads it started when the sync is aborted", async () => {
    startBackgroundMock.mockResolvedValueOnce([
      { assetKey: "track-1", key: "key-1" },
    ]);
    const transferAbortRef: { current: AbortController | null } = {
      current: null,
    };
    cacheTrackAssetMock.mockImplementationOnce(async () => {
      transferAbortRef.current?.abort();
    });
    const { result } = renderHook(() =>
      useOfflineManifestSync({
        supported: true,
        profileKey: "profile",
        snapshotRef: snapshotRef as never,
        transferAbortRef,
        commitSnapshot: commitSnapshotMock,
      }),
    );

    await act(async () => {
      await result.current("album", 1, "/manifest");
    });

    expect(cancelBackgroundMock).toHaveBeenCalledWith(["key-1"]);
  });

  it("cancels unclaimed background downloads at the end but keeps detached ones", async () => {
    backgroundAvailableMock.mockReturnValue(true);
    const manifest = await apiMock();
    apiMock.mockResolvedValue({
      ...manifest,
      tracks: [
        { ...manifest.tracks[0], entity_uid: "track-1" },
        { ...manifest.tracks[0], entity_uid: "track-2" },
      ],
    });
    getKeyMock.mockImplementation(
      (track) => (track as { entity_uid: string }).entity_uid,
    );
    startBackgroundMock.mockResolvedValueOnce([
      { assetKey: "track-1", key: "key-1" },
      { assetKey: "track-2", key: "key-2" },
    ]);
    cacheTrackAssetMock.mockImplementation(async (_profile, track) => {
      if (track.entity_uid === "track-1") {
        throw Object.assign(new Error("offline"), { code: "detached" });
      }
      throw new Error("budget");
    });
    const { result } = renderHook(() =>
      useOfflineManifestSync({
        supported: true,
        profileKey: "profile",
        snapshotRef: snapshotRef as never,
        transferAbortRef: { current: null },
        commitSnapshot: commitSnapshotMock,
      }),
    );

    await act(async () => {
      await result.current("album", 1, "/manifest");
    });

    expect(cancelBackgroundMock).toHaveBeenCalledWith(["key-2"]);
  });

  it("transfers a repeated track once with background downloads", async () => {
    backgroundAvailableMock.mockReturnValue(true);
    const manifest = await apiMock();
    apiMock.mockResolvedValue({
      ...manifest,
      tracks: [manifest.tracks[0], manifest.tracks[0]],
    });
    const { result } = renderHook(() =>
      useOfflineManifestSync({
        supported: true,
        profileKey: "profile",
        snapshotRef: snapshotRef as never,
        transferAbortRef: { current: null },
        commitSnapshot: commitSnapshotMock,
      }),
    );

    await act(async () => {
      await result.current("album", 1, "/manifest");
    });

    expect(cacheTrackAssetMock).toHaveBeenCalledOnce();
    expect(startBackgroundMock.mock.calls[0]![1]).toHaveLength(1);
  });

  it("keeps the old manifest version if refreshing its cached asset fails", async () => {
    cacheTrackAssetMock.mockRejectedValueOnce(new Error("disk full"));
    const { result } = renderHook(() =>
      useOfflineManifestSync({
        supported: true,
        profileKey: "profile",
        snapshotRef: snapshotRef as never,
        transferAbortRef: { current: null },
        commitSnapshot: commitSnapshotMock,
      }),
    );

    await act(async () => {
      await result.current("album", 1, "/manifest");
    });

    expect(cacheTrackAssetMock).toHaveBeenCalledOnce();
    expect(snapshotRef.current.items["album:1"]).toMatchObject({
      state: "error",
      contentVersion: "old-version",
      updatedAt: "2026-01-01T00:00:00Z",
      readyAssetKeys: ["track-1"],
    });
  });

  it("includes cover sidecars when audio was already cached, and persists metadata for later offline reads", async () => {
    const manifest = await apiMock();
    manifest.artwork = { cover_url: "/api/albums/7/cover" };
    manifest.tracks[0].album_id = 7;
    apiMock.mockResolvedValue(manifest);
    const { result } = renderHook(() =>
      useOfflineManifestSync({
        supported: true,
        profileKey: "profile",
        snapshotRef: snapshotRef as never,
        transferAbortRef: { current: null },
        commitSnapshot: commitSnapshotMock,
      }),
    );
    await act(async () => result.current("album", 1, "/manifest"));
    expect(artworkMocks.cache).toHaveBeenCalledWith(
      "profile",
      [{ key: "artwork:album:7", path: "/api/albums/7/cover" }],
      expect.any(AbortSignal),
    );
    expect(snapshotRef.current.items["album:1"]).toMatchObject({
      artworkVersion: 1,
      artwork: { cover_url: "/api/albums/7/cover" },
      state: "ready",
    });
  });
});
