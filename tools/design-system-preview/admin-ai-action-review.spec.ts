import { expect, test } from "@playwright/test";

for (const [width, touch] of [
  [390, true],
  [1440, false],
] as const) {
  test.describe(`AI action candidates ${width}px`, () => {
    test.use({ viewport: { width, height: 1000 }, hasTouch: touch });

    test("renders three candidates on shared controls without errors or backend calls", async ({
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
      await page.goto("/review-admin-ai-action.html");
      await expect(
        page.getByRole("heading", {
          level: 1,
          name: "AI actions carry their own signal.",
        }),
      ).toBeVisible();

      for (const id of ["a", "b", "c"]) {
        const section = page.locator(`[data-candidate-section="${id}"]`);
        await expect(section).toBeVisible();
        // 3 contexts x 4 states, plus the live context.
        await expect(
          section.locator('[data-review-state="inferring"]'),
        ).toHaveCount(3);
        const aiButtons = section.locator(
          '.ai-fx [data-slot="button"][data-size="icon-lg"]',
        );
        // Header (2) + row (2) per state cell, plus live header (2) and two live rows (4).
        await expect(aiButtons).toHaveCount(4 * 4 + 6);
        const box = await aiButtons.first().boundingBox();
        expect(box?.width).toBe(44);
        expect(box?.height).toBe(44);
        await expect(
          section.locator('.ai-fx [data-slot="button"][aria-busy="true"]'),
        ).toHaveCount(5);
      }

      // Ordinary actions carry no AI signal.
      const ordinary = page
        .getByRole("button", { name: "Delete dreamgaze" })
        .first();
      await expect(ordinary).toBeVisible();
      expect(
        await ordinary.evaluate((node) => node.closest(".ai-fx") === null),
      ).toBe(true);

      expect(errors).toEqual([]);
      expect(apiRequests).toEqual([]);
    });
  });
}

test("live AI action simulates inference and reduced motion stops the signal", async ({
  page,
}) => {
  await page.goto("/review-admin-ai-action.html");
  const live = page
    .locator('[data-candidate-section="a"]')
    .getByRole("group", { name: "In context · click an AI action" });
  const research = live.getByRole("button", { name: "Research with AI" });
  await research.click();
  await expect(
    live.getByRole("button", { name: "Researching biography" }),
  ).toHaveAttribute("aria-busy", "true");
  const rim = live.locator('.ai-fx [aria-busy="true"]').first();
  expect(
    await rim.evaluate(
      (node) => getComputedStyle(node, "::before").animationName,
    ),
  ).toBe("ai-rim-spin");

  await page
    .getByRole("switch", { name: "Reduce motion in this review" })
    .click();
  expect(
    await rim.evaluate(
      (node) => getComputedStyle(node, "::before").animationName,
    ),
  ).toBe("none");
  await expect(
    live.getByRole("button", { name: "Research with AI" }),
  ).toBeEnabled({ timeout: 5000 });
});

for (const [width, touch] of [
  [390, true],
  [1440, false],
] as const) {
  test.describe(`AI action orb candidates ${width}px`, () => {
    test.use({ viewport: { width, height: 1000 }, hasTouch: touch });

    test("D1 and D2 paint orbs on 44 px shared targets without errors or backend calls", async ({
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
      await page.goto("/review-admin-ai-action.html");

      for (const id of ["d1", "d2"]) {
        const section = page.locator(`[data-candidate-section="${id}"]`);
        await expect(section).toBeVisible();
        const header = section.locator('[data-review-context="header"]');
        // D1 keeps the glyph at rest; D2 shows a still orb.
        await expect(
          header.locator('[data-review-state="idle"] canvas'),
        ).toHaveCount(id === "d1" ? 0 : 2);
        await expect(
          header.locator(
            '[data-review-state="inferring"] canvas[role="img"][data-orb-motion="live"]',
          ),
        ).toHaveCount(2);
        if (id === "d2")
          await expect(
            header.locator(
              '[data-review-state="idle"] canvas[data-orb-motion="static"]',
            ),
          ).toHaveCount(2);
        if (id === "d2") {
          // 16 px cells are the 20 px preset scaled with CSS (D2 history only).
          const scaled = section
            .locator('[data-review-state="inferring-16"] canvas')
            .first();
          expect(await scaled.evaluate((node) => node.clientWidth)).toBe(16);
        } else {
          await expect(
            section.locator('[data-review-state="inferring-16"]'),
          ).toHaveCount(0);
          await expect(section.locator("[data-approved-candidate]")).toHaveText(
            "Approved · 2026-12-03",
          );
        }
        const dialogOrb = section.locator(
          '[data-review-context="dialog"] canvas',
        );
        await expect(dialogOrb).toHaveAttribute(
          "aria-label",
          "Inferring facets for Caspian Drift",
        );
        expect(await dialogOrb.evaluate((node) => node.clientWidth)).toBe(64);
        const target = header
          .locator(
            '[data-review-state="inferring"] .ai-fx [data-slot="button"]',
          )
          .first();
        const box = await target.boundingBox();
        expect(box?.width).toBe(44);
        expect(box?.height).toBe(44);
      }
      expect(errors).toEqual([]);
      expect(apiRequests).toEqual([]);
    });
  });
}

test("orb animates while inferring and reduced motion freezes it on one frame", async ({
  page,
}) => {
  await page.goto("/review-admin-ai-action.html");
  const orb = page.locator(
    '[data-candidate-section="d1"] [data-review-context="dialog"] canvas',
  );
  await orb.scrollIntoViewIfNeeded();
  const snapshot = () =>
    orb.evaluate((node) => (node as HTMLCanvasElement).toDataURL());
  const first = await snapshot();
  await page.waitForTimeout(400);
  expect(await snapshot()).not.toBe(first);
  // Approved D1 is the library's original monochrome ink: every painted
  // pixel is grey, with no Crate cyan tint.
  const tinted = await orb.evaluate((node) => {
    const canvas = node as HTMLCanvasElement;
    const data = canvas
      .getContext("2d")!
      .getImageData(0, 0, canvas.width, canvas.height).data;
    let painted = 0;
    let coloured = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3]! < 16) continue;
      painted += 1;
      const spread =
        Math.max(data[i]!, data[i + 1]!, data[i + 2]!) -
        Math.min(data[i]!, data[i + 1]!, data[i + 2]!);
      if (spread > 6) coloured += 1;
    }
    return { painted, coloured };
  });
  expect(tinted.painted).toBeGreaterThan(50);
  expect(tinted.coloured).toBe(0);

  await page
    .getByRole("switch", { name: "Reduce motion in this review" })
    .click();
  await expect(orb).toHaveAttribute("data-orb-motion", "static");
  const still = await snapshot();
  await page.waitForTimeout(400);
  expect(await snapshot()).toBe(still);
});
