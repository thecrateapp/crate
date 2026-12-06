import { renderHook, act } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/play-event-queue", () => ({
  postWithRetry: vi.fn(() => Promise.resolve()),
}));

import { runExitFlushers } from "@/lib/exit-flush";
import { postWithRetry } from "@/lib/play-event-queue";
import { usePlayEventTracker } from "./use-play-event-tracker";
import type { PlaySource, Track } from "./player-types";

const mockPost = vi.mocked(postWithRetry);

const TRACK: Track = { id: "a", title: "A", artist: "X", libraryTrackId: 1 };
const SRC: PlaySource = { type: "album", name: "Test" };

function setup() {
  const getPlaybackSnapshot = () => ({ currentTime: 0, duration: 180 });
  return renderHook(() => usePlayEventTracker(getPlaybackSnapshot));
}

function listen(result: ReturnType<typeof setup>["result"], seconds: number) {
  act(() => result.current.startSession(TRACK, SRC));
  for (let t = 1; t <= seconds; t++) {
    act(() => result.current.recordProgress(t));
  }
}

beforeEach(() => {
  mockPost.mockClear();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("usePlayEventTracker — exit flush", () => {
  it("posts the open play as interrupted when the app is quitting", async () => {
    const { result } = setup();
    listen(result, 10);

    await runExitFlushers(1000);

    expect(mockPost).toHaveBeenCalledOnce();
    expect(mockPost.mock.calls[0]![1]).toMatchObject({
      track_id: 1,
      played_seconds: 10,
      was_completed: false,
      was_skipped: false,
    });
  });

  it("waits for the POST before the exit flush resolves", async () => {
    let finishPost: () => void = () => {};
    mockPost.mockReturnValueOnce(
      new Promise<void>((resolve) => {
        finishPost = resolve;
      }),
    );
    const { result } = setup();
    listen(result, 10);

    let flushed = false;
    const flushing = runExitFlushers(5000).then(() => {
      flushed = true;
    });
    await Promise.resolve();
    expect(flushed).toBe(false);

    finishPost();
    await flushing;
    expect(flushed).toBe(true);
  });

  it("posts nothing when no play is open", async () => {
    setup();

    await runExitFlushers(1000);

    expect(mockPost).not.toHaveBeenCalled();
  });

  it("does not post the same play twice if the exit flush runs again", async () => {
    const { result } = setup();
    listen(result, 10);

    await runExitFlushers(1000);
    await runExitFlushers(1000);

    expect(mockPost).toHaveBeenCalledOnce();
  });

  it("stops flushing once the hook unmounts", async () => {
    const { result, unmount } = setup();
    listen(result, 10);
    unmount();

    await runExitFlushers(1000);

    expect(mockPost).not.toHaveBeenCalled();
  });
});

describe("usePlayEventTracker — payload timestamps", () => {
  it("never sends ended_at before started_at when the clock steps back", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T10:00:00.000Z"));
    const { result } = setup();
    listen(result, 5);

    vi.setSystemTime(new Date("2026-12-06T09:58:00.000Z"));
    act(() => result.current.flushCurrentPlayEvent("completed", TRACK));

    const payload = mockPost.mock.calls[0]![1] as {
      started_at: string;
      ended_at: string;
    };
    expect(payload.started_at).toBe("2026-12-06T10:00:00.000Z");
    expect(payload.ended_at).toBe(payload.started_at);
  });

  it("sends the real end time when the clock moves forward", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T10:00:00.000Z"));
    const { result } = setup();
    listen(result, 5);

    vi.setSystemTime(new Date("2026-12-06T10:03:00.000Z"));
    act(() => result.current.flushCurrentPlayEvent("completed", TRACK));

    expect(mockPost.mock.calls[0]![1]).toMatchObject({
      ended_at: "2026-12-06T10:03:00.000Z",
    });
  });
});
