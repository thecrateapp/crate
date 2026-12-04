import { expect, test } from "@playwright/test";

import { drawnFrames, openListen, stubDemoAudio } from "./demo";

test("without the demo audio the canvas animates and Listen is disabled with a note", async ({
  page,
}) => {
  await stubDemoAudio(page, false);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await openListen(page);
  await expect(
    page.getByRole("button", { name: "Listen to the transition" }),
  ).toBeDisabled();
  await expect(page.locator(".hero-note")).toBeVisible();
  const before = await drawnFrames(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(before + 10);
  expect(errors).toEqual([]);
});

test("audio that has not loaded yet still offers Listen", async ({ page }) => {
  // As on iOS, where nothing loads before a tap: the request never answers
  await page.route("**/media/demos/**", () => {});
  await openListen(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(5);
  await expect(page.getByRole("button", { name: "Listen to the transition" })).toBeEnabled();
  await expect(page.locator(".hero-note")).toBeHidden();
});

test("a transition that cannot be loaded leaves the current one", async ({ page }) => {
  await stubDemoAudio(page);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await openListen(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(5);
  await page.route("**/demos/*.json", (route) => route.fulfill({ status: 503, body: "<h1>down</h1>" }));
  const buttons = page.locator("#listen [data-demo]");
  await buttons.nth(1).click();
  await expect(page.locator(".hero-note")).toHaveText("That transition could not be loaded.");
  await expect(buttons.nth(0)).toHaveAttribute("aria-pressed", "true");
  const before = await drawnFrames(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(before + 10);
  expect(errors).toEqual([]);
});
