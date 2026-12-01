import { expect, test } from "@playwright/test";

import { drawnFrames, stubDemoAudio } from "./demo";

test("without the demo audio the canvas animates and Listen is disabled with a note", async ({
  page,
}) => {
  await stubDemoAudio(page, false);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await expect(
    page.getByRole("button", { name: "Listen to the transition" }),
  ).toBeDisabled();
  await expect(page.locator(".hero-note")).toBeVisible();
  const before = await drawnFrames(page);
  await expect.poll(() => drawnFrames(page)).toBeGreaterThan(before + 10);
  expect(errors).toEqual([]);
});
