import { expect, test } from "@playwright/test";

import { openListen, stubDemoAudio } from "./demo";

test.use({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true });

test("a phone shows the whole page without scrolling sideways", async ({ page }) => {
  await stubDemoAudio(page);
  await page.goto("/");
  const widths = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    body: document.body.scrollWidth,
  }));
  expect(widths.scroll).toBeLessThanOrEqual(375);
  expect(widths.body).toBeLessThanOrEqual(375);
});

test("a tap on the selector switches the transition", async ({ page }) => {
  await stubDemoAudio(page);
  await openListen(page);
  const buttons = page.locator("#listen [data-demo]");
  await expect(buttons).toHaveCount(3);
  await buttons.nth(1).tap();
  await expect(buttons.nth(1)).toHaveAttribute("aria-pressed", "true");
  await expect(buttons.nth(0)).toHaveAttribute("aria-pressed", "false");
});
