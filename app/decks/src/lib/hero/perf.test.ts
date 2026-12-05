import { describe, expect, it, vi } from "vitest";

import { perfGuard } from "./perf";

function feed(
  guard: { frame(timestamp: number): void },
  fps: number,
  fromMs: number,
  toMs: number,
) {
  const step = 1000 / fps;
  for (let t = fromMs; t <= toMs; t += step) {
    guard.frame(t);
  }
}

describe("perfGuard", () => {
  it("degrades once when the frame rate stays under the threshold", () => {
    const onDegrade = vi.fn();
    const guard = perfGuard({ thresholdFps: 50, windowMs: 2000, onDegrade });
    feed(guard, 40, 0, 2000);
    expect(onDegrade).toHaveBeenCalledTimes(1);
    feed(guard, 40, 2025, 8000);
    expect(onDegrade).toHaveBeenCalledTimes(1);
  });

  it("never degrades at 60 fps", () => {
    const onDegrade = vi.fn();
    const guard = perfGuard({ thresholdFps: 50, windowMs: 2000, onDegrade });
    feed(guard, 60, 0, 10000);
    expect(onDegrade).not.toHaveBeenCalled();
  });

  it("does not degrade a healthy loop over one late frame", () => {
    const onDegrade = vi.fn();
    const guard = perfGuard({ thresholdFps: 50, windowMs: 2000, onDegrade });
    feed(guard, 60, 0, 2000);
    guard.frame(2100);
    expect(onDegrade).not.toHaveBeenCalled();
  });

  // The loop stops while the tab is hidden or the hero scrolled away
  it("starts a new window after the loop was stopped", () => {
    const onDegrade = vi.fn();
    const guard = perfGuard({ thresholdFps: 50, windowMs: 2000, onDegrade });
    feed(guard, 60, 0, 1000);
    guard.reset();
    feed(guard, 60, 9000, 14000);
    expect(onDegrade).not.toHaveBeenCalled();
  });
});
