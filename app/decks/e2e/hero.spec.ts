import { expect, test } from "@playwright/test";

import { drawnFrames, stubDemoAudio } from "./demo";

test("the hero starts silent and Listen plays the transition", async ({
  page,
}) => {
  await stubDemoAudio(page);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  const audio = page.locator(".hero-audio");
  expect(
    await audio.evaluate((element: HTMLAudioElement) => element.paused),
  ).toBe(true);
  const listen = page.getByRole("button", { name: "Listen to the transition" });
  await expect(listen).toBeEnabled();
  const before = await drawnFrames(page);
  await listen.click();
  await expect
    .poll(() => audio.evaluate((element: HTMLAudioElement) => element.paused))
    .toBe(false);
  await expect
    .poll(() =>
      audio.evaluate((element: HTMLAudioElement) => element.currentTime),
    )
    .toBeGreaterThan(0);
  // the picture was already moving before Listen, and keeps moving
  expect(before).toBeGreaterThan(0);
  expect(await drawnFrames(page)).toBeGreaterThan(before);
  expect(errors).toEqual([]);
});

test("the selector switches the transition and its title", async ({ page }) => {
  await stubDemoAudio(page);
  await page.goto("/");
  const button = page.locator('[data-demo="fixture-handoff"]');
  await button.click();
  await expect(page.locator(".hero-title")).toHaveText(
    "Fixture C into Fixture D",
  );
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await expect
    .poll(() =>
      page
        .locator(".hero-audio")
        .evaluate((element: HTMLAudioElement) => element.src),
    )
    .toContain("fixture-handoff");
  await expect(page.locator('[data-demo="fixture-blend"]')).toHaveAttribute(
    "aria-pressed",
    "false",
  );
});

test("the copy appears on scroll and is in the HTML from the start", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await page.goto("/");
  const copy = page.locator(".hero-copy");
  await expect(copy).toContainText(
    "Smart Mix plans the transition, Decks plays it.",
  );
  await expect(copy).toContainText("Needs a Crate server");
  await expect(copy).not.toHaveClass(/is-in/);
  await expect(copy).toHaveCSS("opacity", "0");
  await page.evaluate(() => window.scrollTo(0, window.innerHeight * 0.5));
  await expect(copy).toHaveClass(/is-in/);
  await expect(copy).toHaveCSS("opacity", "1");
});
