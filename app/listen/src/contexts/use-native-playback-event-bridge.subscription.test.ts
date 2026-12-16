import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { UseNativePlaybackEventBridgeParams } from "@/contexts/use-native-playback-event-bridge";

const subscriptions: Array<{
  handlers: Record<string, (event: unknown) => void>;
  dispose: ReturnType<typeof vi.fn>;
}> = [];

const notifyMock = vi.hoisted(() => ({ error: vi.fn(), info: vi.fn() }));
vi.mock("@crate/ui/lib/notify", () => ({ notify: notifyMock }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("@/contexts/subscribe-native-player-events", () => ({
  subscribeNativePlayerEvents: (
    _engine: unknown,
    handlers: Record<string, (event: unknown) => void>,
  ) => {
    const subscription = { handlers, dispose: vi.fn() };
    subscriptions.push(subscription);
    return { ready: Promise.resolve(), dispose: subscription.dispose };
  },
}));

vi.mock("@/lib/native-playback-engine", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/native-playback-engine")>()),
  isNativePlayerAvailable: () => true,
  nativePlaybackEngine: {
    acknowledgeEvents: vi.fn().mockResolvedValue(undefined),
    drainEvents: vi.fn().mockResolvedValue([]),
    getDurableEvents: vi.fn().mockResolvedValue([]),
    getState: vi.fn().mockResolvedValue(null),
    planAhead: vi.fn(),
    isCurrentQueueRevision: (revision: string) => revision === "queue-a",
  },
}));

function params(
  overrides: Partial<UseNativePlaybackEventBridgeParams> = {},
): UseNativePlaybackEventBridgeParams {
  return {
    applyNativePosition: vi.fn(),
    applyNativeState: vi.fn(),
    applyNativeTrackChange: vi.fn(),
    beginSoftInterruption: vi.fn(),
    bufferingIntentRef: { current: false },
    clearNativeBufferingWatchdog: vi.fn(),
    commitIsBuffering: vi.fn(),
    commitIsPlaying: vi.fn(),
    crossfadeTimerRef: { current: null },
    currentIndexRef: { current: 0 },
    durationRef: { current: 0 },
    flushCurrentPlayEvent: vi.fn(),
    isNativeEventStale: () => false,
    queueRef: { current: [] },
    recoverNativeBuffering: vi.fn().mockResolvedValue(true),
    retryNativePlaybackAfterAuthError: () => false,
    scheduleNativeBufferingWatchdog: vi.fn(),
    setCrossfadeTransition: vi.fn(),
    ...overrides,
  };
}

describe("useNativePlaybackEventBridge subscription", () => {
  afterEach(() => {
    subscriptions.length = 0;
  });

  it("subscribes once and routes events to the latest callbacks", async () => {
    const { useNativePlaybackEventBridge } =
      await import("@/contexts/use-native-playback-event-bridge");
    const first = params();
    const { rerender, unmount } = renderHook(
      (props: UseNativePlaybackEventBridgeParams) =>
        useNativePlaybackEventBridge(props),
      { initialProps: first },
    );
    const latestTrackChange = vi.fn();
    rerender(params({ applyNativeTrackChange: latestTrackChange }));
    rerender(params({ applyNativeTrackChange: latestTrackChange }));

    await vi.waitFor(() => expect(subscriptions).toHaveLength(1));
    subscriptions[0]?.handlers.trackChanged?.({ index: 3 });
    expect(latestTrackChange).toHaveBeenCalledWith({ index: 3 });
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    expect(nativePlaybackEngine.planAhead).toHaveBeenCalledWith(3);
    expect(first.applyNativeTrackChange).not.toHaveBeenCalled();

    unmount();
    expect(subscriptions[0]?.dispose).toHaveBeenCalledTimes(1);
  });

  it("adopts natively appended tracks before reconciling on resume", async () => {
    const { useNativePlaybackEventBridge } =
      await import("@/contexts/use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const order: string[] = [];
    vi.mocked(nativePlaybackEngine.getState).mockImplementation(() => {
      order.push("reconcile");
      return Promise.resolve(null);
    });
    const adoptNativeAppendedTracks = vi.fn(async () => {
      order.push("adopt");
    });
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(params({ adoptNativeAppendedTracks })),
    );
    await vi.waitFor(() => expect(order).toContain("reconcile"));
    order.length = 0;

    window.dispatchEvent(new CustomEvent("crate:app-resumed"));

    await vi.waitFor(() => expect(order).toEqual(["adopt", "reconcile"]));
    unmount();
  });

  it("adopts a queue the car started instead of applying its state", async () => {
    const { useNativePlaybackEventBridge } =
      await import("@/contexts/use-native-playback-event-bridge");
    const adoptNativeAppendedTracks = vi.fn(async () => {});
    const applyNativeState = vi.fn();
    const applyNativeTrackChange = vi.fn();
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(
        params({
          adoptNativeAppendedTracks,
          applyNativeState,
          applyNativeTrackChange,
          queueRef: { current: [{ id: "a", title: "A", artist: "" }] },
        }),
      ),
    );
    await vi.waitFor(() => expect(subscriptions).toHaveLength(1));
    const handlers = subscriptions[0]!.handlers;

    handlers.stateChanged?.({ revision: "native:car", queueSize: 5, index: 0 });
    handlers.trackChanged?.({ revision: "native:car", index: 1 });
    // JS's own queue is applied as before.
    handlers.stateChanged?.({ revision: "queue-a", queueSize: 1, index: 0 });

    await vi.waitFor(() =>
      expect(adoptNativeAppendedTracks).toHaveBeenCalledTimes(2),
    );
    expect(applyNativeTrackChange).not.toHaveBeenCalled();
    expect(applyNativeState).toHaveBeenCalledTimes(1);
    unmount();
  });

  it("knows when a native-owned queue is not what the app shows", async () => {
    const { nativeQueueNeedsAdoption } =
      await import("@/contexts/use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = nativePlaybackEngine as unknown as {
      isCurrentQueueRevision: (revision: string) => boolean;
    };
    const original = engine.isCurrentQueueRevision;
    engine.isCurrentQueueRevision = (revision) => revision === "native:adopted";

    expect(
      nativeQueueNeedsAdoption({ revision: "queue-a", queueSize: 9 }, 1),
    ).toBe(false);
    expect(
      nativeQueueNeedsAdoption({ revision: "native:car", queueSize: 2 }, 2),
    ).toBe(true);
    // Adopted already: only a refill beyond the app's queue needs a sync.
    expect(
      nativeQueueNeedsAdoption({ revision: "native:adopted", queueSize: 2 }, 2),
    ).toBe(false);
    expect(
      nativeQueueNeedsAdoption({ revision: "native:adopted", queueSize: 5 }, 2),
    ).toBe(true);
    expect(nativeQueueNeedsAdoption({ revision: "native:adopted" }, 2)).toBe(
      false,
    );
    engine.isCurrentQueueRevision = original;
  });

  it("applies events buffered by native before the first reconcile learns the queue revision", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = nativePlaybackEngine as unknown as {
      isCurrentQueueRevision: (revision: string) => boolean;
    };
    const original = engine.isCurrentQueueRevision;
    let known = "";
    engine.isCurrentQueueRevision = (revision) => !known || revision === known;
    vi.mocked(nativePlaybackEngine.drainEvents).mockResolvedValueOnce([
      {
        event: "playEventCheckpoint",
        payload: { revision: "queue-a", nativeSequence: 1, positionMs: 30000 },
      },
      {
        event: "trackChanged",
        payload: { revision: "queue-a", nativeSequence: 2, index: 1 },
      },
    ] as never);
    vi.mocked(nativePlaybackEngine.getState).mockImplementationOnce(
      async () => {
        known = "queue-a";
        return null;
      },
    );
    const applyNativePosition = vi.fn();
    const applyNativeTrackChange = vi.fn();
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(
        params({
          applyNativePosition,
          applyNativeTrackChange,
          setMixState: vi.fn(),
        }),
      ),
    );

    await vi.waitFor(() => expect(known).toBe("queue-a"));
    expect(applyNativePosition).toHaveBeenCalledWith(
      expect.objectContaining({ positionMs: 30000 }),
    );
    expect(applyNativeTrackChange).toHaveBeenCalledWith(
      expect.objectContaining({ index: 1 }),
    );
    engine.isCurrentQueueRevision = original;
    unmount();
  });

  it("rejects old-queue side effects before they consume freshness or clear current telemetry", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    const setMixState = vi.fn();
    const isNativeEventStale = vi.fn(() => false);
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(params({ setMixState, isNativeEventStale })),
    );
    await vi.waitFor(() => expect(setMixState).toHaveBeenCalledWith(null));
    setMixState.mockClear();
    act(() =>
      subscriptions[0]?.handlers.queueEnded?.({
        revision: "old-queue",
        nativeSequence: 99,
      }),
    );
    expect(setMixState).not.toHaveBeenCalled();
    expect(isNativeEventStale).not.toHaveBeenCalled();
    unmount();
  });
  it.each(["transitionEnded", "transitionCancelled", "transitionStarted"])(
    "keeps newer Gapless telemetry when a legacy %s arrives afterwards",
    async (eventName) => {
      const { useNativePlaybackEventBridge } =
        await import("./use-native-playback-event-bridge");
      const applyNativeMixState = vi.fn();
      const setMixState = vi.fn();
      const { unmount } = renderHook(() =>
        useNativePlaybackEventBridge(
          params({ applyNativeMixState, setMixState }),
        ),
      );
      await vi.waitFor(() => expect(setMixState).toHaveBeenCalledWith(null));
      setMixState.mockClear();
      const gapless = {
        revision: "queue-a",
        nativeSequence: 20,
        mixState: {
          revision: "queue-a",
          executionId: 4,
          mode: "gapless",
          phase: "idle",
          bassHandoff: false,
        },
      };
      act(() => {
        subscriptions[0]?.handlers.mixStateChanged?.(gapless);
        subscriptions[0]?.handlers[eventName]?.({
          revision: "queue-a",
          nativeSequence: 21,
          type: "manual",
        });
      });
      expect(applyNativeMixState).toHaveBeenCalledWith(gapless);
      expect(setMixState).not.toHaveBeenCalled();
      unmount();
    },
  );

  it("clears uncertain execution immediately on resume before applying the native snapshot", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const setMixState = vi.fn();
    const applyNativeState = vi.fn();
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(params({ setMixState, applyNativeState })),
    );
    await vi.waitFor(() => expect(setMixState).toHaveBeenCalledWith(null));
    setMixState.mockClear();
    let resolve!: (state: never) => void;
    vi.mocked(nativePlaybackEngine.getState).mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    act(() => window.dispatchEvent(new Event("crate:app-resumed")));
    await vi.waitFor(() => expect(setMixState).toHaveBeenCalledWith(null));
    expect(applyNativeState).not.toHaveBeenCalled();
    const state = { revision: "queue-a", mixState: null };
    await act(async () => resolve(state as never));
    expect(applyNativeState).toHaveBeenCalledWith(state, expect.any(Object));
    unmount();
  });

  it("forwards live and drained actual mix envelopes without recreating listeners", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const event = {
      revision: "queue-a",
      nativeSequence: 7,
      mixState: {
        revision: "queue-a",
        executionId: 4,
        mode: "crossfade" as const,
        phase: "mixing" as const,
        bassHandoff: false,
      },
    };
    vi.mocked(nativePlaybackEngine.drainEvents).mockResolvedValueOnce([
      { event: "mixStateChanged", payload: event },
    ]);
    const applyNativeMixState = vi.fn();
    const { rerender, unmount } = renderHook(
      (props) => useNativePlaybackEventBridge(props),
      {
        initialProps: params({
          applyNativeMixState,
        } as Partial<UseNativePlaybackEventBridgeParams>),
      },
    );
    await vi.waitFor(() =>
      expect(applyNativeMixState).toHaveBeenCalledWith(event),
    );
    const latest = vi.fn();
    rerender(
      params({
        applyNativeMixState: latest,
      } as Partial<UseNativePlaybackEventBridgeParams>),
    );
    subscriptions[0]?.handlers.mixStateChanged?.({
      ...event,
      nativeSequence: 8,
      mixState: null,
    });
    expect(latest).toHaveBeenCalledWith({
      ...event,
      nativeSequence: 8,
      mixState: null,
    });
    expect(subscriptions).toHaveLength(1);
    unmount();
  });

  it("replays durable events from a previous process before any live listener attaches", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const checkpoint = {
      revision: "queue-a",
      nativeSequence: 40,
      index: 0,
      positionMs: 65000,
      isPlaying: true,
    };
    const trackChanged = {
      revision: "queue-a",
      nativeSequence: 41,
      index: 1,
      positionMs: 0,
      isPlaying: true,
    };
    vi.mocked(nativePlaybackEngine.getDurableEvents).mockResolvedValueOnce([
      { event: "playEventCheckpoint", payload: checkpoint },
      { event: "trackChanged", payload: trackChanged },
    ] as never);
    const order: string[] = [];
    const applyReplayedNativeEvent = vi.fn((eventName: string) => {
      order.push(`replay:${eventName}:${subscriptions.length}`);
    });

    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(params({ applyReplayedNativeEvent })),
    );

    await vi.waitFor(() => expect(subscriptions).toHaveLength(1));
    expect(order).toEqual([
      "replay:playEventCheckpoint:0",
      "replay:trackChanged:0",
    ]);
    expect(applyReplayedNativeEvent).toHaveBeenCalledWith(
      "trackChanged",
      trackChanged,
    );
    expect(nativePlaybackEngine.acknowledgeEvents).toHaveBeenCalledWith(41);
    unmount();
  });

  it("still attaches live listeners when the durable log cannot be read", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    vi.mocked(nativePlaybackEngine.getDurableEvents).mockRejectedValueOnce(
      new Error("bridge down"),
    );
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});

    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(params()),
    );

    await vi.waitFor(() => expect(subscriptions).toHaveLength(1));
    warn.mockRestore();
    unmount();
  });

  it("acknowledges handled live play events before the WebView is hidden", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    const { nativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    vi.mocked(nativePlaybackEngine.acknowledgeEvents).mockClear();
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(params()),
    );
    await vi.waitFor(() => expect(subscriptions).toHaveLength(1));

    act(() => {
      subscriptions[0]?.handlers.playEventCheckpoint?.({
        revision: "queue-a",
        nativeSequence: 52,
        index: 0,
        positionMs: 5000,
        isPlaying: true,
      });
      subscriptions[0]?.handlers.positionChanged?.({
        revision: "queue-a",
        nativeSequence: 53,
        index: 0,
        positionMs: 5100,
        isPlaying: true,
      });
    });
    const visibility = vi
      .spyOn(document, "visibilityState", "get")
      .mockReturnValue("hidden");
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    visibility.mockRestore();

    expect(
      nativePlaybackEngine.acknowledgeEvents,
    ).toHaveBeenCalledExactlyOnceWith(52);
    unmount();
  });

  it("tells the listener native resumes after a lost network instead of failing", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    notifyMock.error.mockClear();
    notifyMock.info.mockClear();
    const beginSoftInterruption = vi.fn();
    const commitIsPlaying = vi.fn();
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(
        params({ beginSoftInterruption, commitIsPlaying }),
      ),
    );
    await vi.waitFor(() => expect(subscriptions).toHaveLength(1));

    act(() => {
      subscriptions[0]?.handlers.error?.({
        revision: "queue-a",
        nativeSequence: 70,
        code: 2001,
        message: "Source error",
        cause: "java.net.UnknownHostException",
        causeMessage:
          "Unable to resolve host: android_getaddrinfo failed: EAI_NODATA",
        networkRecoverable: true,
      });
    });

    expect(notifyMock.error).not.toHaveBeenCalled();
    expect(notifyMock.info).toHaveBeenCalledWith(
      "player.native.networkLostTitle",
      expect.objectContaining({
        id: "native-network-lost",
        description: "player.native.networkLostDescription",
      }),
    );
    expect(beginSoftInterruption).not.toHaveBeenCalled();
    expect(commitIsPlaying).toHaveBeenCalledWith(false);
    unmount();
  });

  it("still reports other native failures and recovers them from JS", async () => {
    const { useNativePlaybackEventBridge } =
      await import("./use-native-playback-event-bridge");
    notifyMock.error.mockClear();
    notifyMock.info.mockClear();
    const beginSoftInterruption = vi.fn();
    const { unmount } = renderHook(() =>
      useNativePlaybackEventBridge(params({ beginSoftInterruption })),
    );
    await vi.waitFor(() => expect(subscriptions).toHaveLength(1));

    act(() => {
      subscriptions[0]?.handlers.error?.({
        revision: "queue-a",
        nativeSequence: 71,
        code: 4001,
        message: "Decoder failed",
      });
    });

    expect(notifyMock.info).not.toHaveBeenCalled();
    expect(notifyMock.error).toHaveBeenCalledWith(
      "player.native.playbackFailed",
      expect.objectContaining({ description: "Decoder failed" }),
    );
    expect(beginSoftInterruption).toHaveBeenCalledWith("stream");
    unmount();
  });
});
