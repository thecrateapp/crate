import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const data = JSON.parse(readFileSync(new URL("../src/data/controllers.json", import.meta.url), "utf8"));

test("every included mapping, searchable by name and type", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/controllers");
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  const main = page.locator("main");
  await expect(main).toContainText("included");
  await expect(main).toContainText(data.tag);
  await expect(main).toContainText("all of them from Mixxx");
  const rows = page.locator("[data-mapping]:visible");
  await expect(rows).toHaveCount(data.mappings.length);
  const search = page.getByRole("searchbox", { name: "Search mappings" });
  await search.fill("AKAI");
  const akai = await rows.count();
  expect(akai).toBeGreaterThan(0);
  expect(akai).toBeLessThan(data.mappings.length);
  await expect(page.locator("[data-count]")).toHaveText(`${akai} of ${data.mappings.length} mappings`);
  await search.fill("");
  await page.getByRole("radio", { name: "HID" }).check();
  await expect(rows).toHaveCount(data.mappings.filter((m: { type: string }) => m.type === "HID").length);
  await search.fill("no such controller anywhere");
  await expect(rows).toHaveCount(0);
  await expect(main.getByText("No mapping matches.")).toBeVisible();
  expect(errors).toEqual([]);
});
