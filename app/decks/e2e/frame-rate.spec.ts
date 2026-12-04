import { expect, test } from "@playwright/test";

import { openListen, stubDemoAudio } from "./demo";

// The design's acceptance criterion: the hero's animation must be smooth on
// an ordinary laptop. 1280x800, 10 s of the running loop, measured on the
// page's own frame cadence (the hero draws on requestAnimationFrame).
test("the hero animates at 50 fps or better, with no long stalls", async ({
  page,
}) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1280, height: 800 });
  await stubDemoAudio(page);
  await openListen(page);
  await expect
    .poll(async () =>
      page
        .locator("#listen")
        .evaluate((hero: HTMLElement) => Number(hero.dataset.frames)),
    )
    .toBeGreaterThan(10);

  const stats = await page.evaluate(
    () =>
      new Promise<{ averageFps: number; maxGapMs: number }>((resolve) => {
        let start = -1;
        let last = -1;
        let frames = 0;
        let maxGapMs = 0;
        const tick = (timestamp: number) => {
          if (start < 0) start = timestamp;
          if (last >= 0) maxGapMs = Math.max(maxGapMs, timestamp - last);
          last = timestamp;
          frames += 1;
          if (timestamp - start >= 10_000) {
            resolve({
              averageFps: (frames * 1000) / (timestamp - start),
              maxGapMs,
            });
          } else {
            requestAnimationFrame(tick);
          }
        };
        requestAnimationFrame(tick);
      }),
  );
  expect(stats.averageFps).toBeGreaterThanOrEqual(50);
  expect(stats.maxGapMs).toBeLessThanOrEqual(100);
});
