import { expect, test, type Page } from "@playwright/test";

import { drawnFrames, openListen, stubDemoAudio } from "./demo";

const audio = (page: Page) => page.locator("#listen audio");
const paused = (page: Page) => audio(page).evaluate((element: HTMLAudioElement) => element.paused);

test("the transition starts silent and Listen plays it", async ({ page }) => {
  await stubDemoAudio(page);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await openListen(page);
  expect(await paused(page)).toBe(true);
  const listen = page.getByRole("button", { name: "Listen to the transition" });
  await expect(listen).toBeEnabled();
  await listen.click();
  await expect.poll(() => paused(page)).toBe(false);
  await expect
    .poll(() => audio(page).evaluate((element: HTMLAudioElement) => element.currentTime))
    .toBeGreaterThan(0);
  expect(errors).toEqual([]);
});

// The pairs picked by ear from the renders, the cleanest first
test("the selector offers the three chosen transitions and switches", async ({ page }) => {
  await stubDemoAudio(page);
  await openListen(page);
  const labels = await page
    .locator("#listen [data-demo]")
    .evaluateAll((buttons) => buttons.map((b) => b.getAttribute("aria-label")));
  expect(labels).toEqual([
    "Caribou into Front 242",
    "SDH Semiotics Department of Heteronyms into Sister Machine Gun",
    "Om Unit into Turnstile",
  ]);
  const other = page.getByRole("button", { name: "Om Unit into Turnstile" });
  await other.click();
  await expect(page.locator("#listen .hero-title")).toHaveText("Corridor 2013 → Blackout");
  await expect(other).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#listen .hero-credits")).toContainText("Turnstile");
  await expect.poll(() => audio(page).evaluate((element: HTMLAudioElement) => element.src)).toContain("02d7186a");
});

test("the frame shows the waveforms and the plan, not the whole window", async ({ page }) => {
  await openListen(page);
  const hero = page.locator("#listen .decks-hero");
  await expect(hero.locator("[data-wave]").first()).toBeVisible();
  await expect(hero.locator("[data-wave] canvas").first()).toBeAttached();
  await expect(hero.locator(".plan-stage canvas").first()).toBeAttached();
  await expect(hero.locator(".decks")).toBeHidden();
});

for (const leave of ["Escape", "Close"] as const) {
  test(`the whole window opens over the page and ${leave} returns`, async ({ page }) => {
    await openListen(page);
    const expand = page.locator("#listen [data-expand]");
    await expand.scrollIntoViewIfNeeded();
    const before = await page.evaluate(() => scrollY);
    await expand.click();
    const hero = page.locator("#listen .decks-hero");
    await expect(hero.locator(".deck")).toHaveCount(2);
    await expect(hero.locator(".decks")).toBeVisible();
    await expect(hero.locator(".deck-title h3").first()).toHaveText("Volume");
    await expect(page.locator("html")).toHaveCSS("overflow", "hidden");
    const box = await hero.boundingBox();
    expect(box).toMatchObject({ x: 0, y: 0 });
    expect(box!.width).toBe(page.viewportSize()!.width);
    expect(box!.height).toBe(page.viewportSize()!.height);
    const close = page.locator("#listen [data-close]");
    await expect(close).toBeFocused();
    if (leave === "Escape") await page.keyboard.press("Escape");
    else await close.click();
    await expect(hero.locator(".decks")).toBeHidden();
    await expect(page.locator("html")).not.toHaveCSS("overflow", "hidden");
    await expect.poll(() => page.evaluate(() => scrollY)).toBe(before);
    await expect(expand).toBeFocused();
  });
}

test("the captions light up as the transition passes", async ({ page }) => {
  // The page's clock is stepped by hand: on a loaded machine the frame-rate
  // guard would rightly settle on a still frame
  await page.clock.install({ time: 0 });
  await page.clock.pauseAt(1000);
  await openListen(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(0);
  const lit = () => page.locator("#listen [data-step].is-on").evaluateAll((all) => all.map((e) => e.getAttribute("data-step"))[0] ?? "");
  const seen = new Set<string>();
  // The silent loop starts seven seconds before the mix
  for (let second = 0; second < 40; ++second) {
    await page.clock.runFor(1000);
    seen.add(await lit());
  }
  expect([...seen]).toEqual(expect.arrayContaining(["", "entry", "bass", "exit"]));
});

// Every claim has to be what the code and the measures show
test("the captions claim no more than was measured", async ({ page }) => {
  await page.goto("/");
  const captions = page.locator("#listen .captions");
  await expect(captions).toContainText("tempo matched");
  await expect(captions).toContainText("moves gradually");
  await expect(captions).not.toContainText("a few seconds");
  await expect(captions).not.toContainText("on the beat");
  await expect(captions).not.toContainText("at once");
});
