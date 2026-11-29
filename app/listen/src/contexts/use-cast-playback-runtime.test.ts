import { act, renderHook } from "@testing-library/react";
import { createElement, Suspense, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { CastPlaybackState } from "@/lib/cast-sender";
import {
  castQueueIndex,
  useCastPlaybackRuntime,
} from "./use-cast-playback-runtime";

const { subscribeMock } = vi.hoisted(() => ({
  subscribeMock: vi.fn(),
}));

vi.mock("@/lib/cast-sender", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/cast-sender")>()),
  subscribeCastPlaybackState: subscribeMock,
}));

describe("castQueueIndex", () => {
  const queue = [{ id: "a" }, { id: "b" }, { id: "c" }, { id: "b" }];

  it("keeps the receiver index when no queue track is reported", () => {
    expect(castQueueIndex(queue, { currentIndex: 2 })).toBe(2);
    expect(castQueueIndex(queue, {})).toBeUndefined();
  });

  it("maps a default receiver window item to its place in the queue", () => {
    expect(castQueueIndex(queue, { currentIndex: 0, queueTrackId: "c" })).toBe(
      2,
    );
    expect(castQueueIndex(queue, { queueTrackId: "a" })).toBe(0);
  });

  it("picks the occurrence nearest the native hint for repeated tracks", () => {
    expect(castQueueIndex(queue, { currentIndex: 3, queueTrackId: "b" })).toBe(
      3,
    );
    expect(castQueueIndex(queue, { currentIndex: 0, queueTrackId: "b" })).toBe(
      1,
    );
  });

  it("leaves the index alone when the track left the queue", () => {
    expect(
      castQueueIndex(queue, { currentIndex: 1, queueTrackId: "gone" }),
    ).toBeUndefined();
  });
});

describe("useCastPlaybackRuntime", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("commits the queue index of the window track the receiver plays", () => {
    let listener: ((state: CastPlaybackState) => void) | undefined;
    subscribeMock.mockImplementation((nextListener) => {
      listener = nextListener;
      return vi.fn();
    });
    const commitCurrentIndex = vi.fn();
    const queueRef = { current: [{ id: "a" }, { id: "b" }, { id: "c" }] };

    renderHook(() =>
      useCastPlaybackRuntime({
        queueRef,
        commitCurrentTime: vi.fn(),
        commitCurrentIndex,
        commitDuration: vi.fn(),
        commitIsBuffering: vi.fn(),
        commitIsPlaying: vi.fn(),
        setVolumeState: vi.fn(),
      }),
    );

    act(() => {
      listener?.({
        active: true,
        currentIndex: 0,
        queueTrackId: "c",
        currentTime: 1,
        duration: 200,
        isBuffering: false,
        isPlaying: true,
      });
    });

    expect(commitCurrentIndex).toHaveBeenCalledWith(2);
  });

  it("commits authoritative Cast progress and playback state", () => {
    let listener: ((state: CastPlaybackState) => void) | undefined;
    const unsubscribe = vi.fn();
    subscribeMock.mockImplementation((nextListener) => {
      listener = nextListener;
      return unsubscribe;
    });
    const commitCurrentTime = vi.fn();
    const commitCurrentIndex = vi.fn();
    const commitDuration = vi.fn();
    const commitIsBuffering = vi.fn();
    const commitIsPlaying = vi.fn();
    const setVolumeState = vi.fn();

    const { result, unmount } = renderHook(() =>
      useCastPlaybackRuntime({
        commitCurrentTime,
        commitCurrentIndex,
        commitDuration,
        commitIsBuffering,
        commitIsPlaying,
        setVolumeState,
      }),
    );

    act(() => {
      listener?.({
        active: true,
        currentIndex: 3,
        currentTime: 42.5,
        duration: 185,
        isBuffering: false,
        isPlaying: true,
        volume: 0.7,
      });
    });

    expect(result.current).toBe(true);
    expect(commitCurrentTime).toHaveBeenCalledWith(42.5);
    expect(commitCurrentIndex).toHaveBeenCalledWith(3);
    expect(commitDuration).toHaveBeenCalledWith(185);
    expect(commitIsBuffering).toHaveBeenCalledWith(false);
    expect(commitIsPlaying).toHaveBeenCalledWith(true);
    expect(setVolumeState).toHaveBeenCalledWith(0.7);

    unmount();
    expect(unsubscribe).toHaveBeenCalledOnce();
  });

  it("ignores snapshots after the Cast session has ended", () => {
    let listener: ((state: CastPlaybackState) => void) | undefined;
    subscribeMock.mockImplementation((nextListener) => {
      listener = nextListener;
      return vi.fn();
    });
    const commitCurrentTime = vi.fn();

    const { result } = renderHook(() =>
      useCastPlaybackRuntime({
        commitCurrentTime,
        commitCurrentIndex: vi.fn(),
        commitDuration: vi.fn(),
        commitIsBuffering: vi.fn(),
        commitIsPlaying: vi.fn(),
        setVolumeState: vi.fn(),
      }),
    );

    act(() => {
      listener?.({
        active: false,
        currentTime: 0,
        duration: 0,
        isBuffering: false,
        isPlaying: false,
      });
    });

    expect(result.current).toBe(false);
    expect(commitCurrentTime).not.toHaveBeenCalled();
  });

  it("keeps the committed disconnect callback during a suspended render", async () => {
    let listener!: (state: CastPlaybackState) => void;
    subscribeMock.mockImplementation((nextListener) => {
      listener = nextListener;
      return vi.fn();
    });
    const committedDisconnect = vi.fn();
    const pendingDisconnect = vi.fn();
    const never = new Promise<void>(() => {});
    const opts = {
      onDisconnect: committedDisconnect,
      commitCurrentTime: vi.fn(),
      commitCurrentIndex: vi.fn(),
      commitDuration: vi.fn(),
      commitIsBuffering: vi.fn(),
      commitIsPlaying: vi.fn(),
      setVolumeState: vi.fn(),
    };
    const { rerender } = renderHook(
      ({ onDisconnect, suspended }) => {
        const runtime = useCastPlaybackRuntime({ ...opts, onDisconnect });
        if (suspended) throw never;
        return runtime;
      },
      {
        initialProps: { onDisconnect: committedDisconnect, suspended: false },
        wrapper: ({ children }: { children: ReactNode }) =>
          createElement(Suspense, { fallback: null }, children),
      },
    );
    const snapshot = {
      active: true,
      currentTime: 20,
      duration: 100,
      isBuffering: false,
      isPlaying: true,
    };
    act(() => listener(snapshot));

    await act(async () => {
      rerender({ onDisconnect: pendingDisconnect, suspended: true });
    });
    act(() => listener({ ...snapshot, active: false }));

    expect(committedDisconnect).toHaveBeenCalledOnce();
    expect(pendingDisconnect).not.toHaveBeenCalled();
  });
});

it("signals EOF only once and cancels ownership when Cast disconnects", () => {
  let listener!: (state: CastPlaybackState) => void;
  subscribeMock.mockImplementation((callback) => {
    listener = callback;
    return vi.fn();
  });
  const onQueueEnded = vi.fn(() => true);
  const onResume = vi.fn();
  const onDisconnect = vi.fn();
  const commitIsBuffering = vi.fn();
  renderHook(() =>
    useCastPlaybackRuntime({
      queueRef: { current: ["last"] },
      onQueueEnded,
      onResume,
      onDisconnect,
      commitCurrentIndex: vi.fn(),
      commitCurrentTime: vi.fn(),
      commitDuration: vi.fn(),
      commitIsPlaying: vi.fn(),
      commitIsBuffering,
      setVolumeState: vi.fn(),
    }),
  );
  const state = {
    active: true,
    currentIndex: 0,
    currentTime: 50,
    duration: 100,
    isPlaying: true,
    isBuffering: false,
  };
  act(() => listener(state));
  expect(onResume).toHaveBeenCalledOnce();
  act(() => listener({ ...state, isPlaying: false }));
  expect(onQueueEnded).not.toHaveBeenCalled();
  act(() => listener(state));
  act(() => listener({ ...state, currentTime: 100, isPlaying: false }));
  act(() => listener({ ...state, currentTime: 100, isPlaying: false }));
  expect(onQueueEnded).toHaveBeenCalledOnce();
  expect(commitIsBuffering).toHaveBeenLastCalledWith(false);
  act(() => listener({ ...state, active: false }));
  expect(onDisconnect).toHaveBeenCalledOnce();
});

it("treats an external PAUSED status at the end as cancellation, not EOF", () => {
  let listener!: (state: CastPlaybackState) => void;
  subscribeMock.mockImplementation((callback) => {
    listener = callback;
    return vi.fn();
  });
  const onPause = vi.fn();
  const onQueueEnded = vi.fn(() => true);
  renderHook(() =>
    useCastPlaybackRuntime({
      queueRef: { current: ["last"] },
      onPause,
      onQueueEnded,
      commitCurrentIndex: vi.fn(),
      commitCurrentTime: vi.fn(),
      commitDuration: vi.fn(),
      commitIsPlaying: vi.fn(),
      commitIsBuffering: vi.fn(),
      setVolumeState: vi.fn(),
    }),
  );
  const state = {
    active: true,
    currentIndex: 0,
    currentTime: 100,
    duration: 100,
    isPlaying: true,
    isBuffering: false,
  };
  act(() => listener(state));
  act(() =>
    listener({
      ...state,
      isPlaying: false,
      playerState: "PAUSED",
      mediaFinished: true,
    }),
  );
  expect(onPause).toHaveBeenCalledOnce();
  expect(onQueueEnded).not.toHaveBeenCalled();
});

it("continues explicit EOF once even when the last sampled progress precedes the end", () => {
  let listener!: (state: CastPlaybackState) => void;
  subscribeMock.mockImplementation((callback) => {
    listener = callback;
    return vi.fn();
  });
  const onQueueEnded = vi.fn(() => true);
  const onPause = vi.fn();
  renderHook(() =>
    useCastPlaybackRuntime({
      queueRef: { current: ["last"] },
      onQueueEnded,
      onPause,
      commitCurrentIndex: vi.fn(),
      commitCurrentTime: vi.fn(),
      commitDuration: vi.fn(),
      commitIsPlaying: vi.fn(),
      commitIsBuffering: vi.fn(),
      setVolumeState: vi.fn(),
    }),
  );
  const state = {
    active: true,
    currentIndex: 0,
    currentTime: 98.9,
    duration: 100,
    isPlaying: true,
    isBuffering: false,
  };
  act(() => listener(state));
  const ended = {
    ...state,
    isPlaying: false,
    playerState: "IDLE",
    mediaFinished: true,
  };
  act(() => listener(ended));
  act(() => listener(ended));
  expect(onQueueEnded).toHaveBeenCalledOnce();
  expect(onPause).not.toHaveBeenCalled();
});

describe("Cast queue transitions", () => {
  function setup(queue = ["one", "two"]) {
    let listener!: (state: CastPlaybackState) => void;
    subscribeMock.mockImplementation((callback) => {
      listener = callback;
      return vi.fn();
    });
    const onPause = vi.fn();
    const onQueueEnded = vi.fn(() => true);
    renderHook(() =>
      useCastPlaybackRuntime({
        queueRef: { current: queue },
        onPause,
        onQueueEnded,
        commitCurrentIndex: vi.fn(),
        commitCurrentTime: vi.fn(),
        commitDuration: vi.fn(),
        commitIsPlaying: vi.fn(),
        commitIsBuffering: vi.fn(),
        setVolumeState: vi.fn(),
      }),
    );
    const state: CastPlaybackState = {
      active: true,
      currentIndex: 0,
      currentTime: 80,
      duration: 100,
      isPlaying: true,
      isBuffering: false,
      playerState: "PLAYING",
    };
    const publish = (next: CastPlaybackState) => act(() => listener(next));
    return { state, publish, onPause, onQueueEnded };
  }

  it("keeps refill ownership through intermediate IDLE but cancels it on PAUSED", () => {
    const { state, publish, onPause, onQueueEnded } = setup();
    publish(state);
    publish({ ...state, isPlaying: false, playerState: "IDLE" });
    publish({
      ...state,
      currentIndex: 1,
      currentTime: 0,
      isPlaying: false,
      isBuffering: true,
      playerState: "BUFFERING",
    });
    publish({ ...state, currentIndex: 1, currentTime: 1 });

    expect(onPause).not.toHaveBeenCalled();
    expect(onQueueEnded).not.toHaveBeenCalled();

    publish({
      ...state,
      currentIndex: 1,
      isPlaying: false,
      playerState: "PAUSED",
    });
    expect(onPause).toHaveBeenCalledOnce();
    expect(onQueueEnded).not.toHaveBeenCalled();
  });

  it("accepts legacy EOF two seconds before duration without completing earlier samples", () => {
    const { state, publish, onQueueEnded } = setup(["last"]);
    publish(state);
    publish({
      ...state,
      currentTime: 97.9,
      isPlaying: false,
      playerState: "IDLE",
    });
    expect(onQueueEnded).not.toHaveBeenCalled();

    publish({ ...state, currentTime: 98 });
    publish({
      ...state,
      currentTime: 98,
      isPlaying: false,
      playerState: "IDLE",
    });
    publish({
      ...state,
      currentTime: 98,
      isPlaying: false,
      playerState: "IDLE",
    });

    expect(onQueueEnded).toHaveBeenCalledOnce();
  });

  it("honors explicit mediaFinished false instead of applying the legacy EOF heuristic", () => {
    const { state, publish, onQueueEnded } = setup(["last"]);
    publish(state);
    publish({
      ...state,
      currentTime: 100,
      isPlaying: false,
      playerState: "IDLE",
      mediaFinished: false,
    });

    expect(onQueueEnded).not.toHaveBeenCalled();
  });

  it("retains EOF intent when the receiver publishes IDLE before mediaFinished", () => {
    const { state, publish, onQueueEnded } = setup(["last"]);
    publish(state);
    publish({
      ...state,
      isPlaying: false,
      playerState: "IDLE",
      mediaFinished: false,
    });
    publish({
      ...state,
      isPlaying: false,
      playerState: "IDLE",
      mediaFinished: true,
    });
    publish({
      ...state,
      isPlaying: false,
      playerState: "IDLE",
      mediaFinished: true,
    });

    expect(onQueueEnded).toHaveBeenCalledOnce();
  });
});
