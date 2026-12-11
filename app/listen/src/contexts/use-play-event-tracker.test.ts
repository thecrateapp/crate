import { renderHook, act } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Mock the retry queue so we can assert what would be posted without
// hitting the network layer.
vi.mock("@/lib/play-event-queue", () => ({
  postWithRetry: vi.fn(() => Promise.resolve()),
}));

import { postWithRetry } from "@/lib/play-event-queue";
import { usePlayEventTracker } from "./use-play-event-tracker";
import type { Track, PlaySource } from "./player-types";

const mockPost = vi.mocked(postWithRetry);

const TRACK_A: Track = { id: "a", title: "A", artist: "X", libraryTrackId: 1 };
const TRACK_B: Track = { id: "b", title: "B", artist: "Y", libraryTrackId: 2 };
const SRC: PlaySource = { type: "album", name: "Test" };

function setup() {
  const snapshotRef = { current: { currentTime: 0, duration: 180 } };
  const getPlaybackSnapshot = () => snapshotRef.current;
  const { result } = renderHook(() => usePlayEventTracker(getPlaybackSnapshot));
  return { result, snapshotRef };
}

beforeEach(() => {
  mockPost.mockClear();
});

afterEach(() => {
  // Nothing to clean up; localStorage untouched.
});

describe("usePlayEventTracker — explicit lifecycle", () => {
  it("attributes saved-path playback to its path without a playlist context", () => {
    const { result } = setup();
    const source: PlaySource = {
      type: "path",
      id: 77,
      name: "Saved journey",
      href: "/paths/77",
    };
    act(() => result.current.startSession(TRACK_A, source));
    act(() => result.current.recordProgress(1));
    act(() => result.current.flushCurrentPlayEvent("completed", TRACK_A));

    expect(mockPost).toHaveBeenCalledOnce();
    expect(mockPost.mock.calls[0]![1]).toMatchObject({
      track_id: 1,
      play_source_type: "path",
      play_source_id: "77",
      play_source_name: "Saved journey",
      context_playlist_id: null,
    });
  });
  it("flushCurrentPlayEvent is a no-op before any startSession", () => {
    const { result } = setup();
    act(() => {
      result.current.flushCurrentPlayEvent("skipped");
    });
    expect(mockPost).not.toHaveBeenCalled();
  });

  it("startSession seeds a session from the playback snapshot", () => {
    const { result, snapshotRef } = setup();
    snapshotRef.current = { currentTime: 30, duration: 240 };

    act(() => {
      result.current.startSession(TRACK_A, SRC);
    });
    // Simulate 10s of playback as realistic small ticks (the delta
    // cap rejects jumps > 5s to prevent seeks from inflating stats).
    for (let t = 31; t <= 40; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }
    act(() => {
      result.current.flushCurrentPlayEvent("skipped");
    });

    expect(mockPost).toHaveBeenCalledTimes(1);
    const payload = mockPost.mock.calls[0]![1] as {
      client_event_id: string;
      played_seconds: number;
      track_duration_seconds: number;
      was_skipped: boolean;
    };
    expect(payload.client_event_id).toEqual(expect.any(String));
    expect(payload.client_event_id.length).toBeGreaterThan(0);
    expect(payload.played_seconds).toBeCloseTo(10, 5);
    expect(payload.track_duration_seconds).toBe(240);
    expect(payload.was_skipped).toBe(true);
  });

  it("startSession with same track only updates the source, preserves progress", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    for (let t = 1; t <= 5; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }

    const otherSource: PlaySource = { type: "playlist", name: "Mix", id: 99 };
    act(() => {
      result.current.startSession(TRACK_A, otherSource);
    });
    for (let t = 6; t <= 7; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }
    act(() => {
      result.current.flushCurrentPlayEvent("skipped");
    });

    const payload = mockPost.mock.calls[0]![1] as {
      played_seconds: number;
      play_source_name: string;
    };
    // 5s + 2s = 7s of progress.
    expect(payload.played_seconds).toBeCloseTo(7, 5);
    // Source was updated to the playlist.
    expect(payload.play_source_name).toBe("Mix");
  });

  it("startSession with a different track replaces the previous session without flushing", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    for (let t = 1; t <= 3; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }

    // Manual replace — the caller is expected to flush separately if
    // they care about the previous event.
    act(() => {
      result.current.startSession(TRACK_B, null);
    });
    for (let t = 1; t <= 2; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }
    act(() => {
      result.current.flushCurrentPlayEvent("skipped");
    });

    expect(mockPost).toHaveBeenCalledTimes(1);
    const payload = mockPost.mock.calls[0]![1] as {
      title: string;
      played_seconds: number;
    };
    expect(payload.title).toBe("B");
    expect(payload.played_seconds).toBeCloseTo(2, 5);
  });

  it("startSession(undefined) clears any active session", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    act(() => {
      result.current.startSession(undefined, null);
    });
    act(() => {
      result.current.flushCurrentPlayEvent("interrupted");
    });

    expect(mockPost).not.toHaveBeenCalled();
  });

  it("expectedTrack guard drops flush when session is for a different track", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    for (let t = 1; t <= 10; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }

    // Caller expected TRACK_B but the session is TRACK_A → drop.
    act(() => {
      result.current.flushCurrentPlayEvent("completed", TRACK_B);
    });

    expect(mockPost).not.toHaveBeenCalled();
    // Session is NOT cleared when expectedTrack mismatch — caller retains
    // the correct session so a subsequent correct flush still works.
    act(() => {
      result.current.flushCurrentPlayEvent("completed", TRACK_A);
    });
    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  it("rotateSession flushes the outgoing track and immediately tracks the incoming one", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, SRC);
    });
    for (let t = 1; t <= 5; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }

    act(() => {
      result.current.rotateSession("completed", TRACK_A, TRACK_B, SRC);
    });
    act(() => {
      result.current.recordProgress(1);
    });
    act(() => {
      result.current.recordProgress(2);
    });
    act(() => {
      result.current.flushCurrentPlayEvent("skipped", TRACK_B);
    });

    expect(mockPost).toHaveBeenCalledTimes(2);
    const firstPayload = mockPost.mock.calls[0]![1] as {
      title: string;
      played_seconds: number;
      was_completed: boolean;
    };
    const secondPayload = mockPost.mock.calls[1]![1] as {
      title: string;
      played_seconds: number;
      was_skipped: boolean;
    };
    expect(firstPayload.title).toBe("A");
    expect(firstPayload.played_seconds).toBeCloseTo(5, 5);
    expect(firstPayload.was_completed).toBe(true);
    expect(secondPayload.title).toBe("B");
    expect(secondPayload.played_seconds).toBeCloseTo(2, 5);
    expect(secondPayload.was_skipped).toBe(true);
  });

  it("completed flush is posted even with 0 listened seconds", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    // No recordProgress — zero listened seconds.
    act(() => {
      result.current.flushCurrentPlayEvent("completed");
    });

    expect(mockPost).toHaveBeenCalledTimes(1);
    const payload = mockPost.mock.calls[0]![1] as {
      was_completed: boolean;
      played_seconds: number;
    };
    expect(payload.was_completed).toBe(true);
    expect(payload.played_seconds).toBe(0);
  });

  it("posts the signed playback session selected by the resolver", () => {
    const { result } = setup();
    const remoteTrack: Track = {
      ...TRACK_A,
      origin: "remote",
      remote: {
        nodeUid: "node-b",
        nodeName: "Node B",
        remoteEntityUid: "remote-track-a",
        playbackSession: "signed-playback-session",
        availability: { catalog: true, stream: true, import: false },
      },
    };

    act(() => {
      result.current.startSession(remoteTrack, null);
      result.current.flushCurrentPlayEvent("completed", remoteTrack);
    });

    expect(mockPost).toHaveBeenCalledWith(
      "/api/me/play-events",
      expect.objectContaining({ playback_session: "signed-playback-session" }),
    );
  });

  it("does not send play events for offline-only tracks", () => {
    const { result } = setup();
    const offlineTrack: Track = { ...TRACK_A, offlineOnly: true };

    act(() => {
      result.current.startSession(offlineTrack, SRC);
      result.current.flushCurrentPlayEvent("completed", offlineTrack);
    });

    expect(mockPost).not.toHaveBeenCalled();
  });

  it("skipped flush with <2s listened is dropped", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    act(() => {
      result.current.recordProgress(1);
    });
    act(() => {
      result.current.flushCurrentPlayEvent("skipped");
    });

    expect(mockPost).not.toHaveBeenCalled();
  });

  it("recordProgress caps large forward jumps to prevent seek-inflation", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    act(() => {
      result.current.recordProgress(1);
    });
    // 20-second jump (e.g. a seek). Should be ignored — delta cap = 5s.
    act(() => {
      result.current.recordProgress(21);
    });
    act(() => {
      result.current.flushCurrentPlayEvent("completed");
    });

    const payload = mockPost.mock.calls[0]![1] as { played_seconds: number };
    // 1s of accumulated progress (0→1), then the 20s jump is rejected
    // because delta > cap. lastKnownTime moves but listenedSeconds doesn't grow.
    expect(payload.played_seconds).toBeCloseTo(1, 5);
  });

  it("recordProgress counts native checkpoint steps up to the given delta", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    for (const seconds of [0, 5.8, 11.4, 17.1]) {
      act(() => {
        result.current.recordProgress(seconds, 6.5);
      });
    }
    act(() => {
      result.current.flushCurrentPlayEvent("skipped");
    });

    const payload = mockPost.mock.calls[0]![1] as { played_seconds: number };
    expect(payload.played_seconds).toBeCloseTo(17.1, 5);
  });

  it("posts global catalog identity for remote/global tracks", () => {
    const { result } = setup();
    const track: Track = {
      id: "track-global-1",
      globalTrackUid: "track-global-1",
      globalAlbumUid: "album-global-1",
      title: "0151",
      artist: "High Vis",
      album: "Blending",
    };

    act(() => {
      result.current.startSession(track, null);
    });
    for (let t = 1; t <= 3; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }
    act(() => {
      result.current.flushCurrentPlayEvent("completed");
    });

    const payload = mockPost.mock.calls[0]![1] as {
      global_track_uid?: string;
      track_id?: number | null;
      track_entity_uid?: string | null;
    };
    expect(payload.global_track_uid).toBe("track-global-1");
    expect(payload.track_id).toBeNull();
    expect(payload.track_entity_uid).toBeNull();
  });
});

describe("ensureSession", () => {
  it("starts a session when none is active", () => {
    const { result } = setup();
    act(() => {
      result.current.ensureSession(TRACK_A, null);
    });
    for (let t = 1; t <= 3; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }
    act(() => {
      result.current.flushCurrentPlayEvent("completed");
    });

    expect(mockPost).toHaveBeenCalledTimes(1);
  });

  it("does not replace an active session of a different track", () => {
    const { result } = setup();
    act(() => {
      result.current.startSession(TRACK_A, null);
    });
    for (let t = 1; t <= 5; t++) {
      act(() => {
        result.current.recordProgress(t);
      });
    }

    // ensureSession with a different track should be a no-op.
    act(() => {
      result.current.ensureSession(TRACK_B, null);
    });
    act(() => {
      result.current.flushCurrentPlayEvent("completed");
    });

    const payload = mockPost.mock.calls[0]![1] as { title: string };
    expect(payload.title).toBe("A");
  });

  it("is a no-op when called with undefined track and no session", () => {
    const { result } = setup();
    act(() => {
      result.current.ensureSession(undefined, null);
    });
    act(() => {
      result.current.flushCurrentPlayEvent("completed");
    });
    expect(mockPost).not.toHaveBeenCalled();
  });
});

describe("usePlayEventTracker — native-owned queues (Android Auto D4)", () => {
  function setupNative() {
    const nativeOwned = { current: true };
    const snapshotRef = { current: { currentTime: 0, duration: 180 } };
    const isReportedNatively = () => nativeOwned.current;
    const { result } = renderHook(() =>
      usePlayEventTracker(() => snapshotRef.current, isReportedNatively),
    );
    return { result, nativeOwned };
  }

  function listen(
    result: ReturnType<typeof setupNative>["result"],
    seconds: number,
  ) {
    for (let t = 1; t <= seconds; t++) {
      act(() => result.current.recordProgress(t));
    }
  }

  it("does not report plays of a queue native owns, adopted or not", () => {
    const { result } = setupNative();
    act(() => result.current.startSession(TRACK_A, null));
    listen(result, 30);
    act(() =>
      result.current.rotateSession("completed", TRACK_A, TRACK_B, null),
    );
    listen(result, 10);
    act(() => result.current.flushCurrentPlayEvent("skipped", TRACK_B));

    expect(mockPost).not.toHaveBeenCalled();
  });

  it("reports again once JS's own queue is current when the play ends", () => {
    const { result, nativeOwned } = setupNative();
    // The car track ends while its revision is native: native reports it.
    act(() => result.current.startSession(TRACK_A, null));
    listen(result, 30);
    act(() => result.current.flushCurrentPlayEvent("interrupted"));
    // JS starts its queue before the native load assigns the JS revision.
    act(() => result.current.startSession(TRACK_B, SRC));
    nativeOwned.current = false;
    listen(result, 10);
    act(() => result.current.flushCurrentPlayEvent("skipped", TRACK_B));

    expect(mockPost).toHaveBeenCalledOnce();
    expect(mockPost.mock.calls[0]![1]).toMatchObject({
      title: "B",
      was_skipped: true,
    });
  });
});

describe("usePlayEventTracker — Cast", () => {
  function setupCast(nativeOwned = false) {
    const casting = { current: false };
    const snapshotRef = { current: { currentTime: 0, duration: 180 } };
    const { result } = renderHook(() =>
      usePlayEventTracker(
        () => snapshotRef.current,
        () => nativeOwned,
        () => casting.current,
      ),
    );
    return { result, casting, snapshotRef };
  }

  function listen(
    result: ReturnType<typeof setupCast>["result"],
    from: number,
    to: number,
  ) {
    for (let t = from; t <= to; t++) {
      act(() => result.current.recordProgress(t));
    }
  }

  it("ends the local play when a Cast session starts", () => {
    const { result, casting } = setupCast();
    act(() => result.current.startSession(TRACK_A, SRC));
    listen(result, 1, 40);
    casting.current = true;
    act(() => result.current.syncCastPlayback());

    expect(mockPost).toHaveBeenCalledOnce();
    expect(mockPost.mock.calls[0]![1]).toMatchObject({
      title: "A",
      played_seconds: 40,
      was_completed: false,
      was_skipped: false,
    });
  });

  it("hands over on the next step when the session change came late", () => {
    const { result, casting } = setupCast();
    act(() => result.current.startSession(TRACK_A, SRC));
    listen(result, 1, 20);
    casting.current = true;
    // A last local tick after the receiver took over.
    act(() => result.current.recordProgress(21));

    expect(mockPost).toHaveBeenCalledOnce();
    expect(mockPost.mock.calls[0]![1]).toMatchObject({ played_seconds: 20 });
  });

  it("never posts what the receiver plays, completed or skipped", () => {
    const { result, casting } = setupCast();
    casting.current = true;
    act(() => result.current.startSession(TRACK_A, SRC));
    listen(result, 1, 30);
    act(() => result.current.rotateSession("completed", TRACK_A, TRACK_B, SRC));
    act(() => result.current.flushCurrentPlayEvent("completed", TRACK_B));
    act(() => result.current.ensureSession(TRACK_A, SRC));
    act(() => result.current.flushCurrentPlayEvent("skipped", TRACK_A));

    expect(mockPost).not.toHaveBeenCalled();
  });

  it("opens a fresh local play once the Cast session ends", () => {
    const { result, casting, snapshotRef } = setupCast();
    casting.current = true;
    act(() => result.current.startSession(TRACK_A, SRC));
    listen(result, 1, 30);
    casting.current = false;
    act(() => result.current.syncCastPlayback());
    expect(mockPost).not.toHaveBeenCalled();

    // Local playback resumes the receiver's track where it was.
    snapshotRef.current = { currentTime: 95, duration: 180 };
    act(() => result.current.ensureSession(TRACK_B, SRC));
    listen(result, 96, 105);
    act(() => result.current.flushCurrentPlayEvent("skipped", TRACK_B));

    expect(mockPost).toHaveBeenCalledOnce();
    expect(mockPost.mock.calls[0]![1]).toMatchObject({
      title: "B",
      played_seconds: 10,
      was_skipped: true,
    });
  });

  it("leaves a native-owned local play to native at the handoff", () => {
    const { result, casting } = setupCast(true);
    act(() => result.current.startSession(TRACK_A, null));
    listen(result, 1, 40);
    casting.current = true;
    act(() => result.current.syncCastPlayback());

    expect(mockPost).not.toHaveBeenCalled();
  });
});
