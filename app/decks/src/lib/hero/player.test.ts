import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DemoTransition } from "../demo";
import { createPlayer, pickSource } from "./player";

function demo(durationS = 46): DemoTransition {
  return { durationS } as DemoTransition;
}

// A minimal stand-in for the audio element: jsdom cannot play media.
interface FakeAudio {
  currentTime: number;
  paused: boolean;
  loop: boolean;
  src: string;
  play(): Promise<void>;
  pause(): void;
  addEventListener(): void;
}

function fakeAudio(): FakeAudio & HTMLAudioElement {
  const audio: FakeAudio = {
    currentTime: 0,
    paused: true,
    loop: false,
    src: "",
    play: () => {
      audio.paused = false;
      return Promise.resolve();
    },
    pause: () => {
      audio.paused = true;
    },
    addEventListener: () => {},
  };
  return audio as unknown as FakeAudio & HTMLAudioElement;
}

describe("pickSource", () => {
  it("prefers Opus in WebM where it plays (Chrome)", () => {
    expect(
      pickSource((mime) => (mime.includes("opus") ? "probably" : "")),
    ).toBe("webm");
    expect(pickSource((mime) => (mime.includes("opus") ? "maybe" : ""))).toBe(
      "webm",
    );
  });

  it("falls back to AAC in M4A on Safari", () => {
    expect(pickSource((mime) => (mime === "audio/mp4" ? "maybe" : ""))).toBe(
      "m4a",
    );
    expect(pickSource(() => "")).toBe("m4a");
  });
});

describe("createPlayer", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["performance"] });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("follows the audio's currentTime while playing", () => {
    const audio = fakeAudio();
    const player = createPlayer(audio, demo());
    audio.paused = false;
    audio.currentTime = 12.3;
    expect(player.time()).toBeCloseTo(12.3, 6);
    audio.currentTime = 20;
    expect(player.time()).toBeCloseTo(20, 6);
  });

  it("loops on the wall clock while paused", () => {
    const player = createPlayer(fakeAudio(), demo(2));
    expect(player.time()).toBeCloseTo(0, 6);
    vi.advanceTimersByTime(1500);
    expect(player.time()).toBeCloseTo(1.5, 6);
    vi.advanceTimersByTime(1000);
    expect(player.time()).toBeCloseTo(0.5, 6);
  });

  it("continues from the audio's time when paused, without a jump", () => {
    const audio = fakeAudio();
    const player = createPlayer(audio, demo());
    audio.paused = false;
    audio.currentTime = 12.3;
    player.pause();
    expect(audio.paused).toBe(true);
    expect(player.time()).toBeCloseTo(12.3, 6);
    vi.advanceTimersByTime(1000);
    expect(player.time()).toBeCloseTo(13.3, 6);
  });

  it("starts the audio in sync with the silent picture", () => {
    const audio = fakeAudio();
    const player = createPlayer(audio, demo());
    vi.advanceTimersByTime(5000);
    player.play();
    expect(audio.currentTime).toBeCloseTo(5, 6);
    expect(audio.paused).toBe(false);
    expect(audio.loop).toBe(true);
    audio.currentTime = 5.2;
    expect(player.time()).toBeCloseTo(5.2, 6);
  });
});
