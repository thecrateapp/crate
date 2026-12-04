import { describe, expect, it } from "vitest";

import { estimateGrid } from "./grid";

// 100 Hz peaks with an onset on every beat of a 120 BPM grid that starts
// 0.13 s in
function peaks(seconds: number, periodS: number, offsetS: number): number[] {
  const values = new Array<number>(seconds * 100).fill(0.1);
  for (let t = offsetS; t < seconds; t += periodS) {
    const at = Math.round(t * 100);
    for (let k = 0; k < 6 && at + k < values.length; k++) values[at + k] = 0.9 - k * 0.1;
  }
  return values;
}

describe("estimateGrid", () => {
  it("finds the beats of the overlap, with the downbeat nearest the mix start", () => {
    const grid = estimateGrid(peaks(40, 0.5, 0.13), 100, 120, 20, 30);
    expect(grid.periodS).toBeCloseTo(0.5, 9);
    expect(grid.downbeatS).toBeGreaterThan(19.5);
    expect(grid.downbeatS).toBeLessThan(20.5);
    const off = ((grid.downbeatS - 0.13) % 0.5 + 0.5) % 0.5;
    expect(Math.min(off, 0.5 - off)).toBeLessThan(0.03);
  });
});
