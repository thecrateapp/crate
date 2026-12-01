import { describe, expect, it } from "vitest";

import type { DemoTransition } from "../demo";
import { frameAt } from "./frame";

// A 10 s demo: 300 curve samples at 30 Hz and 1000 waveform bins at 100 Hz.
// The transition runs from 2 s to 6 s, with the bass handoff at 4 s.
function makeDemo(): DemoTransition {
  const curve = (value: number) => new Array(300).fill(value);
  return {
    schema: "decks-demo/1",
    id: "fixture-a-b",
    mode: "beatmatch",
    durationS: 10,
    outgoing: { title: "A", artist: "Artist A", bpm: 120, camelot: "8A" },
    incoming: { title: "B", artist: "Artist B", bpm: 122, camelot: "8B" },
    plan: { startS: 2, endS: 6, entryS: 2, bassHandoffS: 4 },
    curves: {
      rateHz: 30,
      gainOut: curve(0.8),
      gainIn: curve(0.2),
      lowOut: curve(1),
      lowIn: curve(1),
      xfader: curve(0.5),
    },
    waveform: {
      rateHz: 100,
      out: Array.from({ length: 1000 }, (_, i) => i / 1000),
      in: Array.from({ length: 1000 }, (_, i) => (999 - i) / 1000),
    },
    title: "A into B",
    credits: "Artist A / Artist B",
    audio: { webm: "/media/demos/fixture-a-b.webm", m4a: "/media/demos/fixture-a-b.m4a" },
  };
}

describe("frameAt", () => {
  it("turns the phase to overlap at the plan's start", () => {
    const demo = makeDemo();
    expect(frameAt(demo, 1.99).phase).toBe("before");
    expect(frameAt(demo, 2).phase).toBe("overlap");
    expect(frameAt(demo, 4).phase).toBe("overlap");
    expect(frameAt(demo, 6).phase).toBe("after");
    expect(frameAt(demo, 8).phase).toBe("after");
  });

  it("flips bassHandedOff at the handoff, and never without one", () => {
    const demo = makeDemo();
    expect(frameAt(demo, 3.99).bassHandedOff).toBe(false);
    expect(frameAt(demo, 4).bassHandedOff).toBe(true);
    expect(frameAt(demo, 8).bassHandedOff).toBe(true);

    demo.plan.bassHandoffS = null;
    expect(frameAt(demo, 4).bassHandedOff).toBe(false);
    expect(frameAt(demo, 9).bassHandedOff).toBe(false);
  });

  it("interpolates halfway between curve samples as the mean", () => {
    const demo = makeDemo();
    demo.curves.gainOut[100] = 0.2;
    demo.curves.gainOut[101] = 0.4;
    demo.curves.xfader[100] = 0.1;
    demo.curves.xfader[101] = 0.3;
    // Sample 100 sits at 100/30 s, sample 101 at 101/30 s
    const frame = frameAt(demo, 100.5 / 30);
    expect(frame.gainOut).toBeCloseTo(0.3, 6);
    expect(frame.xfader).toBeCloseTo(0.2, 6);
    expect(frame.gainIn).toBeCloseTo(0.2, 6);
  });

  it("reads the curve exactly on a sample", () => {
    const demo = makeDemo();
    demo.curves.gainOut[100] = 0.35;
    expect(frameAt(demo, 100 / 30).gainOut).toBeCloseTo(0.35, 6);
  });

  it("wraps tS at the demo's duration for the loop", () => {
    const demo = makeDemo();
    const at1 = frameAt(demo, 1);
    const at11 = frameAt(demo, 11);
    expect(at11.tS).toBeCloseTo(1, 6);
    expect(at11.progress).toBeCloseTo(at1.progress, 6);
    expect(at11.phase).toBe(at1.phase);
    expect(at11.gainOut).toBeCloseTo(at1.gainOut, 6);
    expect(at11.bassHandedOff).toBe(at1.bassHandedOff);
    expect(Array.from(at11.waveOut.peaks)).toEqual(Array.from(at1.waveOut.peaks));
    expect(at11.waveOut.center).toBeCloseTo(at1.waveOut.center, 6);
  });

  it("keeps gains in 0..1, also past the last sample", () => {
    const demo = makeDemo();
    for (const tS of [0, 2.5, 5, 9.999, 10, 123.456]) {
      const frame = frameAt(demo, tS);
      for (const value of [frame.gainOut, frame.gainIn, frame.lowOut, frame.lowIn]) {
        expect(value).toBeGreaterThanOrEqual(0);
        expect(value).toBeLessThanOrEqual(1);
      }
      expect(frame.progress).toBeGreaterThanOrEqual(0);
      expect(frame.progress).toBeLessThanOrEqual(1);
    }
  });

  it("windows 8 s of waveform centred on the play position", () => {
    const demo = makeDemo();
    const frame = frameAt(demo, 5);
    // 8 s at 100 Hz, centred on 5 s: bins 100 to 899
    expect(frame.waveOut.peaks).toHaveLength(800);
    expect(frame.waveIn.peaks).toHaveLength(800);
    expect(frame.waveOut.center).toBeCloseTo(5, 6);
    expect(frame.waveOut.peaks[0]).toBeCloseTo(0.1, 3);
    expect(frame.waveOut.peaks[400]).toBeCloseTo(0.5, 3);
    expect(frame.waveOut.peaks[799]).toBeCloseTo(0.899, 3);
    expect(frame.waveIn.peaks[400]).toBeCloseTo(0.499, 3);
  });

  it("pads the window with silence before the render starts", () => {
    const demo = makeDemo();
    const frame = frameAt(demo, 1);
    // The window starts at -3 s: 300 silent bins, then bin 0 of the demo
    expect(frame.waveOut.center).toBeCloseTo(1, 6);
    expect(frame.waveOut.peaks[299]).toBe(0);
    expect(frame.waveOut.peaks[300]).toBeCloseTo(0, 6);
    expect(frame.waveOut.peaks[301]).toBeCloseTo(0.001, 3);
    expect(frame.waveOut.peaks[399]).toBeCloseTo(0.099, 3);
  });

  it("pads the window with silence after the render ends", () => {
    const demo = makeDemo();
    const frame = frameAt(demo, 9.5);
    // The window covers 5.5 s to 13.5 s: the demo's bins end at 10 s
    expect(frame.waveOut.peaks[449]).toBeCloseTo(0.999, 3);
    expect(frame.waveOut.peaks[450]).toBe(0);
    expect(frame.waveOut.peaks[799]).toBe(0);
  });
});
