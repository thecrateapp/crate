import { describe, expect, it } from "vitest";

import { createPlayer, pickSource } from "./player";

// A minimal stand-in for the audio element: jsdom cannot play media.
interface FakeAudio {
  currentTime: number;
  paused: boolean;
  loop: boolean;
  src: string;
  play(): Promise<void>;
  pause(): void;
  addEventListener(type: string, listener: () => void): void;
  emit(type: string): void;
}

function fakeAudio(): FakeAudio & HTMLAudioElement {
  const listeners = new Map<string, () => void>();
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
    addEventListener: (type, listener) => void listeners.set(type, listener),
    emit: (type) => listeners.get(type)?.(),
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

// The silent loop around a transition that starts at 20 s
const loop = { fromS: 13, toS: 39, mixStartS: 20 };

describe("createPlayer", () => {
  it("loops silently around the transition on the frame's clock", () => {
    const player = createPlayer(fakeAudio(), loop, () => 1000);
    expect(player.time(1000)).toBeCloseTo(13, 6);
    expect(player.time(6000)).toBeCloseTo(18, 6);
    expect(player.time(1000 + 27_000)).toBeCloseTo(14, 6);
  });

  it("starts the sound where the picture is, or at the loop's start past the mix", () => {
    let nowMs = 0;
    const audio = fakeAudio();
    const player = createPlayer(audio, loop, () => nowMs);
    nowMs = 3000;
    void player.play();
    expect(audio.currentTime).toBeCloseTo(16, 6);
    player.pause();
    nowMs += 14_000;
    void player.play();
    expect(audio.currentTime).toBeCloseTo(13, 6);
  });

  // Firefox reports a media element's position in 40 ms steps
  it("moves evenly between the audio's coarse positions", () => {
    let nowMs = 0;
    const audio = fakeAudio();
    const player = createPlayer(audio, loop, () => nowMs);
    void player.play();
    const startedAt = audio.currentTime;
    expect(player.time(0)).toBe(startedAt);
    const times: number[] = [];
    for (nowMs = 11; nowMs <= 2000; nowMs += 11) {
      audio.currentTime = startedAt + Math.floor(nowMs / 40) * 0.04;
      times.push(player.time(nowMs));
    }
    const steps = times.slice(20).map((t, i) => t - times[19 + i]);
    expect(Math.min(...steps)).toBeGreaterThan(0.008);
    expect(Math.max(...steps)).toBeLessThan(0.014);
    expect(Math.abs(times[times.length - 1] - audio.currentTime)).toBeLessThan(0.05);
  });

  it("follows a seek or the audio looping at once", () => {
    let nowMs = 0;
    const audio = fakeAudio();
    const player = createPlayer(audio, loop, () => nowMs);
    void player.play();
    audio.currentTime += 0.1;
    player.time((nowMs = 100));
    audio.currentTime = 2;
    expect(player.time((nowMs = 111))).toBeCloseTo(2, 2);
  });

  it("goes on silently from where the sound stopped", () => {
    let nowMs = 0;
    const audio = fakeAudio();
    const player = createPlayer(audio, loop, () => nowMs);
    void player.play();
    audio.currentTime = 25;
    player.pause();
    expect(audio.paused).toBe(true);
    expect(player.time(nowMs)).toBeCloseTo(25, 6);
    expect(player.time(nowMs + 1000)).toBeCloseTo(26, 6);
  });

  // iOS loads nothing before a tap: only a failure may withdraw the sound
  it("says when the audio failed, and nothing while it has not loaded", async () => {
    const audio = fakeAudio();
    const player = createPlayer(audio, loop, () => 0);
    let failed = false;
    void player.failed.then(() => (failed = true));
    audio.emit("canplay");
    await Promise.resolve();
    expect(failed).toBe(false);
    audio.emit("error");
    await Promise.resolve();
    expect(failed).toBe(true);
  });
});
