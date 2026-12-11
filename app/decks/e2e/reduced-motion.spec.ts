import { expect, test } from "@playwright/test";

import { drawnFrames, openListen, stubDemoAudio } from "./demo";

test.use({ reducedMotion: "reduce" });

test("reduced motion draws a still frame, with no rAF loop", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await openListen(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(0);
  await page.waitForTimeout(600);
  const drawn = await drawnFrames(page);
  await page.waitForTimeout(600);
  expect(await drawnFrames(page)).toBe(drawn);
  expect(drawn).toBeLessThan(5);
});
