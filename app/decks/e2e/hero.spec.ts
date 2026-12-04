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

// The pairs picked by ear from the renders, the cleanest first
test("the selector offers the three chosen transitions", async ({ page }) => {
  await page.goto("/");
  const labels = await page
    .locator("#hero [data-demo]")
    .evaluateAll((buttons) => buttons.map((b) => b.getAttribute("aria-label")));
  expect(labels).toEqual([
    "Caribou into Front 242",
    "SDH Semiotics Department of Heteronyms into Sister Machine Gun",
    "Om Unit into Turnstile",
  ]);
});

test("the selector switches the transition and its title", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await page.goto("/");
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(0);
  const other = page.getByRole("button", { name: "Om Unit into Turnstile" });
  await other.click();
  await expect(page.locator(".hero-title")).toHaveText("Corridor 2013 → Blackout");
  await expect(other).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".hero-credits")).toContainText("Turnstile");
  await expect
    .poll(() =>
      page
        .locator(".hero-audio")
        .evaluate((element: HTMLAudioElement) => element.src),
    )
    .toContain("02d7186a");
  await expect(
    page.getByRole("button", { name: "Caribou into Front 242" }),
  ).toHaveAttribute("aria-pressed", "false");
});

// The window the visitor sees is Decks': both decks, the mixer and the plan
test("the hero shows both decks, their waveforms and the Smart Mix plan", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(5);
  const hero = page.locator(".decks-hero");
  await expect(hero.locator(".deck")).toHaveCount(2);
  await expect(hero.locator(".xfader")).toBeVisible();
  await expect(hero.locator("[data-wave] canvas").first()).toBeAttached();
  await expect(hero.locator(".plan-stage canvas").first()).toBeAttached();
  await expect(hero.locator(".deck-title h3").first()).toHaveText("Volume");
  // nothing is written over the window at first
  await expect(page.locator(".nav")).toBeHidden();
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
