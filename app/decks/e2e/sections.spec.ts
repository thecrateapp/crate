import { readdirSync, readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const demos = new URL("../src/data/demos/", import.meta.url);
const credits = readdirSync(demos)
  .filter((file) => file.endsWith(".json"))
  .flatMap((file) => JSON.parse(readFileSync(new URL(file, demos), "utf8")).credits.split(", "));

test("what it is: three pillars and the real captures", async ({ page }) => {
  await page.goto("/");
  const what = page.locator("#what");
  await expect(what.getByRole("heading", { level: 3 })).toHaveText([
    "Smart Mix in the decks",
    "Your whole library",
    "Stems and the rest of a DJ app",
  ]);
  const slides = what.locator("[data-slide]");
  await expect(slides).toHaveCount(5);
  await expect(slides.first().locator("img")).toHaveAttribute("srcset", /\/media\/shots\/smart-mix/);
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
