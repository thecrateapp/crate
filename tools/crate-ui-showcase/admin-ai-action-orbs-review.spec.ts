import { expect, test } from "@playwright/test";

test("Admin AI action orbs story lists every kind with a distinct look", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/?path=/story/reviews-admin-ai-action-orbs--matrix");

  const frame = page.frameLocator("#storybook-preview-iframe");
  await expect(
    frame.getByRole("heading", {
      level: 1,
      name: "Every AI action has its own orb.",
    }),
    // The first story render compiles the scene, which can exceed 5 s.
  ).toBeVisible({ timeout: 30_000 });
  await expect(frame.locator("[data-matrix-kind]")).toHaveCount(18);
  await expect(
    frame.locator(
      '[data-matrix-kind="entity-refinement"] [data-matrix-cell="running-20"] [data-ai-orb-state="compacting"]',
    ),
  ).toHaveCount(1);
  expect(errors).toEqual([]);
});
