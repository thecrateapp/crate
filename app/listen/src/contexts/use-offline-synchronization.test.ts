import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/capacitor", () => ({
  onAppResume: vi.fn(() => () => {}),
}));

const isOfflineBusyMock = vi.hoisted(() => vi.fn(() => false));
const backgroundDownloadsMock = vi.hoisted(() => vi.fn(() => false));

vi.mock("@/lib/offline-native-downloads", () => ({
  nativeBackgroundDownloadsAvailable: backgroundDownloadsMock,
}));

vi.mock("@/lib/offline", () => ({
  getOfflineTrackAssetKey: vi.fn(),
  getOfflineTrackManifestPaths: vi.fn(() => []),
  isOfflineBusy: isOfflineBusyMock,
}));

import { EMPTY_OFFLINE_SNAPSHOT } from "@/lib/offline-model";
import { useOfflineSynchronization } from "@/contexts/use-offline-synchronization";

function setVisibility(state: "hidden" | "visible"): void {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

function renderSynchronization(abort: () => void) {
  const transferAbortRef = { current: { abort } as unknown as AbortController };
  renderHook(() =>
    useOfflineSynchronization({
      enabled: true,
      enqueue: (fn) => fn(),
      profileKey: "user-1",
      snapshot: EMPTY_OFFLINE_SNAPSHOT,
      snapshotRef: { current: EMPTY_OFFLINE_SNAPSHOT },
      supported: true,
      syncManifestIntoItem: vi.fn(),
      transferAbortRef,
    }),
  );
}

describe("useOfflineSynchronization background abort", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    isOfflineBusyMock.mockReturnValue(false);
    backgroundDownloadsMock.mockReturnValue(false);
  });

  afterEach(() => {
    vi.useRealTimers();
    setVisibility("visible");
  });

  it("does not abort an in-flight transfer for a quick glance at another app", () => {
    const abort = vi.fn();
    renderSynchronization(abort);

    setVisibility("hidden");
    vi.advanceTimersByTime(5_000);
    setVisibility("visible");
    vi.advanceTimersByTime(20_000);

    expect(abort).not.toHaveBeenCalled();
  });

  it("aborts an in-flight transfer once the app stays backgrounded", () => {
    const abort = vi.fn();
    renderSynchronization(abort);

    setVisibility("hidden");
    vi.advanceTimersByTime(10_000);

    expect(abort).toHaveBeenCalledTimes(1);
  });

  it("keeps iOS background downloads going while the app stays backgrounded", () => {
    backgroundDownloadsMock.mockReturnValue(true);
    const abort = vi.fn();
    renderSynchronization(abort);

    setVisibility("hidden");
    vi.advanceTimersByTime(60_000);

    expect(abort).not.toHaveBeenCalled();
  });

  it("serializes an explicit sync through the shared operation queue", async () => {
    let enqueueCalls = 0;
    const enqueue = <T>(fn: () => Promise<T>): Promise<T> => {
      enqueueCalls += 1;
      return fn();
    };
    const { result } = renderHook(() =>
      useOfflineSynchronization({
        enabled: true,
        enqueue,
        profileKey: "user-1",
        snapshot: EMPTY_OFFLINE_SNAPSHOT,
        snapshotRef: { current: EMPTY_OFFLINE_SNAPSHOT },
        supported: true,
        syncManifestIntoItem: vi.fn(),
        transferAbortRef: { current: null },
      }),
    );

    await act(async () => result.current.syncAll());

    expect(enqueueCalls).toBe(1);
  });

  it("resumes pending work again after logout and login to the same profile", async () => {
    isOfflineBusyMock.mockReturnValue(true);
    const snapshot = {
      items: {
        "album:1": {
          key: "album:1",
          kind: "album" as const,
          entityId: "1",
          title: "Album",
          state: "downloading" as const,
          trackCount: 1,
          readyTrackCount: 0,
          tracks: [],
        },
      },
    };
    const syncManifestIntoItem = vi.fn(async () => {});
    let enqueueCalls = 0;
    const enqueue = <T>(fn: () => Promise<T>): Promise<T> => {
      enqueueCalls += 1;
      return fn();
    };
    const { rerender } = renderHook(
      ({ profileKey }: { profileKey: string | null }) =>
        useOfflineSynchronization({
          enabled: true,
          enqueue,
          profileKey,
          snapshot,
          snapshotRef: { current: snapshot },
          supported: true,
          syncManifestIntoItem,
          transferAbortRef: { current: null },
        }),
      { initialProps: { profileKey: "user-1" as string | null } },
    );
    await act(async () => {});
    expect(enqueueCalls).toBe(1);

    await act(async () => {
      rerender({ profileKey: null });
    });
    await act(async () => {
      rerender({ profileKey: "user-1" });
    });

    expect(enqueueCalls).toBe(2);
  });

  it("does not resume or enqueue synchronization in read-only offline mode", async () => {
    isOfflineBusyMock.mockReturnValue(true);
    let enqueueCalls = 0;
    const enqueue = <T>(fn: () => Promise<T>): Promise<T> => {
      enqueueCalls += 1;
      return fn();
    };
    const syncManifestIntoItem = vi.fn(async () => {});
    const snapshot = {
      items: {
        "album:1": {
          key: "album:1",
          kind: "album" as const,
          entityId: "1",
          title: "Album",
          state: "downloading" as const,
          trackCount: 1,
          readyTrackCount: 0,
          tracks: [],
        },
      },
    };
    const { result } = renderHook(() =>
      useOfflineSynchronization({
        enabled: false,
        enqueue,
        profileKey: "user-1",
        snapshot,
        snapshotRef: { current: snapshot },
        supported: true,
        syncManifestIntoItem,
        transferAbortRef: { current: null },
      }),
    );

    await act(async () => result.current.syncAll());

    expect(enqueueCalls).toBe(0);
    expect(syncManifestIntoItem).not.toHaveBeenCalled();
  });
});

it("backfills legacy ready downloads once when online without scheduling work in read-only mode", async () => {
  isOfflineBusyMock.mockReturnValue(false);
  const snapshot = {
    items: {
      "album:1": {
        key: "album:1",
        kind: "album" as const,
        entityId: "1",
        title: "Saved",
        state: "ready" as const,
        trackCount: 1,
        readyTrackCount: 1,
        tracks: [],
      },
    },
  };
  const sync = vi.fn(async () => {});
  const options = {
    enqueue: <T>(fn: () => Promise<T>) => fn(),
    profileKey: "legacy",
    snapshot,
    snapshotRef: { current: snapshot },
    supported: true,
    syncManifestIntoItem: sync,
    transferAbortRef: { current: null },
  };
  const { rerender } = renderHook(
    ({ enabled }) => useOfflineSynchronization({ ...options, enabled }),
    { initialProps: { enabled: false } },
  );
  expect(sync).not.toHaveBeenCalled();
  await act(async () => rerender({ enabled: true }));
  expect(sync).toHaveBeenCalledTimes(1);
  await act(async () => rerender({ enabled: true }));
  expect(sync).toHaveBeenCalledTimes(1);
});
