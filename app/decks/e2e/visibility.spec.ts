import { expect, test } from "@playwright/test";

import { drawnFrames, stubDemoAudio } from "./demo";

test("hiding the tab pauses the audio and stops the render loop", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Listen to the transition" }).click();
  const audio = page.locator(".hero-audio");
  await expect
    .poll(() => audio.evaluate((element: HTMLAudioElement) => element.paused))
    .toBe(false);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(5);

  // Playwright cannot really background a tab; the document's hidden state
  // is faked the way the hero reads it
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      get: () => true,
      configurable: true,
    });
    Object.defineProperty(document, "visibilityState", {
      get: () => "hidden",
      configurable: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });

  await expect
    .poll(() => audio.evaluate((element: HTMLAudioElement) => element.paused))
    .toBe(true);
  const stopped = await drawnFrames(page);
  await page.waitForTimeout(400);
  expect(await drawnFrames(page)).toBe(stopped);
});
