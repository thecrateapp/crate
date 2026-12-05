// Watches the render loop's frame timestamps and degrades the hero to its
// still image when the frame rate stays under the threshold for a whole
// window. One late frame never trips it; once degraded it stays degraded.

export interface PerfGuardOptions {
  thresholdFps: number;
  windowMs: number;
  onDegrade: () => void;
}

export function perfGuard({
  thresholdFps,
  windowMs,
  onDegrade,
}: PerfGuardOptions) {
  let windowStart = -1;
  let frames = 0;
  let degraded = false;
  return {
    /// Call when the loop starts again: the time it was stopped is not slowness.
    reset() {
      windowStart = -1;
      frames = 0;
    },
    frame(timestamp: number) {
      if (degraded) return;
      if (windowStart < 0) windowStart = timestamp;
      frames += 1;
      const span = timestamp - windowStart;
      if (span >= windowMs) {
        if ((frames * 1000) / span < thresholdFps) {
          degraded = true;
          onDegrade();
        }
        windowStart = timestamp;
        frames = 0;
      }
    },
  };
}
