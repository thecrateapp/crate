import { expect, test, type Page } from "@playwright/test";

import { drawnFrames, openListen, stubDemoAudio } from "./demo";

const expand = (page: Page) => page.locator("#listen [data-expand]");
const keepsDrawing = async (page: Page) => {
  const before = await drawnFrames(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(before + 15);
};
const focusInside = (page: Page) =>
  page.evaluate(() => !!document.activeElement?.closest("#listen .demo-frame"));

test("the whole window animates wherever the page behind it is", async ({ page }) => {
  await stubDemoAudio(page);
  await openListen(page);
  await expand(page).click();
  await page.getByRole("button", { name: "Listen to the transition" }).click();
  await page.evaluate(() => scrollTo(0, 0));
  await page.waitForTimeout(400);
  await keepsDrawing(page);
  expect(await page.locator("#listen audio").evaluate((a: HTMLAudioElement) => a.paused)).toBe(false);
});

test("on a phone, opened with the frame barely in view, it animates", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await stubDemoAudio(page);
  await openListen(page);
  await expand(page).evaluate((button) => button.scrollIntoView({ block: "start" }));
  await page.waitForTimeout(400);
  await expand(page).click();
  await page.getByRole("button", { name: "Listen to the transition" }).click();
  await keepsDrawing(page);
});

test("closing after the phone turned comes back to the button", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await stubDemoAudio(page);
  await openListen(page);
  await expand(page).evaluate((button) => button.scrollIntoView({ block: "center" }));
  await page.waitForTimeout(400);
  await expand(page).click();
  await page.setViewportSize({ width: 812, height: 375 });
  await page.waitForTimeout(400);
  await page.keyboard.press("Escape");
  await expect(expand(page)).toBeFocused();
  await expect(expand(page)).toBeInViewport();
});

test("the whole window is a dialog that keeps the keyboard", async ({ page }) => {
  await stubDemoAudio(page);
  await openListen(page);
  await expand(page).click();
  const dialog = page.getByRole("dialog", { name: "Decks' whole window" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAttribute("aria-modal", "true");
  for (let i = 0; i < 12; ++i) {
    await page.keyboard.press("Tab");
    // Past the last control the browser's own bar takes the focus: never the page
    const outside = await page.evaluate(
      () => document.activeElement !== document.body && !document.activeElement?.closest("#listen .demo-frame"),
    );
    expect(outside).toBe(false);
  }
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Decks' whole window" })).toHaveCount(0);
  expect(await page.locator("[inert]").count()).toBe(0);
});

for (const mode of ["frame", "whole window"] as const) {
  test(`switching the transition in the ${mode} keeps the focus`, async ({ page }) => {
    await stubDemoAudio(page);
    await openListen(page);
    if (mode === "whole window") await expand(page).click();
    const other = page.getByRole("button", { name: "Om Unit into Turnstile" });
    await other.focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("#listen .hero-title")).toHaveText("Corridor 2013 → Blackout");
    await expect(other).toBeFocused();
    expect(await focusInside(page)).toBe(true);
  });
}

test("Close is tall enough for a finger", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await openListen(page);
  await expand(page).click();
  expect((await page.locator("#listen [data-close]").boundingBox())!.height).toBeGreaterThanOrEqual(44);
});
