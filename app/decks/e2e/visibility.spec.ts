import { expect, test } from "@playwright/test";

import { drawnFrames, openListen, stubDemoAudio } from "./demo";

test("hiding the tab pauses the audio and stops the render loop", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await openListen(page);
  await page.getByRole("button", { name: "Listen to the transition" }).click();
  const audio = page.locator("#listen audio");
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

test("coming back after a while resumes the animation", async ({ page }) => {
  await stubDemoAudio(page);
  await openListen(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(5);
  const hidden = (value: boolean) =>
    page.evaluate((isHidden) => {
      Object.defineProperty(document, "hidden", { get: () => isHidden, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    }, value);
  await hidden(true);
  // Longer than the frame-rate guard's window
  await page.waitForTimeout(2500);
  await hidden(false);
  await page.waitForTimeout(300);
  const back = await drawnFrames(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(back + 20);
});

test("scrolling it out of view pauses the audio and stops the loop", async ({ page }) => {
  await stubDemoAudio(page);
  await openListen(page);
  await page.getByRole("button", { name: "Listen to the transition" }).click();
  const audio = page.locator("#listen audio");
  await expect.poll(() => audio.evaluate((element: HTMLAudioElement) => element.paused)).toBe(false);
  await page.evaluate(() => scrollTo(0, 0));
  await expect.poll(() => audio.evaluate((element: HTMLAudioElement) => element.paused)).toBe(true);
  await page.waitForTimeout(300);
  const stopped = await drawnFrames(page);
  await page.waitForTimeout(400);
  expect(await drawnFrames(page)).toBe(stopped);
});
