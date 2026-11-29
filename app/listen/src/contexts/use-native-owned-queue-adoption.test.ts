import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { PlaySource, Track } from "./player-types";
import type { NativeOwnedQueueSnapshot } from "@/lib/android-native-engine";

const engine = vi.hoisted(() => ({
  revision: "js:persisted",
  getNativeOwnedQueueSnapshot: vi.fn(),
  adoptNativeOwnedQueue: vi.fn(),
  currentQueueRevision: vi.fn(),
}));
vi.mock("@/lib/android-native-engine", () => ({
  androidNativeEngine: engine,
  shouldUseAndroidNativePlayer: () => true,
}));

import {
  nativeArtworkPath,
  nativeQueueTrackToTrack,
  useNativeOwnedQueueAdoption,
} from "./use-native-owned-queue-adoption";

const carQueue: NativeOwnedQueueSnapshot = {
  revision: "native:car",
  playbackState: "playing",
  isPlaying: true,
  index: 1,
  positionMs: 42_000,
  durationMs: 0,
  queueSize: 2,
  crossfadeMs: 0,
  eqEnabled: false,
  appendedSequence: 3,
  tracks: [
    {
      id: "g1",
      entityUid: "u1",
      title: "First",
      artist: "Band",
      album: "Record",
      artwork: "https://music.example/api/albums/by-entity/a1/cover?size=512",
      durationMs: 200_000,
    },
    {
      id: "g2",
      entityUid: "u2",
      title: "Second",
      artist: "Band",
      durationMs: 180_000,
    },
  ],
};

function setup(
  initialQueue: Track[] = [{ id: "old", title: "Old", artist: "Band" }],
) {
  const queueRef = { current: initialQueue };
  const playSourceRef = {
    current: { type: "album", name: "Old" } as PlaySource | null,
  };
  const shuffleRef = { current: true };
  const unshuffledQueueRef = { current: initialQueue as Track[] | null };
  const readiness = { current: { ready: true, generation: 0 } };
  const jamLocked = { current: false };
  const calls = {
    commitQueue: vi.fn((queue: Track[]) => {
      queueRef.current = queue;
    }),
    commitCurrentIndex: vi.fn(),
    commitCurrentTime: vi.fn(),
    commitDuration: vi.fn(),
    commitIsPlaying: vi.fn(),
    rememberActiveTrack: vi.fn(),
    setShuffleState: vi.fn(),
    setPlaySource: vi.fn((source: PlaySource | null) => {
      playSourceRef.current = source;
    }),
    endPlaySession: vi.fn(() => {
      revisionsAtSessionEnd.push(engine.revision);
    }),
  };
  const { result } = renderHook(() =>
    useNativeOwnedQueueAdoption({
      queueRef,
      queueReadinessRef: readiness,
      jamQueueLockedRef: jamLocked,
      unshuffledQueueRef,
      shuffleRef,
      ...calls,
    }),
  );
  return {
    adopt: result.current,
    queueRef,
    shuffleRef,
    unshuffledQueueRef,
    readiness,
    jamLocked,
    calls,
  };
}

let revisionsAtSessionEnd: string[] = [];

beforeEach(() => {
  vi.clearAllMocks();
  revisionsAtSessionEnd = [];
  engine.revision = "js:persisted";
  engine.currentQueueRevision.mockImplementation(() => engine.revision);
  engine.adoptNativeOwnedQueue.mockImplementation((revision: string) => {
    engine.revision = revision;
  });
  engine.getNativeOwnedQueueSnapshot.mockResolvedValue(carQueue);
});

describe("nativeQueueTrackToTrack", () => {
  it("builds Listen tracks with API artwork paths", () => {
    expect(nativeQueueTrackToTrack(carQueue.tracks[0]!)).toEqual({
      id: "g1",
      entityUid: "u1",
      title: "First",
      artist: "Band",
      album: "Record",
      albumCover: "/api/albums/by-entity/a1/cover?size=512",
      duration: 200,
    });
    expect(nativeQueueTrackToTrack({ id: "", entityUid: "u9" })).toMatchObject({
      id: "u9",
      title: "",
      artist: "",
      albumCover: undefined,
      duration: undefined,
    });
    expect(nativeArtworkPath("/api/albums/7/cover")).toBe(
      "/api/albums/7/cover",
    );
    expect(nativeArtworkPath("https://cdn.example/cover.jpg")).toBeUndefined();
    expect(nativeArtworkPath("not a url")).toBeUndefined();
  });
});

describe("useNativeOwnedQueueAdoption", () => {
  it("makes the car's queue the app's queue at native's cursor", async () => {
    const { adopt, queueRef, shuffleRef, unshuffledQueueRef, calls } = setup();

    let adopted = false;
    await act(async () => {
      adopted = await adopt();
    });

    expect(adopted).toBe(true);
    expect(engine.adoptNativeOwnedQueue).toHaveBeenCalledWith("native:car", 3);
    expect(queueRef.current.map((track) => track.entityUid)).toEqual([
      "u1",
      "u2",
    ]);
    expect(calls.commitCurrentIndex).toHaveBeenCalledWith(1);
    expect(calls.commitCurrentTime).toHaveBeenCalledWith(42);
    expect(calls.commitDuration).toHaveBeenCalledWith(180);
    expect(calls.commitIsPlaying).toHaveBeenCalledWith(true);
    expect(calls.rememberActiveTrack).toHaveBeenCalledWith(queueRef.current[1]);
    expect(calls.setPlaySource).toHaveBeenCalledWith(null);
    expect(calls.setShuffleState).toHaveBeenCalledWith(false);
    expect(shuffleRef.current).toBe(false);
    expect(unshuffledQueueRef.current).toBeNull();
    // The revision is adopted before the queue commits, so persistence
    // records the queue under it.
    expect(
      engine.adoptNativeOwnedQueue.mock.invocationCallOrder[0],
    ).toBeLessThan(calls.commitQueue.mock.invocationCallOrder[0]!);
  });

  it("ends JS's play while JS's revision is current, so JS reports it", async () => {
    const { adopt, calls } = setup();

    await act(async () => {
      await adopt();
    });

    expect(calls.endPlaySession).toHaveBeenCalledOnce();
    expect(revisionsAtSessionEnd).toEqual(["js:persisted"]);
    expect(calls.endPlaySession.mock.invocationCallOrder[0]).toBeLessThan(
      engine.adoptNativeOwnedQueue.mock.invocationCallOrder[0]!,
    );
  });

  it("keeps JS's play running when it does not adopt", async () => {
    engine.getNativeOwnedQueueSnapshot.mockResolvedValue(null);
    const { adopt, calls } = setup();

    await act(async () => {
      await adopt();
    });

    expect(calls.endPlaySession).not.toHaveBeenCalled();
  });

  it("leaves an already adopted queue to the appended-track sync", async () => {
    engine.revision = "native:car";
    const { adopt, calls } = setup();

    await expect(adopt()).resolves.toBe(false);
    expect(calls.commitQueue).not.toHaveBeenCalled();
  });

  it("adopts into an empty app even when a state read already took the revision", async () => {
    engine.revision = "";
    engine.getNativeOwnedQueueSnapshot.mockImplementation(async () => {
      engine.revision = "native:car";
      return carQueue;
    });
    const { adopt } = setup([]);

    await expect(adopt()).resolves.toBe(true);
  });

  it("does nothing without a native-owned queue", async () => {
    engine.getNativeOwnedQueueSnapshot.mockResolvedValue(null);
    const { adopt, calls } = setup();

    await expect(adopt()).resolves.toBe(false);
    expect(engine.adoptNativeOwnedQueue).not.toHaveBeenCalled();
    expect(calls.setPlaySource).not.toHaveBeenCalled();
  });

  it("yields to the listener, a queue being prepared and a Jam", async () => {
    const first = setup();
    engine.getNativeOwnedQueueSnapshot.mockImplementationOnce(async () => {
      first.queueRef.current = [{ id: "picked", title: "Picked", artist: "" }];
      return carQueue;
    });
    await expect(first.adopt()).resolves.toBe(false);

    const loadingRevision = setup();
    engine.getNativeOwnedQueueSnapshot.mockImplementationOnce(async () => {
      engine.revision = "js:new";
      return carQueue;
    });
    await expect(loadingRevision.adopt()).resolves.toBe(false);
    engine.revision = "js:persisted";

    const preparing = setup();
    preparing.readiness.current = { ready: false, generation: 1 };
    await expect(preparing.adopt()).resolves.toBe(false);

    const jam = setup();
    jam.jamLocked.current = true;
    await expect(jam.adopt()).resolves.toBe(false);

    expect(engine.adoptNativeOwnedQueue).not.toHaveBeenCalled();
  });

  it("asks native once while an adoption is in flight", async () => {
    let answer: (value: NativeOwnedQueueSnapshot) => void = () => {};
    engine.getNativeOwnedQueueSnapshot.mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    const { adopt } = setup();

    const one = adopt();
    const two = adopt();
    answer(carQueue);

    await expect(one).resolves.toBe(true);
    await expect(two).resolves.toBe(true);
    expect(engine.getNativeOwnedQueueSnapshot).toHaveBeenCalledTimes(1);
  });
});
