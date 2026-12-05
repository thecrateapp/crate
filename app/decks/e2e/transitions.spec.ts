import { expect, test } from "@playwright/test";

import { stubDemoAudio } from "./demo";

test("each transition says what Smart Mix decided and what was measured", async ({ page }) => {
  await stubDemoAudio(page);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/transitions");
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  const entries = page.locator("[data-transition]");
  await expect(entries).toHaveCount(3);
  const first = entries.first();
  for (const fact of ["Caribou into Front 242", "32 s", "3A", "7B", "120", "Beats locked", "98 %", "Voice over voice", "Level dip", "11.0 LU"]) {
    await expect(first).toContainText(fact);
  }
  await expect(page.locator("main")).toContainText("Measured on the audio of these renders");
  expect(errors).toEqual([]);
});

test("Play this one selects it in the player", async ({ page }) => {
  await stubDemoAudio(page);
  await page.goto("/transitions");
  await expect(page.locator("#listen .hero-title")).toHaveText("Volume → Headhunter");
  await page.locator("[data-transition]").nth(2).getByRole("button", { name: "Play this one" }).click();
  await expect(page.locator("#listen .hero-title")).toHaveText("Corridor 2013 → Blackout");
  await expect(page.locator("#listen .demo-slot")).toBeInViewport();
});
