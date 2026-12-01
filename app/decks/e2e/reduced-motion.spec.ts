import { expect, test } from "@playwright/test";

import { drawnFrames, stubDemoAudio } from "./demo";

test.use({ reducedMotion: "reduce" });

test("reduced motion draws a single still frame, with no rAF loop", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await page.goto("/");
  await expect.poll(() => drawnFrames(page)).toBe(1);
  await page.waitForTimeout(400);
  expect(await drawnFrames(page)).toBe(1);
});
