import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useNativePlaybackReconciliation } from "./use-native-playback-reconciliation";
import type { EnginePositionEvent, EngineState } from "@/lib/playback-engine";

vi.mock("@/lib/native-playback-engine", () => ({
  nativePlaybackEngine: { isCurrentQueueRevision: () => true },
  isNativeOwnedQueueRevision: (revision?: string | null) =>
    typeof revision === "string" && revision.startsWith("native:"),
}));

const A = { id: "a", title: "A", artist: "Band" };
const B = { id: "b", title: "B", artist: "Band" };
let sequence = 0;

function params() {
  return {
    clearNativeBufferingRecovery: vi.fn(),
    clearNativeBufferingWatchdog: vi.fn(),
    commitCurrentIndex: vi.fn(),
    commitCurrentTime: vi.fn(),
    commitDuration: vi.fn(),
    commitIsBuffering: vi.fn(),
    commitIsPlaying: vi.fn(),
    currentIndexRef: { current: 0 },
    currentTrackRef: { current: A },
    ensureTrackerSession: vi.fn(),
    playSourceRef: { current: null },
    queueRef: { current: [A, B] },
    recordProgress: vi.fn(),
    rememberActiveTrack: vi.fn(),
    repeatRef: { current: "off" as "off" | "one" | "all" },
    rotateTrackerSession: vi.fn(),
    scheduleNativeBufferingWatchdog: vi.fn(),
  };
}

function trackChange(
  index: number,
  reason: string,
): EnginePositionEvent & { reason: string } {
  sequence += 1;
  return {
    revision: "queue-a",
    nativeSequence: sequence,
    index,
    positionMs: 0,
    durationMs: 200_000,
    isPlaying: true,
    reason,
  };
}

function render(options = params()) {
  const { result } = renderHook(() => useNativePlaybackReconciliation(options));
  return { options, result };
}

describe("native play sessions", () => {
  it("replays a frozen session as plays without projecting old events to now", () => {
    const { options, result } = render();
    sequence += 1;
    const checkpoint = {
      revision: "queue-a",
      nativeSequence: sequence,
      // An hour ago: projecting it would clamp the position to the track end.
      nativeTimeMs: Date.now() - 3_600_000,
      index: 0,
      positionMs: 65_000,
      durationMs: 200_000,
      isPlaying: true,
      checkpointMs: 5000,
    };

    act(() =>
      result.current.applyReplayedNativeEvent(
        "playEventCheckpoint",
        checkpoint,
      ),
    );
    act(() =>
      result.current.applyReplayedNativeEvent("trackChanged", {
        ...trackChange(1, "auto"),
        nativeTimeMs: Date.now() - 3_500_000,
      }),
    );

    expect(options.ensureTrackerSession).toHaveBeenCalledWith(A, null);
    expect(options.recordProgress).toHaveBeenCalledWith(65, 6.5);
    expect(options.commitCurrentTime).toHaveBeenCalledWith(65);
    expect(options.rotateTrackerSession).toHaveBeenCalledWith(
      "completed",
      A,
      B,
      null,
    );
    expect(options.commitCurrentIndex).toHaveBeenCalledWith(1);
    expect(options.commitCurrentTime).toHaveBeenLastCalledWith(0);
  });

  it("ignores replayed events of a native-owned queue (native reports them)", () => {
    const { options, result } = render();
    sequence += 1;

    act(() =>
      result.current.applyReplayedNativeEvent("playEventCheckpoint", {
        revision: "native:car",
        nativeSequence: sequence,
        index: 0,
        positionMs: 65_000,
        durationMs: 200_000,
        isPlaying: true,
      }),
    );
    act(() =>
      result.current.applyReplayedNativeEvent("trackChanged", {
        ...trackChange(1, "auto"),
        revision: "native:car",
      }),
    );

    expect(options.ensureTrackerSession).not.toHaveBeenCalled();
    expect(options.recordProgress).not.toHaveBeenCalled();
    expect(options.rotateTrackerSession).not.toHaveBeenCalled();
    expect(options.commitCurrentIndex).not.toHaveBeenCalled();
  });

  it("does not open a replay session for a track JS is not on", () => {
    const { options, result } = render();
    sequence += 1;

    act(() =>
      result.current.applyReplayedNativeEvent("playEventCheckpoint", {
        revision: "queue-a",
        nativeSequence: sequence,
        index: 1,
        positionMs: 10_000,
        durationMs: 200_000,
        isPlaying: true,
      }),
    );

    expect(options.ensureTrackerSession).not.toHaveBeenCalled();
  });

  it("ends the outgoing play when native replaces the item without JS", () => {
    const { options, result } = render();

    act(() =>
      result.current.applyNativeTrackChange(trackChange(1, "playlist")),
    );

    expect(options.rotateTrackerSession).toHaveBeenCalledWith(
      "completed",
      A,
      B,
      null,
    );
    expect(options.ensureTrackerSession).toHaveBeenCalledWith(B, null);
  });

  it("ends the play native moved past when the next track is not in the JS queue yet", () => {
    const { options, result } = render();
    options.currentIndexRef.current = 1;

    act(() => result.current.applyNativeTrackChange(trackChange(2, "auto")));

    expect(options.rotateTrackerSession).toHaveBeenCalledWith(
      "completed",
      B,
      undefined,
      null,
    );
    expect(options.commitCurrentIndex).not.toHaveBeenCalled();
  });

  it("closes each repetition of a repeated track as its own play", () => {
    const { options, result } = render();

    act(() => result.current.applyNativeTrackChange(trackChange(0, "repeat")));

    expect(options.rotateTrackerSession).toHaveBeenCalledWith(
      "completed",
      A,
      A,
      null,
    );
  });

  it("follows an index change reported only by a state snapshot", () => {
    const { options, result } = render();
    sequence += 1;
    const state: EngineState = {
      revision: "queue-a",
      nativeSequence: sequence,
      playbackState: "playing",
      isPlaying: true,
      index: 1,
      positionMs: 4000,
      durationMs: 200_000,
      queueSize: 2,
      crossfadeMs: 0,
      eqEnabled: false,
    };

    act(() => result.current.applyNativeState(state));

    expect(options.rotateTrackerSession).toHaveBeenCalledWith(
      "completed",
      A,
      B,
      null,
    );
  });

  it("counts the position native observed for drained checkpoints", () => {
    const { options, result } = render();
    sequence += 1;

    act(() =>
      result.current.applyNativePosition({
        revision: "queue-a",
        nativeSequence: sequence,
        nativeTimeMs: Date.now() - 600_000,
        index: 0,
        positionMs: 45_800,
        durationMs: 200_000,
        isPlaying: true,
        checkpointMs: 5000,
      }),
    );

    expect(options.recordProgress).toHaveBeenCalledWith(45.8, 6.5);
  });
});
