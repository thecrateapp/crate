import type { DemoTransition } from "../demo";

// One frame of the hero, computed from the demo's own data: the curves are
// interpolated at the play time, and each deck's waveform is an 8 s window
// of its solo peaks centred on its play position. tS wraps at durationS so
// the transition loops.

export interface HeroWave {
  /// The deck's play position on the demo's clock, in seconds.
  center: number;
  /// 8 s of peaks at the demo's 100 Hz rate, silent outside the render.
  peaks: Float32Array;
}

export interface HeroFrame {
  tS: number;
  progress: number;
  gainOut: number;
  gainIn: number;
  lowOut: number;
  lowIn: number;
  xfader: number;
  phase: "before" | "overlap" | "after";
  bassHandedOff: boolean;
  waveOut: HeroWave;
  waveIn: HeroWave;
}

const WINDOW_SECONDS = 8;

function clamp01(value: number): number {
  return Math.min(1, Math.max(0, value));
}

function sampleAt(curve: number[], rateHz: number, tS: number): number {
  if (curve.length === 0) return 0;
  const position = Math.max(0, tS * rateHz);
  const a = Math.min(curve.length - 1, Math.floor(position));
  const b = Math.min(curve.length - 1, a + 1);
  const value = curve[a] + (position - a) * (curve[b] - curve[a]);
  return clamp01(value);
}

function waveAt(peaks: number[], rateHz: number, tS: number): HeroWave {
  const windowBins = Math.round(WINDOW_SECONDS * rateHz);
  const firstBin = Math.round((tS - WINDOW_SECONDS / 2) * rateHz);
  const window = new Float32Array(windowBins);
  for (let i = 0; i < windowBins; ++i) {
    const bin = firstBin + i;
    window[i] = bin >= 0 && bin < peaks.length ? peaks[bin] : 0;
  }
  return { center: tS, peaks: window };
}

export function frameAt(demo: DemoTransition, tS: number): HeroFrame {
  const t = ((tS % demo.durationS) + demo.durationS) % demo.durationS;
  const { curves, plan, waveform } = demo;
  return {
    tS: t,
    progress: clamp01(t / demo.durationS),
    gainOut: sampleAt(curves.gainOut, curves.rateHz, t),
    gainIn: sampleAt(curves.gainIn, curves.rateHz, t),
    lowOut: sampleAt(curves.lowOut, curves.rateHz, t),
    lowIn: sampleAt(curves.lowIn, curves.rateHz, t),
    xfader: sampleAt(curves.xfader, curves.rateHz, t),
    phase: t < plan.startS ? "before" : t < plan.endS ? "overlap" : "after",
    bassHandedOff: plan.bassHandoffS !== null && t >= plan.bassHandoffS,
    waveOut: waveAt(waveform.out, waveform.rateHz, t),
    waveIn: waveAt(waveform.in, waveform.rateHz, t),
  };
}
