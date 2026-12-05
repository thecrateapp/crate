import { describe, expect, it } from "vitest";

import type { DemoTransition } from "../demo";
import { prepareMix, stateAt } from "./mix";

// 40 s: the mix runs from 20 s to 30 s, 120 BPM into 61 BPM (double time)
function demo(): DemoTransition {
  const seconds = 40;
  const curve = (value: (t: number) => number) =>
    Array.from({ length: seconds * 30 }, (_, i) => value(i / 30));
  const wave = new Array<number>(seconds * 100).fill(0.5);
  const rms = new Array<number>(seconds * 100).fill(0.2);
  return {
    durationS: seconds,
    outgoing: { title: "A", artist: "One", bpm: 120, camelot: "8A" },
    incoming: { title: "B", artist: "Two", bpm: 61, camelot: "9A" },
    plan: { startS: 20, endS: 30, entryS: 20, bassHandoffS: 25 },
    grid: { periodS: 0.5, downbeatS: 20 },
    curves: {
      rateHz: 30,
      gainOut: curve((t) => (t < 20 ? 0.8 : 0.4)),
      gainIn: curve((t) => (t < 20 ? 0 : t < 30 ? 0.5 : 1)),
      lowOut: curve((t) => (t < 25 ? 1 : 0)),
      lowIn: curve((t) => (t < 25 ? 0 : 1)),
      xfader: curve((t) => Math.min(1, Math.max(0, (t - 20) / 10))),
    },
    waveform: { rateHz: 100, out: wave, in: wave, outRms: rms, inRms: rms },
  } as unknown as DemoTransition;
}

describe("prepareMix", () => {
  it("loops around the transition and matches the incoming tempo", () => {
    const mix = prepareMix(demo());
    expect(mix.loop).toEqual({ fromS: 13, toS: 39, mixStartS: 20 });
    expect(mix.matchedBpm).toBe(60);
    expect(mix.pitchPct).toBeCloseTo((60 / 61 - 1) * 100, 6);
    expect(mix.bars).toBeCloseTo(5, 6);
  });
});

describe("stateAt", () => {
  const mix = prepareMix(demo());

  it("waits for the mix: the incoming deck cued, its knobs at rest", () => {
    const state = stateAt(mix, 15);
    expect(state.a.deck).toEqual({ big: "−0:05", label: "To mix", lane: 2 / 7, tail: "0:05" });
    expect(state.b.deck).toEqual({ big: "0:00", label: "Cued", lane: 0, tail: "waiting" });
    expect(state.a.playing).toBe(true);
    expect(state.b.playing).toBe(false);
    expect(state.b.meter).toBe(0);
    expect(state.b.gainKnob).toBe(0.5);
    expect(state.xfader).toBe(0);
  });

  it("mixes: both play, the knobs follow the curves, the basses swap", () => {
    const state = stateAt(mix, 22.5);
    expect(state.a.deck).toMatchObject({ label: "Mix left", big: "0:08", lane: 0.25 });
    expect(state.b.deck).toMatchObject({ label: "Entering", big: "0:02", tail: "mixing" });
    // 0.4 of a resting 0.8: -6 dB on a 24 dB knob
    expect(state.a.gainKnob).toBeCloseTo(0.5 + (20 * Math.log10(0.5)) / 24, 6);
    expect(state.a.lowKnob).toBe(0.5);
    expect(state.b.lowKnob).toBe(0);
    expect(state.xfader).toBeCloseTo(0.25, 3);
    expect(state.a.meter).toBeGreaterThan(0);
    expect(state.main).toBeGreaterThan(0);
  });

  it("has handed over after the mix", () => {
    const state = stateAt(mix, 35);
    expect(state.a.deck).toMatchObject({ label: "Mixed out", big: "0:00", lane: 1 });
    expect(state.b.deck).toMatchObject({ label: "Playing", tail: "now leading" });
    expect(state.a.playing).toBe(false);
    expect(state.a.meter).toBe(0);
  });

  it("counts beats from the downbeat, and from the entry on the incoming deck", () => {
    const state = stateAt(mix, 22.75);
    expect(state.a.phrase).toEqual({ beat: 5, bar: 2, beatInBar: 2 });
    expect(state.b.phrase).toEqual({ beat: 5, bar: 2, beatInBar: 2 });
    expect(stateAt(mix, 15).b.phrase).toEqual({ beat: 0, bar: 1, beatInBar: 1 });
    expect(state.pulse).toBeCloseTo(0.5, 6);
  });
});
