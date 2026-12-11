import { expect, test } from "@playwright/test";

test("the latest release: version, date, notes and packages", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/releases");
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  const latest = page.locator("[data-latest]");
  await expect(latest).toContainText("1.0.0-beta");
  await expect(latest).toContainText("3 December 2026");
  await expect(latest.locator(".notes table").first()).toBeVisible();
  await expect(latest.locator("[data-package-link]")).toHaveCount(5);
  await expect(page.locator('a[href="https://github.com/thecrateapp/crate-decks/releases"]').first()).toBeVisible();
  expect(errors).toEqual([]);
});
