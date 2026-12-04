// The hero's clock. Silent, the animation loops around the transition on the
// frame's clock; once the visitor asks to hear it, the picture follows the
// audio, so what is shown is what sounds. Media elements report their
// position in coarse steps (40 ms in Firefox), so with sound the picture
// still runs on the frame's clock and is steered towards the audio.

export type HeroSource = "webm" | "m4a";

/// Opus in WebM everywhere but Safari, which gets AAC in M4A.
export function pickSource(canPlay: (mime: string) => string): HeroSource {
  return canPlay("audio/webm; codecs=opus") ? "webm" : "m4a";
}

export interface HeroLoop {
  /// The silent loop, and where the transition starts in it.
  fromS: number;
  toS: number;
  mixStartS: number;
}

export interface HeroPlayer {
  /// Starts the sound where the picture is, or at the loop's start if the
  /// transition is already under way. Rejects if the browser refuses.
  play(): Promise<void>;
  pause(): void;
  readonly playing: boolean;
  /// The demo's time to draw for the frame at `stampMs` (performance time).
  time(stampMs?: number): number;
  /// True once the audio can play; false when it failed (a missing file).
  ready: Promise<boolean>;
}

/// A step further from the audio than this is a seek, a loop or a stall.
const RESYNC_S = 0.15;
/// The share of the difference taken back at each new audio position.
const STEER = 0.05;
/// Sound that starts later than this before the mix would miss its entry.
const LEAD_S = 2;

export function createPlayer(
  audio: HTMLAudioElement,
  loop: HeroLoop,
  now: () => number = () => performance.now(),
): HeroPlayer {
  audio.loop = true;
  const spanS = loop.toS - loop.fromS;
  let anchorMs = now();
  let offsetS = 0;
  let playing = false;
  // The audio clock: its first position, the last one seen and its distance
  // to the frame clock once the output runs
  let first = 0;
  let seen = 0;
  let ahead: number | null = null;

  const silentTime = (stampMs: number) =>
    loop.fromS + ((offsetS + Math.max(0, stampMs - anchorMs) / 1000) % spanS);

  const soundTime = (stampMs: number) => {
    const at = audio.currentTime;
    const wallS = stampMs / 1000;
    if (ahead === null) {
      if (at === first) return at; // the output has not started yet
      ahead = at - wallS;
    }
    const error = at - (wallS + ahead);
    if (Math.abs(error) > RESYNC_S) ahead = at - wallS;
    else if (at !== seen) ahead += error * STEER;
    seen = at;
    return wallS + ahead;
  };

  return {
    get playing() {
      return playing;
    },
    play() {
      const at = silentTime(now());
      audio.currentTime = at < loop.mixStartS - LEAD_S ? at : loop.fromS;
      first = seen = audio.currentTime;
      ahead = null;
      playing = true;
      return audio.play().catch((error) => {
        playing = false;
        throw error;
      });
    },
    pause() {
      if (!playing) return;
      const at = audio.currentTime;
      audio.pause();
      playing = false;
      offsetS = Math.min(spanS, Math.max(0, at - loop.fromS));
      anchorMs = now();
    },
    time(stampMs: number = now()) {
      return playing ? soundTime(stampMs) : silentTime(stampMs);
    },
    ready: new Promise((resolve) => {
      audio.addEventListener("canplay", () => resolve(true), { once: true });
      audio.addEventListener("error", () => resolve(false), { once: true });
    }),
  };
}
