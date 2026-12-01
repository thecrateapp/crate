import type { DemoTransition } from "../demo";

// The hero's clock. Silent, the animation loops on the wall clock; once the
// visitor asks to hear the transition, the audio's own clock drives the
// picture, so what is shown is what sounds. Listen starts the audio where
// the silent picture already is.

export type HeroSource = "webm" | "m4a";

/// Opus in WebM everywhere but Safari, which gets AAC in M4A.
export function pickSource(canPlay: (mime: string) => string): HeroSource {
  return canPlay("audio/webm; codecs=opus") ? "webm" : "m4a";
}

export interface HeroPlayer {
  play(): void;
  pause(): void;
  time(): number;
  /// True once the audio can play; false when it failed (a missing file).
  ready: Promise<boolean>;
}

export function createPlayer(
  audio: HTMLAudioElement,
  demo: DemoTransition,
): HeroPlayer {
  audio.loop = true;
  let anchorMs = performance.now();
  let offsetS = 0;
  const wallTime = () =>
    (offsetS + (performance.now() - anchorMs) / 1000) % demo.durationS;
  return {
    play() {
      audio.currentTime = wallTime();
      void audio.play();
    },
    pause() {
      if (!audio.paused) {
        offsetS = audio.currentTime;
        anchorMs = performance.now();
        audio.pause();
      }
    },
    time() {
      return audio.paused ? wallTime() : audio.currentTime;
    },
    ready: new Promise((resolve) => {
      audio.addEventListener("canplay", () => resolve(true), { once: true });
      audio.addEventListener("error", () => resolve(false), { once: true });
    }),
  };
}
