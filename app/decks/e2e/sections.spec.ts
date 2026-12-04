import { readdirSync, readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const demos = new URL("../src/data/demos/", import.meta.url);
const credits = readdirSync(demos)
  .filter((file) => file.endsWith(".json"))
  .flatMap((file) => JSON.parse(readFileSync(new URL(file, demos), "utf8")).credits.split(", "));

test("engineering: four pages, and where to look things up", async ({ page }) => {
  await page.goto("/");
  const features = page.locator("#features");
  const cards = features.locator("[data-feature]");
  await expect(cards).toHaveCount(4);
  expect(await cards.evaluateAll((links) => links.map((l) => l.getAttribute("href")))).toEqual([
    "/smart-mix",
    "/library",
    "/stems",
    "/living-with-a-fork",
  ]);
  await expect(features.locator("img")).toHaveCount(0);
  for (const href of ["/transitions", "/controllers", "/releases", "https://docs.cratemusic.app/decks"]) {
    await expect(features.locator(`a[href="${href}"]`)).toHaveCount(1);
  }
});

test("built on Mixxx: both repositories and the licence", async ({ page }) => {
  await page.goto("/");
  const mixxx = page.locator("#mixxx");
  await expect(mixxx).toContainText("fork of Mixxx");
  await expect(mixxx).toContainText("GPL");
  await expect(mixxx.locator('a[href="https://github.com/thecrateapp/crate-decks"]')).toHaveCount(1);
  await expect(mixxx.locator('a[href="https://mixxx.org"]')).toHaveCount(1);
});

test("powered by Crate: links, the install command and the versions", async ({ page }) => {
  await page.goto("/");
  const crate = page.locator("#crate");
  await expect(crate.locator('a[href="https://cratemusic.app"]')).toHaveCount(1);
  await expect(crate.locator('a[href="https://cratemusic.app/install"]')).toHaveCount(1);
  await expect(crate).toContainText("curl -fsSL https://cratemusic.app/install.sh | bash");
  await expect(crate).toContainText("3.4.0");
  await expect(crate).toContainText("3.5.0");
});

test("the footer credits Mixxx, the icons, the fonts and the demo artists", async ({ page }) => {
  await page.goto("/");
  const footer = page.locator("#footer");
  for (const text of ["Mixxx", "Solar", "CC BY 4.0", "SIL Open Font License", ...credits]) {
    await expect(footer).toContainText(text);
  }
  expect(credits.length).toBeGreaterThan(2);
});
