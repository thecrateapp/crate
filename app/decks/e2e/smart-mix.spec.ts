import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const pin = JSON.parse(readFileSync(new URL("../src/data/pin.json", import.meta.url), "utf8"));

test("Smart Mix is explained with its code, its figures and their limits", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/smart-mix");
  const main = page.locator("main");
  for (const heading of ["From plan to speakers", "The director", "The curves", "What was measured", "What this does not show", "The files"]) {
    await expect(main.getByRole("heading", { name: heading })).toHaveCount(1);
  }
  await expect(main.locator("figure svg[aria-label]")).toHaveCount(2);
  const excerpts = main.locator("[data-excerpt]");
  expect(await excerpts.count()).toBeGreaterThanOrEqual(3);
  for (const href of await excerpts.locator("figcaption a").evaluateAll((all) => all.map((a) => a.getAttribute("href")!))) {
    expect(href).toMatch(new RegExp(`^https://github\\.com/${pin.repo}/blob/${pin.commit}/.+#L\\d+-L\\d+$`));
  }
  for (const fact of ["19 of 20", "Ten pairs", "No listening", "19 November 2026", "ReplayGain off (not the app's default)", "Only Auto DJ was rendered", "four of the ten pairs beatmatched", "which comes after the 1.0.0-beta release"]) await expect(main).toContainText(fact);
  expect(await main.locator("img").count()).toBeLessThanOrEqual(1);
  await expect(main.locator("[data-showcase]")).toHaveCount(0);
  // A tag starting a line of the source keeps its space
  const text = await main.innerText();
  expect(text).toContain("through POST");
  expect(text).toContain("the report");
  await expect(main.locator('a[href="https://docs.cratemusic.app/decks/mixing"]')).toHaveCount(1);
  await expect(main.locator('a[href="https://docs.cratemusic.app/reference/crate-decks"]')).toHaveCount(1);
  await expect(main.locator('a[href="/#download"]')).toHaveCount(1);
  await expect(page.locator("#footer")).toHaveCount(1);
  expect(errors).toEqual([]);
});
