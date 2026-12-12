import { afterEach, describe, expect, it, vi } from "vitest";
import type { EngineTransitionPlan } from "@/lib/playback-engine";

const nativePlaybackMock = vi.hoisted(() => ({
  getState: vi.fn(),
  drainEvents: vi.fn(),
  setQueue: vi.fn(),
  setTransitionPlans: vi.fn(),
  setContinuation: vi.fn(),
  getAppendedTracks: vi.fn(),
  appendTracks: vi.fn(),
  insertTrack: vi.fn(),
  removeTrack: vi.fn(),
  reorderTrack: vi.fn(),
  play: vi.fn(),
  pause: vi.fn(),
  stop: vi.fn(),
  seekTo: vi.fn(),
  jumpTo: vi.fn(),
  next: vi.fn(),
  previous: vi.fn(),
  setRepeat: vi.fn(),
  setCrossfadeMs: vi.fn(),
  setVolume: vi.fn(),
  setPlaybackRate: vi.fn(),
  setEq: vi.fn(),
  addListener: vi.fn().mockResolvedValue({ remove: vi.fn() }),
}));

vi.mock("@capacitor/core", () => ({
  registerPlugin: () => nativePlaybackMock,
  Capacitor: { isPluginAvailable: () => true },
}));

const continuationTokenMock = vi.hoisted(() => vi.fn());
const invalidateContinuationTokenMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/playback-continuation", () => ({
  getPlaybackContinuationToken: continuationTokenMock,
  invalidatePlaybackContinuationToken: invalidateContinuationTokenMock,
}));

describe("android native engine flags", () => {
  afterEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    vi.resetModules();
    vi.unstubAllEnvs();
    vi.doUnmock("@/lib/capacitor-runtime");
  });

  it("uses the native player by default on Android native runtime", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const { isNativePlayerAvailable } =
      await import("@/lib/native-playback-engine");

    expect(isNativePlayerAvailable()).toBe(true);
  });

  it("plays natively on Android even with the retired disabled preference", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    localStorage.setItem("crate-native-player-disabled", "true");
    const { isNativePlayerAvailable } =
      await import("@/lib/native-playback-engine");

    expect(isNativePlayerAvailable()).toBe(true);
    expect(localStorage.getItem("crate-native-player-disabled")).toBeNull();
  });

  it("says native reports plays only while it holds a queue it owns", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const { nativePlaybackEngine, isPlayReportedNatively } =
      await import("@/lib/native-playback-engine");

    expect(isPlayReportedNatively()).toBe(false);
    nativePlaybackEngine.adoptPersistedQueueRevision("js-rev");
    expect(isPlayReportedNatively()).toBe(false);
    nativePlaybackEngine.adoptNativeOwnedQueue("native:car");
    expect(isPlayReportedNatively()).toBe(true);
  });

  it("leaves JS queues to the JS tracker on the iOS native engine", async () => {
    vi.stubEnv("VITE_IOS_NATIVE_PLAYER", "true");
    vi.doMock("@/lib/capacitor-runtime", () => ({
      isAndroidNative: false,
      isIosNative: true,
    }));
    const {
      nativePlaybackEngine,
      isNativePlayerAvailable,
      isPlayReportedNatively,
    } = await import("@/lib/native-playback-engine");

    expect(isNativePlayerAvailable()).toBe(true);
    nativePlaybackEngine.adoptPersistedQueueRevision("js-rev");
    expect(isPlayReportedNatively()).toBe(false);
    nativePlaybackEngine.adoptNativeOwnedQueue("native:carplay");
    expect(isPlayReportedNatively()).toBe(true);
  });

  it("never defers plays to native outside the Android native player", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({
      isAndroidNative: false,
      isIosNative: false,
    }));
    const { nativePlaybackEngine, isPlayReportedNatively } =
      await import("@/lib/native-playback-engine");

    nativePlaybackEngine.adoptNativeOwnedQueue("native:car");

    expect(isPlayReportedNatively()).toBe(false);
  });

  it("ignores the flag outside Android native runtime", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({
      isAndroidNative: false,
      isIosNative: false,
    }));
    const { isNativePlayerAvailable } =
      await import("@/lib/native-playback-engine");

    expect(isNativePlayerAvailable()).toBe(false);
  });

  it("keeps the native player enabled with a legacy crossfade preference", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    localStorage.setItem("listen-player-crossfade-seconds", "4");
    localStorage.setItem("crate-native-player-crossfade-enabled", "true");
    const { isNativePlayerAvailable } =
      await import("@/lib/native-playback-engine");

    expect(isNativePlayerAvailable()).toBe(true);
    expect(
      localStorage.getItem("crate-native-player-crossfade-enabled"),
    ).toBeNull();
  });

  it("sends the active queue revision with native queue mutations", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 1,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.appendTracks.mockResolvedValue(state);
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();
    const track = {
      id: "track-1",
      url: "https://listen.example/api/tracks/1/stream",
      title: "Track One",
      artist: "Artist",
      authorization: "Bearer secret-token",
    };

    await engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [track],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off",
      crossfadeMs: 4000,
      volume: 1,
    });
    await engine.appendTracks([track]);

    expect(nativePlaybackMock.appendTracks).toHaveBeenCalledWith({
      revision: "queue-rev-1",
      tracks: [track],
    });
    expect(
      nativePlaybackMock.setQueue.mock.calls[0]?.[0].tracks[0],
    ).toMatchObject({
      url: "https://listen.example/api/tracks/1/stream",
      authorization: "Bearer secret-token",
    });
    expect(nativePlaybackMock.setQueue).toHaveBeenCalledWith(
      expect.objectContaining({ crossfadeMs: 0 }),
    );

    await engine.setCrossfadeMs(5000);
    expect(nativePlaybackMock.setCrossfadeMs).toHaveBeenCalledWith({
      crossfadeMs: 0,
    });
  });

  it("loads the queue before plans arrive and installs them for the current revision", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 2,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.setTransitionPlans.mockResolvedValue({ accepted: true });
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();
    const plan = {
      plannerVersion: 2,
      outgoingTrackId: "track-1",
      incomingTrackId: "track-2",
    } as unknown as EngineTransitionPlan;
    let resolveCurrent: (plans: EngineTransitionPlan[]) => void = () => {};
    let resolveStale: (plans: EngineTransitionPlan[]) => void = () => {};
    const queue = {
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off" as const,
      crossfadeMs: 0,
      volume: 1,
    };

    await engine.loadQueue({
      ...queue,
      revision: "queue-rev-0",
      pendingTransitionPlans: new Promise((resolve) => {
        resolveStale = resolve;
      }),
    });
    await engine.loadQueue({
      ...queue,
      revision: "queue-rev-1",
      pendingTransitionPlans: new Promise((resolve) => {
        resolveCurrent = resolve;
      }),
    });

    expect(nativePlaybackMock.setQueue).toHaveBeenCalledTimes(2);
    expect(nativePlaybackMock.setQueue.mock.calls[1]?.[0]).not.toHaveProperty(
      "pendingTransitionPlans",
    );
    expect(nativePlaybackMock.setTransitionPlans).not.toHaveBeenCalled();

    resolveStale([plan]);
    resolveCurrent([plan]);
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(1),
    );
    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledWith({
      revision: "queue-rev-1",
      transitionPlans: [plan],
    });
  });

  it("re-plans the loaded queue when capabilities arrive after it", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 2,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.setTransitionPlans.mockResolvedValue({ accepted: true });
    const nativeEngineModule = await import("@/lib/native-playback-engine");
    const engine = new nativeEngineModule.NativePlaybackEngine();
    const gapless = { mode: "gapless" } as unknown as EngineTransitionPlan;
    const adaptive = { mode: "adaptive" } as unknown as EngineTransitionPlan;
    const replanTransitionPlans = vi
      .fn()
      .mockResolvedValueOnce(undefined)
      .mockResolvedValue([adaptive]);

    await engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off",
      crossfadeMs: 12000,
      volume: 1,
      pendingTransitionPlans: Promise.resolve([gapless]),
      replanTransitionPlans,
    });
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(1),
    );

    nativeEngineModule.setNativeSmartMixCapabilities({
      available: true,
      nativeCrossfade: true,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: false,
    });

    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(2),
    );
    expect(replanTransitionPlans).toHaveBeenCalledTimes(2);
    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenNthCalledWith(1, {
      revision: "queue-rev-1",
      transitionPlans: [gapless],
    });
    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenLastCalledWith({
      revision: "queue-rev-1",
      transitionPlans: [adaptive],
    });
  });

  it("keeps installed server plans when a plan-ahead request times out", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "playing",
      isPlaying: true,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 3,
      crossfadeMs: 12000,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.setTransitionPlans.mockResolvedValue({ accepted: true });
    const nativeEngineModule = await import("@/lib/native-playback-engine");
    const engine = new nativeEngineModule.NativePlaybackEngine();
    const serverPlan = {
      outgoingTrackId: "runtime-2",
      incomingTrackId: "runtime-3",
      mode: "adaptive",
      outgoingCueMs: 176000,
      fallbackReason: "low_confidence",
    } as unknown as EngineTransitionPlan;
    const timedOutSameEdge = {
      outgoingTrackId: "runtime-2",
      incomingTrackId: "runtime-3",
      mode: "adaptive",
      outgoingCueMs: 0,
      fallbackReason: "planner_timeout",
    } as unknown as EngineTransitionPlan;
    const timedOutNewEdge = {
      outgoingTrackId: "runtime-3",
      incomingTrackId: "runtime-4",
      mode: "adaptive",
      outgoingCueMs: 0,
      fallbackReason: "planner_timeout",
    } as unknown as EngineTransitionPlan;
    const replanTransitionPlans = vi
      .fn()
      .mockResolvedValueOnce(undefined)
      .mockResolvedValue([timedOutSameEdge, timedOutNewEdge]);

    await engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off",
      crossfadeMs: 12000,
      volume: 1,
      pendingTransitionPlans: Promise.resolve([serverPlan]),
      replanTransitionPlans,
    });
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(1),
    );

    engine.planAhead(1);

    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(2),
    );
    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenLastCalledWith({
      revision: "queue-rev-1",
      transitionPlans: [serverPlan, timedOutNewEdge],
    });
  });

  it("keeps re-planned plans when stale cold-start plans resolve later", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 2,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.setTransitionPlans.mockResolvedValue({ accepted: true });
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();
    const gapless = { mode: "gapless" } as unknown as EngineTransitionPlan;
    const adaptive = { mode: "adaptive" } as unknown as EngineTransitionPlan;
    let resolveStale: (plans: EngineTransitionPlan[]) => void = () => {};

    await engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off",
      crossfadeMs: 12000,
      volume: 1,
      pendingTransitionPlans: new Promise((resolve) => {
        resolveStale = resolve;
      }),
      replanTransitionPlans: () => Promise.resolve([adaptive]),
    });
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(1),
    );
    resolveStale([gapless]);
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(1);
    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledWith({
      revision: "queue-rev-1",
      transitionPlans: [adaptive],
    });
  });

  it("keeps plans re-planned while the queue load is still in flight", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 2,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    let finishSetQueue: (value: typeof state) => void = () => {};
    nativePlaybackMock.setQueue.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishSetQueue = resolve;
        }),
    );
    nativePlaybackMock.setTransitionPlans.mockResolvedValue({ accepted: true });
    const nativeEngineModule = await import("@/lib/native-playback-engine");
    const engine = new nativeEngineModule.NativePlaybackEngine();
    const gapless = { mode: "gapless" } as unknown as EngineTransitionPlan;
    const adaptive = { mode: "adaptive" } as unknown as EngineTransitionPlan;

    const loading = engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off",
      crossfadeMs: 12000,
      volume: 1,
      pendingTransitionPlans: Promise.resolve([gapless]),
      replanTransitionPlans: vi
        .fn()
        .mockResolvedValueOnce([adaptive])
        .mockResolvedValue(undefined),
    });
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setQueue).toHaveBeenCalled(),
    );
    nativeEngineModule.setNativeSmartMixCapabilities({
      available: true,
      nativeCrossfade: true,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: false,
    });
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(1),
    );
    finishSetQueue(state);
    await loading;
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledTimes(1);
    expect(nativePlaybackMock.setTransitionPlans).toHaveBeenLastCalledWith({
      revision: "queue-rev-1",
      transitionPlans: [adaptive],
    });
  });

  it("installs plans for the next edges when playback advances", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "playing",
      isPlaying: true,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 6,
      crossfadeMs: 12000,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.setTransitionPlans.mockResolvedValue({ accepted: true });
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();
    const ahead = { mode: "adaptive" } as unknown as EngineTransitionPlan;
    const replanTransitionPlans = vi.fn(async (index?: number) =>
      index === 3 ? [ahead] : undefined,
    );

    await engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: true,
      repeat: "off",
      crossfadeMs: 12000,
      volume: 1,
      replanTransitionPlans,
    });
    engine.planAhead(3);

    await vi.waitFor(() =>
      expect(nativePlaybackMock.setTransitionPlans).toHaveBeenCalledWith({
        revision: "queue-rev-1",
        transitionPlans: [ahead],
      }),
    );
    expect(replanTransitionPlans).toHaveBeenLastCalledWith(3);
  });

  it("forwards the requested crossfade once the server enables native mixing", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 2,
      crossfadeMs: 4000,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    const nativeEngineModule = await import("@/lib/native-playback-engine");
    const queue = {
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off" as const,
      crossfadeMs: 4000,
      volume: 1,
    };

    expect("setAndroidNativeSmartMixRolloutEnabled" in nativeEngineModule).toBe(
      false,
    );
    const engine = new nativeEngineModule.NativePlaybackEngine();
    await engine.loadQueue(queue);
    expect(nativePlaybackMock.setQueue).toHaveBeenLastCalledWith(
      expect.objectContaining({ crossfadeMs: 0 }),
    );

    nativeEngineModule.setNativeSmartMixCapabilities({
      available: true,
      nativeCrossfade: true,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: false,
    });
    await engine.loadQueue(queue);
    expect(nativePlaybackMock.setQueue).toHaveBeenLastCalledWith(
      expect.objectContaining({ crossfadeMs: 4000 }),
    );

    nativeEngineModule.setNativeSmartMixKillSwitch(true);
    await engine.loadQueue(queue);
    expect(nativePlaybackMock.setQueue).toHaveBeenLastCalledWith(
      expect.objectContaining({ crossfadeMs: 0 }),
    );
  });

  it("applies a Smart Mix opt-out to the loaded native queue", async () => {
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "playing",
      isPlaying: true,
      index: 0,
      positionMs: 0,
      durationMs: 180_000,
      queueSize: 2,
      crossfadeMs: 6000,
      eqEnabled: false,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.setCrossfadeMs.mockResolvedValue(state);
    const nativeEngineModule = await import("@/lib/native-playback-engine");
    const prefs = await import("@/lib/player-playback-prefs");
    nativeEngineModule.setNativeSmartMixCapabilities({
      available: true,
      nativeCrossfade: true,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: false,
    });
    const engine = new nativeEngineModule.NativePlaybackEngine();
    await engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: true,
      repeat: "off",
      crossfadeMs: 6000,
      volume: 1,
    });

    prefs.setNativeSmartMixEnabledPreference(false);
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setCrossfadeMs).toHaveBeenLastCalledWith({
        crossfadeMs: 0,
      }),
    );

    prefs.setNativeSmartMixEnabledPreference(true);
    prefs.setNativeSmartMixSecondsPreference(9);
    await vi.waitFor(() =>
      expect(nativePlaybackMock.setCrossfadeMs).toHaveBeenLastCalledWith({
        crossfadeMs: 9000,
      }),
    );
  });

  it("allows an explicit local APK build to exercise native crossfade", async () => {
    vi.stubEnv("VITE_CRATE_SMART_MIX_LOCAL_TEST", "true");
    vi.stubEnv("VITE_CRATE_SMART_MIX_LOCAL_CROSSFADE_MS", "3000");
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "local-smart-mix",
      playbackState: "playing",
      isPlaying: true,
      index: 0,
      positionMs: 0,
      durationMs: 180_000,
      queueSize: 2,
      crossfadeMs: 3000,
      eqEnabled: true,
    };
    nativePlaybackMock.getState.mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();

    const queue = {
      revision: "local-smart-mix",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: true,
      repeat: "off" as const,
      volume: 1,
    };

    await engine.loadQueue({ ...queue, crossfadeMs: 6000 });
    expect(nativePlaybackMock.setQueue).toHaveBeenLastCalledWith(
      expect.objectContaining({ crossfadeMs: 3000 }),
    );

    await engine.loadQueue({ ...queue, crossfadeMs: 0 });
    expect(nativePlaybackMock.setQueue).toHaveBeenLastCalledWith(
      expect.objectContaining({ crossfadeMs: 0 }),
    );
  });

  it("retries readiness probes while the native service is binding", async () => {
    vi.useFakeTimers();
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 1,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    nativePlaybackMock.getState
      .mockRejectedValueOnce(new Error("service binding"))
      .mockResolvedValue(state);
    nativePlaybackMock.setQueue.mockResolvedValue(state);
    nativePlaybackMock.addListener.mockResolvedValue({
      remove: vi.fn(),
    });
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();

    const loadPromise = engine.loadQueue({
      revision: "queue-rev-1",
      tracks: [],
      currentIndex: 0,
      positionMs: 0,
      autoplay: false,
      repeat: "off",
      crossfadeMs: 0,
      volume: 1,
    });

    await vi.advanceTimersByTimeAsync(150);
    expect(nativePlaybackMock.getState).toHaveBeenCalledTimes(2);
    await expect(loadPromise).resolves.toEqual({ ...state, mixState: null });
    expect(nativePlaybackMock.addListener).not.toHaveBeenCalledWith(
      "ready",
      expect.any(Function),
    );
    vi.useRealTimers();
  });

  it("waits for the native service before draining cold-start events", async () => {
    vi.useFakeTimers();
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    nativePlaybackMock.getState.mockRejectedValue(new Error("service binding"));
    nativePlaybackMock.drainEvents.mockResolvedValue({ events: [] });
    let signalReady!: () => void;
    nativePlaybackMock.addListener.mockImplementation(
      (event: string, listener: () => void) => {
        if (event === "ready") signalReady = listener;
        return Promise.resolve({ remove: vi.fn() });
      },
    );
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();

    const eventsPromise = engine.drainEvents();
    await vi.advanceTimersByTimeAsync(350);

    expect(nativePlaybackMock.drainEvents).not.toHaveBeenCalled();
    expect(nativePlaybackMock.addListener).toHaveBeenCalledWith(
      "ready",
      expect.any(Function),
    );

    signalReady();

    await expect(eventsPromise).resolves.toEqual([]);
    expect(nativePlaybackMock.drainEvents).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });

  it("waits for the native service before reading cold-start state", async () => {
    vi.useFakeTimers();
    vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 1,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    nativePlaybackMock.getState
      .mockRejectedValueOnce(new Error("service binding"))
      .mockRejectedValueOnce(new Error("service binding"))
      .mockRejectedValueOnce(new Error("service binding"))
      .mockResolvedValue(state);
    let signalReady!: () => void;
    nativePlaybackMock.addListener.mockImplementation(
      (event: string, listener: () => void) => {
        if (event === "ready") signalReady = listener;
        return Promise.resolve({ remove: vi.fn() });
      },
    );
    const { NativePlaybackEngine } =
      await import("@/lib/native-playback-engine");
    const engine = new NativePlaybackEngine();

    const statePromise = engine.getState();
    await vi.advanceTimersByTimeAsync(350);

    expect(nativePlaybackMock.getState).toHaveBeenCalledTimes(3);
    signalReady();

    await expect(statePromise).resolves.toEqual({ ...state, mixState: null });
    expect(nativePlaybackMock.getState).toHaveBeenCalledTimes(4);
    vi.useRealTimers();
  });

  describe("cold-start resume", () => {
    const nativeState = {
      revision: "persisted-rev",
      playbackState: "paused",
      isPlaying: false,
      index: 4,
      positionMs: 61_000,
      durationMs: 200_000,
      queueSize: 6,
      crossfadeMs: 0,
      eqEnabled: false,
    };
    const pluginMock = nativePlaybackMock as unknown as Record<
      string,
      ReturnType<typeof vi.fn>
    >;

    it("adopts the persisted revision so only that queue's native state is read", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(nativeState);
      const { NativePlaybackEngine } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();

      engine.adoptPersistedQueueRevision("other-rev");

      expect(engine.currentQueueRevision()).toBe("other-rev");
      await expect(engine.getState()).resolves.toBeNull();
      expect(engine.isCurrentQueueRevision("persisted-rev")).toBe(false);
    });

    it("reports a queue native started itself past the adopted revision", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue({
        ...nativeState,
        revision: "native:car-queue",
      });
      const { NativePlaybackEngine, isNativeOwnedQueueRevision } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();

      engine.adoptPersistedQueueRevision("persisted-rev");

      await expect(engine.getState()).resolves.toBeNull();
      await expect(engine.getNativeOwnedQueue()).resolves.toEqual({
        revision: "native:car-queue",
        queueSize: 6,
      });
      expect(isNativeOwnedQueueRevision("native:car-queue")).toBe(true);
      expect(isNativeOwnedQueueRevision("persisted-rev")).toBe(false);
      expect(isNativeOwnedQueueRevision(undefined)).toBe(false);
    });

    it("reports no native-owned queue for JS queues or an empty native queue", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValueOnce(nativeState);
      nativePlaybackMock.getState.mockResolvedValue({
        ...nativeState,
        revision: "native:emptied",
        queueSize: 0,
      });
      const { NativePlaybackEngine } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();

      await expect(engine.getNativeOwnedQueue()).resolves.toBeNull();
      await expect(engine.getNativeOwnedQueue()).resolves.toBeNull();
    });

    it("lists a native-owned queue's tracks so JS can adopt it", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(nativeState);
      pluginMock.getQueue = vi
        .fn()
        .mockResolvedValueOnce({ ...nativeState, tracks: [] })
        .mockResolvedValueOnce({
          ...nativeState,
          revision: "native:car",
          tracks: [{ id: "t1", entityUid: "u1", title: "Song" }],
          appendedSequence: 4,
        })
        .mockResolvedValueOnce({
          ...nativeState,
          revision: "native:car",
          tracks: [],
        })
        .mockRejectedValueOnce(new Error("old shell"));
      const { NativePlaybackEngine } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();

      await expect(engine.getNativeOwnedQueueSnapshot()).resolves.toBeNull();
      await expect(engine.getNativeOwnedQueueSnapshot()).resolves.toMatchObject(
        {
          revision: "native:car",
          tracks: [{ id: "t1", entityUid: "u1", title: "Song" }],
          appendedSequence: 4,
        },
      );
      await expect(engine.getNativeOwnedQueueSnapshot()).resolves.toBeNull();
      await expect(engine.getNativeOwnedQueueSnapshot()).resolves.toBeNull();
      delete pluginMock.getQueue;
    });

    it("adopting a native-owned queue makes its events current and keeps its continuation native", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue({
        ...nativeState,
        revision: "native:car",
      });
      nativePlaybackMock.getAppendedTracks.mockResolvedValue({
        revision: "native:car",
        tracks: [],
      });
      const { NativePlaybackEngine } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();
      engine.adoptPersistedQueueRevision("persisted-rev");

      engine.adoptNativeOwnedQueue("js-rev");
      expect(engine.currentQueueRevision()).toBe("persisted-rev");

      engine.adoptNativeOwnedQueue("native:car", 7);

      expect(engine.currentQueueRevision()).toBe("native:car");
      expect(engine.isCurrentQueueRevision("native:car")).toBe(true);
      expect(engine.isCurrentQueueRevision("persisted-rev")).toBe(false);
      await expect(engine.getState()).resolves.toMatchObject({
        revision: "native:car",
      });
      await engine.takeAppendedTracks();
      expect(nativePlaybackMock.getAppendedTracks).toHaveBeenCalledWith({
        revision: "native:car",
        afterSequence: 7,
      });
      // JS configurations would be ignored natively: none is minted or sent.
      await engine.setContinuationContext({
        source: "radio",
        preferredDurationMs: 0,
        allowBeatmatch: false,
        allowBassHandoff: false,
        allowLongBeatmatch: false,
        plannerVersion: "smart-mix-v2",
        delivery: "original",
        descriptor: { kind: "seeded_radio", seedType: "artist", seedId: "7" },
      });
      expect(continuationTokenMock).not.toHaveBeenCalled();
      expect(nativePlaybackMock.setContinuation).not.toHaveBeenCalled();
      expect(engine.hasBackgroundContinuation()).toBe(false);
    });

    it("never replaces a revision the engine already owns", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(nativeState);
      nativePlaybackMock.setQueue.mockResolvedValue({
        ...nativeState,
        revision: "live-rev",
      });
      const { NativePlaybackEngine } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();
      await engine.loadQueue({
        revision: "live-rev",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs: 0,
        volume: 1,
      });

      engine.adoptPersistedQueueRevision("persisted-rev");

      expect(engine.currentQueueRevision()).toBe("live-rev");
    });

    it("announces each loaded native revision so it can be persisted", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(nativeState);
      nativePlaybackMock.setQueue.mockResolvedValue({
        ...nativeState,
        revision: "live-rev",
      });
      const { NativePlaybackEngine, NATIVE_QUEUE_REVISION_EVENT } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();
      const listener = vi.fn();
      window.addEventListener(NATIVE_QUEUE_REVISION_EVENT, listener);

      await engine.loadQueue({
        revision: "live-rev",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs: 0,
        volume: 1,
      });
      window.removeEventListener(NATIVE_QUEUE_REVISION_EVENT, listener);

      expect(listener).toHaveBeenCalledTimes(1);
    });

    it("reads the durable native events and acknowledges them by sequence", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(nativeState);
      const trackChanged = {
        revision: "persisted-rev",
        nativeSequence: 12,
        index: 1,
        positionMs: 0,
        durationMs: 1,
        isPlaying: true,
      };
      pluginMock.getDurableEvents = vi.fn().mockResolvedValue({
        events: [
          { event: "trackChanged", payload: trackChanged },
          { event: "trackChanged" },
        ],
      });
      const ackEvents = vi.fn().mockResolvedValue(undefined);
      pluginMock.ackEvents = ackEvents;
      const { NativePlaybackEngine } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();

      await expect(engine.getDurableEvents()).resolves.toEqual([
        { event: "trackChanged", payload: trackChanged },
      ]);
      await engine.acknowledgeEvents(12);

      expect(ackEvents).toHaveBeenCalledWith({ sequence: 12 });
    });

    it("treats a native shell without durable events as having none", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(nativeState);
      pluginMock.getDurableEvents = vi
        .fn()
        .mockRejectedValue(new Error("not implemented"));
      pluginMock.ackEvents = vi
        .fn()
        .mockRejectedValue(new Error("not implemented"));
      const { NativePlaybackEngine } =
        await import("@/lib/native-playback-engine");
      const engine = new NativePlaybackEngine();

      await expect(engine.getDurableEvents()).resolves.toEqual([]);
      await expect(engine.acknowledgeEvents(3)).resolves.toBeUndefined();
    });
  });

  describe("native continuation", () => {
    const state = {
      revision: "queue-rev-1",
      playbackState: "paused",
      isPlaying: false,
      index: 0,
      positionMs: 0,
      durationMs: 0,
      queueSize: 2,
      crossfadeMs: 12000,
      eqEnabled: false,
    };
    const context = {
      source: "playlist",
      preferredDurationMs: 12000,
      allowBeatmatch: false,
      allowBassHandoff: false,
      allowLongBeatmatch: false,
      delivery: "balanced",
      descriptor: null,
      plannerVersion: "smart-mix-v2" as const,
    };

    async function loadQueue(crossfadeMs: number) {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(state);
      nativePlaybackMock.setQueue.mockResolvedValue(state);
      nativePlaybackMock.setContinuation.mockResolvedValue(undefined);
      continuationTokenMock.mockResolvedValue({
        token: "crv_continuation",
        expiresAtMs: 1_800_000_000_000,
        apiBase: "https://api.example",
      });
      const nativeEngineModule = await import("@/lib/native-playback-engine");
      const engine = new nativeEngineModule.NativePlaybackEngine();
      await engine.loadQueue({
        revision: "queue-rev-1",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs,
        volume: 1,
        continuation: context,
      });
      return engine;
    }

    it("hands the continuation token and queue context to the native service", async () => {
      await loadQueue(12000);

      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith({
          token: "crv_continuation",
          expiresAtMs: 1_800_000_000_000,
          apiBase: "https://api.example",
          source: "playlist",
          preferredDurationMs: 12000,
          allowBeatmatch: false,
          allowBassHandoff: false,
          allowLongBeatmatch: false,
          delivery: "balanced",
          refill: false,
          plannerVersion: "smart-mix-v2",
        }),
      );
      expect(nativePlaybackMock.setQueue.mock.calls[0]![0]).not.toHaveProperty(
        "continuation",
      );
    });

    it("follows Smart Mix mode changes in the continuation context", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      const { continuationWithModes } =
        await import("@/lib/native-playback-engine");
      const capabilities = {
        available: true,
        nativeCrossfade: true,
        nativeBeatmatch: true,
        nativeBassHandoff: true,
        nativeLongBeatmatch: false,
      };

      expect(continuationWithModes(undefined, capabilities)).toBeNull();
      expect(
        continuationWithModes(context, {
          ...capabilities,
          nativeBeatmatch: false,
          nativeBassHandoff: false,
          nativeLongBeatmatch: false,
        }),
      ).toBeNull();
      expect(continuationWithModes(context, capabilities)).toEqual({
        ...context,
        allowBeatmatch: true,
        allowBassHandoff: true,
        allowLongBeatmatch: false,
      });
    });

    it("continuationWithModes follows a planner change", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      const { continuationWithModes } =
        await import("@/lib/native-playback-engine");
      const v3Context = { ...context, plannerVersion: "smart-mix-v3" as const };
      // Same beatmatch, bass and long modes as the context: only the planner differs.
      const capabilitiesResolvingV2 = {
        available: true,
        nativeCrossfade: true,
        nativeBeatmatch: false,
        nativeBassHandoff: false,
        nativeLongBeatmatch: false,
        plannerVersion: "smart-mix-v2",
      };
      const capabilitiesResolvingV3 = {
        ...capabilitiesResolvingV2,
        plannerVersions: ["smart-mix-v2", "smart-mix-v3"],
        listenPlannerVersion: "smart-mix-v3",
      };

      expect(continuationWithModes(v3Context, capabilitiesResolvingV2)).toEqual(
        {
          ...v3Context,
          plannerVersion: "smart-mix-v2",
        },
      );
      expect(
        continuationWithModes(v3Context, capabilitiesResolvingV3),
      ).toBeNull();
    });

    it("configures the native continuation with the planner", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(state);
      nativePlaybackMock.setQueue.mockResolvedValue(state);
      nativePlaybackMock.setContinuation.mockResolvedValue(undefined);
      continuationTokenMock.mockResolvedValue({
        token: "crv_continuation",
        expiresAtMs: 1_800_000_000_000,
        apiBase: "https://api.example",
      });
      const nativeEngineModule = await import("@/lib/native-playback-engine");
      const engine = new nativeEngineModule.NativePlaybackEngine();

      await engine.loadQueue({
        revision: "queue-rev-1",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs: 12000,
        volume: 1,
        continuation: { ...context, plannerVersion: "smart-mix-v3" },
      });

      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith(
          expect.objectContaining({ plannerVersion: "smart-mix-v3" }),
        ),
      );
    });

    it("clears native continuation when the queue does not mix", async () => {
      await loadQueue(0);

      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith({
          token: "",
        }),
      );
      expect(continuationTokenMock).not.toHaveBeenCalled();
    });

    it("keeps native refill for an infinite queue even without crossfade", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(state);
      nativePlaybackMock.setQueue.mockResolvedValue(state);
      continuationTokenMock.mockResolvedValue({
        token: "crv_radio",
        expiresAtMs: 1_800_000_000_000,
        apiBase: "https://api.example",
      });
      const nativeEngineModule = await import("@/lib/native-playback-engine");
      const engine = new nativeEngineModule.NativePlaybackEngine();
      const descriptor = {
        kind: "shaped_radio" as const,
        sessionId: "radio-1",
      };

      await engine.loadQueue({
        revision: "queue-rev-1",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs: 0,
        volume: 1,
        continuation: { ...context, descriptor },
      });

      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith(
          expect.objectContaining({ token: "crv_radio", refill: true }),
        ),
      );
      expect(nativePlaybackMock.setContinuation).not.toHaveBeenCalledWith({
        token: "",
      });
    });

    it("reconfigures native continuation when crossfade is switched on", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(state);
      nativePlaybackMock.setQueue.mockResolvedValue(state);
      nativePlaybackMock.setCrossfadeMs.mockResolvedValue(state);
      continuationTokenMock.mockResolvedValue({
        token: "crv_queue",
        expiresAtMs: 1_800_000_000_000,
        apiBase: "https://api.example",
      });
      const nativeEngineModule = await import("@/lib/native-playback-engine");
      const engine = new nativeEngineModule.NativePlaybackEngine();

      await engine.loadQueue({
        revision: "queue-rev-1",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs: 0,
        volume: 1,
        continuation: context,
      });
      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith({
          token: "",
        }),
      );

      await engine.setCrossfadeMs(6000);

      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
          expect.objectContaining({ token: "crv_queue", refill: false }),
        ),
      );
    });

    it("asks native to refill when the queue has a continuation descriptor", async () => {
      vi.doMock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
      nativePlaybackMock.getState.mockResolvedValue(state);
      nativePlaybackMock.setQueue.mockResolvedValue(state);
      continuationTokenMock.mockResolvedValue({
        token: "crv_radio",
        expiresAtMs: 1_800_000_000_000,
        apiBase: "https://api.example",
      });
      const nativeEngineModule = await import("@/lib/native-playback-engine");
      const engine = new nativeEngineModule.NativePlaybackEngine();
      const descriptor = {
        kind: "shaped_radio" as const,
        sessionId: "radio-1",
      };

      await engine.loadQueue({
        revision: "queue-rev-1",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs: 12000,
        volume: 1,
        continuation: { ...context, descriptor },
      });

      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith(
          expect.objectContaining({ token: "crv_radio", refill: true }),
        ),
      );
      expect(continuationTokenMock).toHaveBeenCalledWith(descriptor);
    });

    it("refreshes an expired authorization when the app resumes", async () => {
      const engine = await loadQueue(12000);
      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith(
          expect.objectContaining({ token: "crv_continuation" }),
        ),
      );
      const now = vi.spyOn(Date, "now").mockReturnValue(1_800_000_000_001);
      try {
        continuationTokenMock.mockResolvedValue({
          token: "fresh-token",
          expiresAtMs: 1_800_000_100_000,
          apiBase: "https://api.example",
        });
        window.dispatchEvent(new CustomEvent("crate:app-resumed"));
        await vi.waitFor(() =>
          expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith(
            expect.objectContaining({ token: "fresh-token" }),
          ),
        );
      } finally {
        now.mockRestore();
        await engine.destroy();
      }
    });

    it("does not reinstall an unchanged authorization when the app resumes", async () => {
      const engine = await loadQueue(12000);
      await vi.waitFor(() =>
        expect(nativePlaybackMock.setContinuation).toHaveBeenCalledWith(
          expect.objectContaining({ token: "crv_continuation" }),
        ),
      );
      continuationTokenMock.mockClear();
      nativePlaybackMock.setContinuation.mockClear();
      window.dispatchEvent(new CustomEvent("crate:app-resumed"));
      await Promise.resolve();
      await Promise.resolve();
      expect(continuationTokenMock).not.toHaveBeenCalled();
      expect(nativePlaybackMock.setContinuation).not.toHaveBeenCalled();
      await engine.destroy();
    });

    it("updates Infinite and repeat without reloading the current queue", async () => {
      const engine = await loadQueue(0);
      const descriptor = {
        kind: "shaped_radio" as const,
        sessionId: "session-1",
        batchIndex: 4,
      };
      await engine.setContinuationContext({ ...context, descriptor });
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({
          refill: true,
          sessionId: "session-1",
          batchIndex: 4,
        }),
      );
      nativePlaybackMock.setRepeat.mockResolvedValue(state);
      await engine.setRepeat("all");
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({ refill: false }),
      );
      await engine.setRepeat("off");
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({ refill: true }),
      );
      expect(nativePlaybackMock.setQueue).toHaveBeenCalledTimes(1);
    });

    it("revision removal: configures native refill without a numeric session revision", async () => {
      const engine = await loadQueue(0);
      await engine.setContinuationContext({
        ...context,
        descriptor: {
          kind: "shaped_radio",
          sessionId: "session-1",
          batchIndex: 2,
        },
      });

      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sessionId: "session-1",
          batchIndex: 2,
          refill: true,
        }),
      );
      expect(
        nativePlaybackMock.setContinuation.mock.calls[
          nativePlaybackMock.setContinuation.mock.calls.length - 1
        ]?.[0],
      ).not.toHaveProperty("revision");
      expect(nativePlaybackMock.setQueue.mock.calls[0]?.[0].revision).toBe(
        "queue-rev-1",
      );
    });

    it("revision removal: adopts a same-session native cursor while preserving the string queue guard", async () => {
      const engine = await loadQueue(0);
      await engine.setContinuationContext({
        ...context,
        descriptor: {
          kind: "shaped_radio",
          sessionId: "session-1",
          batchIndex: 2,
        },
      });
      const entry = {
        sequence: 3,
        id: "uid-9",
        entityUid: "uid-9",
        durationMs: 180000,
        source: { entity_uid: "uid-9" },
      };
      nativePlaybackMock.getAppendedTracks.mockResolvedValueOnce({
        revision: state.revision,
        continuationSessionId: "session-1",
        continuationBatchIndex: 6,
        continuationRevision: 99,
        tracks: [entry],
      });

      expect(await engine.takeAppendedTracks()).toEqual([entry]);
      expect(engine.getContinuationCursor()).toEqual({
        sessionId: "session-1",
        batchIndex: 6,
      });
      nativePlaybackMock.getAppendedTracks.mockResolvedValueOnce({
        revision: "old-queue",
        continuationSessionId: "session-1",
        continuationBatchIndex: 9,
        tracks: [entry],
      });
      expect(await engine.takeAppendedTracks()).toEqual([]);
      expect(engine.getContinuationCursor()).toEqual({
        sessionId: "session-1",
        batchIndex: 6,
      });
      expect(nativePlaybackMock.getAppendedTracks).toHaveBeenLastCalledWith({
        revision: state.revision,
        afterSequence: 3,
      });
    });

    it("revision removal: only an authoritative cursor can rewind the same native session", async () => {
      const engine = await loadQueue(0);
      await engine.setContinuationContext({
        ...context,
        descriptor: {
          kind: "shaped_radio",
          sessionId: "session-1",
          batchIndex: 2,
        },
      });
      await engine.setContinuationCursor(
        JSON.parse('{"sessionId":"session-1","batchIndex":10,"revision":1}'),
      );
      await engine.setContinuationCursor(
        JSON.parse('{"sessionId":"session-1","batchIndex":6,"revision":99}'),
      );
      expect(engine.getContinuationCursor()).toEqual({
        sessionId: "session-1",
        batchIndex: 10,
      });
      await engine.setContinuationCursor(
        JSON.parse('{"sessionId":"session-1","batchIndex":6,"revision":99}'),
        true,
      );
      expect(engine.getContinuationCursor()).toEqual({
        sessionId: "session-1",
        batchIndex: 6,
      });
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sessionId: "session-1",
          batchIndex: 6,
          authoritativeCursor: true,
        }),
      );
      expect(
        nativePlaybackMock.setContinuation.mock.calls[
          nativePlaybackMock.setContinuation.mock.calls.length - 1
        ]?.[0],
      ).not.toHaveProperty("revision");
    });

    it("owns background refill only after a usable native configuration is installed", async () => {
      const engine = await loadQueue(0);
      expect(engine.hasBackgroundContinuation()).toBe(false);
      const withDescriptor = {
        ...context,
        descriptor: { kind: "shaped_radio" as const, sessionId: "session-1" },
      };
      await engine.setContinuationContext(withDescriptor);
      expect(engine.hasBackgroundContinuation()).toBe(true);
      nativePlaybackMock.setContinuation.mockRejectedValueOnce(
        new Error("service unavailable"),
      );
      await engine.setContinuationContext(withDescriptor);
      expect(engine.hasBackgroundContinuation()).toBe(false);
      await engine.setContinuationContext(withDescriptor);
      expect(engine.hasBackgroundContinuation()).toBe(true);
      await engine.setContinuationContext();
      expect(engine.hasBackgroundContinuation()).toBe(false);
      continuationTokenMock.mockResolvedValueOnce({
        token: "expired",
        expiresAtMs: 1,
        apiBase: "https://api.example",
      });
      await engine.setContinuationContext(withDescriptor);
      expect(engine.hasBackgroundContinuation()).toBe(false);
      await engine.destroy();
    });

    it("adopts a native cursor even if a completed batch appended no tracks", async () => {
      const engine = await loadQueue(0);
      await engine.setContinuationContext({
        ...context,
        descriptor: {
          kind: "shaped_radio",
          sessionId: "session-1",
          batchIndex: 2,
        },
      });
      nativePlaybackMock.getAppendedTracks.mockResolvedValue({
        revision: state.revision,
        tracks: [],
        continuationSessionId: "session-1",
        continuationBatchIndex: 6,
      });
      expect(await engine.takeAppendedTracks()).toEqual([]);
      expect(engine.getContinuationCursor()).toEqual({
        sessionId: "session-1",
        batchIndex: 6,
      });
      await engine.setContinuationContext({
        ...context,
        descriptor: {
          kind: "shaped_radio",
          sessionId: "session-1",
          batchIndex: 2,
        },
      });
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({ batchIndex: 6 }),
      );
    });

    it("publishes each foreground ACK before background refill and ignores an older native cursor", async () => {
      const engine = await loadQueue(0);
      await engine.setContinuationContext({
        ...context,
        descriptor: {
          kind: "seeded_radio",
          seedType: "album",
          seedId: "42",
          sessionId: "session-1",
          batchIndex: 0,
        },
      });
      for (const batchIndex of [1, 2]) {
        await engine.setContinuationCursor({
          sessionId: "session-1",
          batchIndex,
        });
        nativePlaybackMock.getAppendedTracks.mockResolvedValue({
          revision: state.revision,
          tracks: [],
          continuationSessionId: "session-1",
          continuationBatchIndex: 0,
        });
        await engine.takeAppendedTracks();
        expect(engine.getContinuationCursor()).toEqual({
          sessionId: "session-1",
          batchIndex,
        });
      }
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sessionId: "session-1",
          batchIndex: 2,
          refill: true,
        }),
      );
      expect(nativePlaybackMock.setQueue).toHaveBeenCalledOnce();
    });

    it("realigns an authoritative server cursor without reloading the native queue", async () => {
      const engine = await loadQueue(0);
      await engine.setContinuationContext({
        ...context,
        descriptor: {
          kind: "seeded_radio",
          seedType: "album",
          seedId: "42",
          sessionId: "session-1",
          batchIndex: 10,
        },
      });
      await engine.setContinuationCursor({
        sessionId: "session-1",
        batchIndex: 10,
      });
      await engine.setContinuationCursor(
        { sessionId: "session-1", batchIndex: 6 },
        true,
      );
      nativePlaybackMock.getAppendedTracks.mockResolvedValue({
        revision: state.revision,
        tracks: [],
        continuationSessionId: "session-1",
        continuationBatchIndex: 6,
      });
      await engine.takeAppendedTracks();
      expect(engine.getContinuationCursor()).toEqual({
        sessionId: "session-1",
        batchIndex: 6,
      });
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sessionId: "session-1",
          batchIndex: 6,
          authoritativeCursor: true,
        }),
      );
      expect(nativePlaybackMock.setQueue).toHaveBeenCalledOnce();
    });

    it("reissues rejected authorization once and ignores another queue's rejection", async () => {
      const engine = await loadQueue(12000);
      const call = nativePlaybackMock.addListener.mock.calls.find(
        ([event]) => event === "continuationAuthorizationRequired",
      );
      const listener = call![1] as (event: { revision: string }) => void;
      const before = continuationTokenMock.mock.calls.length;
      listener({ revision: "old-queue" });
      expect(continuationTokenMock).toHaveBeenCalledTimes(before);
      listener({ revision: state.revision });
      await vi.waitFor(() =>
        expect(continuationTokenMock).toHaveBeenCalledTimes(before + 1),
      );
      listener({ revision: state.revision });
      await Promise.resolve();
      expect(invalidateContinuationTokenMock).toHaveBeenCalled();
      expect(continuationTokenMock).toHaveBeenCalledTimes(before + 1);
      await engine.destroy();
    });

    it("clears continuation authorization and rejects an in-flight token on logout", async () => {
      const engine = await loadQueue(12000);
      let resolveToken: (token: {
        token: string;
        expiresAtMs: number;
        apiBase: string;
      }) => void = () => {};
      continuationTokenMock.mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveToken = resolve;
          }),
      );
      const pending = engine.setContinuationContext({ ...context });
      window.dispatchEvent(new CustomEvent("crate:auth-runtime-reset"));
      resolveToken({
        token: "stale-token",
        expiresAtMs: 1_800_000_000_000,
        apiBase: "https://api.example",
      });
      await pending;
      expect(invalidateContinuationTokenMock).toHaveBeenCalled();
      expect(nativePlaybackMock.setContinuation).toHaveBeenLastCalledWith({
        token: "",
      });
      expect(nativePlaybackMock.setContinuation).not.toHaveBeenCalledWith(
        expect.objectContaining({ token: "stale-token" }),
      );
      await engine.destroy();
    });

    it("takes each natively appended track once per queue revision", async () => {
      await loadQueue(12000);
      const nativeEngineModule = await import("@/lib/native-playback-engine");
      const engine = nativeEngineModule.nativePlaybackEngine;
      await engine.loadQueue({
        revision: "queue-rev-1",
        tracks: [],
        currentIndex: 0,
        positionMs: 0,
        autoplay: false,
        repeat: "off",
        crossfadeMs: 12000,
        volume: 1,
      });
      const entry = {
        sequence: 3,
        id: "uid-9",
        entityUid: "uid-9",
        durationMs: 180000,
        source: { entity_uid: "uid-9" },
      };
      nativePlaybackMock.getAppendedTracks
        .mockResolvedValueOnce({ revision: "queue-rev-1", tracks: [entry] })
        .mockResolvedValueOnce({ revision: "queue-rev-1", tracks: [] })
        .mockResolvedValueOnce({ revision: "other-rev", tracks: [entry] });

      expect(await engine.takeAppendedTracks()).toEqual([entry]);
      expect(await engine.takeAppendedTracks()).toEqual([]);
      expect(nativePlaybackMock.getAppendedTracks).toHaveBeenLastCalledWith({
        revision: "queue-rev-1",
        afterSequence: 3,
      });
      expect(await engine.takeAppendedTracks()).toEqual([]);
    });
  });
});
