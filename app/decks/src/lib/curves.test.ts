import { describe, expect, it } from "vitest";
import { bassCutDb, djBlend, equalPower, swapProgress } from "./curves";

// The same points as the C++ of crate::curves at the pinned commit
describe("Smart Mix curves", () => {
  it("crossfades at equal power", () => {
    const half = equalPower(0.5);
    expect(half.outgoing).toBeCloseTo(Math.SQRT1_2, 9);
    expect(half.outgoing ** 2 + half.incoming ** 2).toBeCloseTo(1, 9);
    expect(equalPower(1).outgoing).toBe(0);
  });

  it("eases the long blend to the middle and holds it", () => {
    expect(djBlend(0)).toBe(0);
    expect(djBlend(0.15)).toBeCloseTo(0.25, 9);
    expect(djBlend(0.3)).toBeCloseTo(0.5, 9);
    expect(djBlend(0.69)).toBe(0.5);
    expect(djBlend(1)).toBe(1);
  });

  it("swaps the basses over an eighth of the transition", () => {
    expect(swapProgress(0.4375, 0.5)).toBeCloseTo(0, 9);
    expect(swapProgress(0.5, 0.5)).toBeCloseTo(0.5, 9);
    expect(swapProgress(0.5625, 0.5)).toBeCloseTo(1, 9);
    expect(bassCutDb("incoming", 0, 0.5)).toBe(-24);
    expect(bassCutDb("outgoing", 1, 0.5)).toBe(-24);
    expect(bassCutDb("incoming", 1, 0.5)).toBeCloseTo(0, 9);
  });
});
