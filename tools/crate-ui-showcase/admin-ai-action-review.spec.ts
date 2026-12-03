import { expect, test } from "@playwright/test";

test("Admin AI action story renders the approved D1 and the candidate history", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/?path=/story/reviews-admin-ai-action--candidates");

  const frame = page.frameLocator("#storybook-preview-iframe");
  await expect(
    frame.getByRole("heading", {
      level: 1,
      name: "AI actions carry their own signal.",
    }),
    // The first story render compiles the scene, which can exceed 5 s.
  ).toBeVisible({ timeout: 30_000 });
  for (const id of ["a", "b", "c", "d1", "d2"])
    await expect(
      frame.locator(`[data-candidate-section="${id}"]`),
    ).toBeVisible();
  await expect(
    frame.locator('[data-candidate-section="d1"] [data-approved-candidate]'),
  ).toHaveText("Approved · 2026-12-03");
  await expect(
    frame.locator(
      '[data-candidate-section="d1"] [data-review-context="dialog"] canvas[role="img"]',
    ),
  ).toHaveAttribute("aria-label", "Inferring facets for Caspian Drift");
  expect(errors).toEqual([]);
});
