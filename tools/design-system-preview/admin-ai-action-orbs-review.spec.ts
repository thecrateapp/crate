import { expect, test } from "@playwright/test";

const KINDS = 18;

for (const [width, touch] of [
  [390, true],
  [1440, false],
] as const) {
  test.describe(`AI action orb matrix ${width}px`, () => {
    test.use({ viewport: { width, height: 1000 }, hasTouch: touch });

    test("shows every kind running, idle and reduced without errors or backend calls", async ({
      page,
    }) => {
      const errors: string[] = [];
      const apiRequests: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      page.on("console", (message) => {
        if (message.type() === "error") errors.push(message.text());
      });
      page.on("request", (request) => {
        if (new URL(request.url()).pathname.startsWith("/api/"))
          apiRequests.push(request.url());
      });
      await page.goto("/review-admin-ai-action-orbs.html");
      await expect(
        page.getByRole("heading", {
          level: 1,
          name: "Every AI action has its own orb.",
        }),
      ).toBeVisible();

      const rows = page.locator("[data-matrix-kind]");
      await expect(rows).toHaveCount(KINDS);
      // Every kind has a distinct state and variant.
      const looks = await rows.evaluateAll((nodes) =>
        nodes.map((node) => {
          const orb = node.querySelector(
            '[data-matrix-cell="running-20"] [data-admin-ux="ai-thinking-orb"]',
          );
          return `${orb?.getAttribute("data-ai-orb-state")}/${orb?.getAttribute(
            "data-ai-orb-variant",
          )}`;
        }),
      );
      expect(new Set(looks).size).toBe(KINDS);
      // Idle is one shared idle/blink orb, no robot anywhere, running swaps in
      // the kind's orb, and reduced motion holds a frame.
      await expect(page.locator('[data-admin-ux="ai-bot"]')).toHaveCount(0);
      await expect(
        page.locator(
          '[data-matrix-cell="idle"] [data-ai-orb-phase="idle"][data-ai-orb-state="idle"][data-ai-orb-variant="blink"]',
        ),
      ).toHaveCount(KINDS);
      const idleBox = await page
        .locator('[data-matrix-cell="idle"] svg')
        .first()
        .evaluate((node) => node.clientWidth);
      expect(idleBox).toBe(20);
      await expect(
        page.locator(
          '[data-matrix-cell="running-20"] [data-ai-orb-phase="idle"]',
        ),
      ).toHaveCount(0);
      await expect(
        page.locator(
          '[data-matrix-cell="reduced"] [data-ai-orb-motion="static"]',
        ),
      ).toHaveCount(KINDS);
      const big = page
        .locator('[data-matrix-cell="running-64"] svg[role="img"]')
        .first();
      expect(await big.evaluate((node) => node.clientWidth)).toBe(64);
      const small = page.locator('[data-matrix-cell="running-20"] svg').first();
      expect(await small.evaluate((node) => node.clientWidth)).toBe(20);
      const control = page.locator('[data-matrix-control="idle"]').first();
      const box = await control.boundingBox();
      expect(box?.height).toBe(44);

      expect(errors).toEqual([]);
      expect(apiRequests).toEqual([]);
    });
  });
}

test("the review switch freezes every running orb", async ({ page }) => {
  await page.goto("/review-admin-ai-action-orbs.html");
  const running = page.locator(
    '[data-matrix-cell="running-64"] [data-ai-orb-motion]',
  );
  await expect(running.first()).toHaveAttribute("data-ai-orb-motion", "live");
  await page
    .getByRole("switch", { name: "Reduce motion in this review" })
    .click();
  for (const attr of await running.evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute("data-ai-orb-motion")),
  ))
    expect(attr).toBe("static");
});
