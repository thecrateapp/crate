import { expect, test } from "@playwright/test";

import { stubDemoAudio } from "./demo";

const ROUTES = [
  "/",
  "/smart-mix",
  "/library",
  "/stems",
  "/living-with-a-fork",
  "/transitions",
  "/controllers",
  "/releases",
];

for (const path of ROUTES) {
  test(`${path} loads, with one heading, its address and working links`, async ({
    page,
    request,
  }) => {
    await stubDemoAudio(page);
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    expect((await page.goto(path))?.status()).toBe(200);
    await expect(page.locator("h1")).toHaveCount(1);
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
      "href",
      `https://decks.cratemusic.app${path === "/" ? "/" : path}`,
    );
    const links = await page
      .locator("a[href]")
      .evaluateAll((all) => all.map((a) => a.getAttribute("href")!));
    for (const link of new Set(links.filter((href) => href.startsWith("/")))) {
      const [target, anchor] = link.split("#");
      const response = await request.get(target || "/");
      expect(response.status(), link).toBe(200);
      if (anchor)
        expect(await response.text(), link).toContain(`id="${anchor}"`);
    }
    for (const link of links.filter(
      (href) => href.startsWith("#") && href.length > 1,
    )) {
      await expect(page.locator(`[id="${link.slice(1)}"]`), link).toHaveCount(
        1,
      );
    }
    expect(errors).toEqual([]);
  });

  test(`${path} fits a phone`, async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 375, height: 812 },
      hasTouch: true,
      isMobile: true,
    });
    const page = await context.newPage();
    await stubDemoAudio(page);
    await page.goto(path);
    await page.waitForTimeout(300);
    expect(
      await page.evaluate(() =>
        Math.max(
          document.documentElement.scrollWidth,
          document.body.scrollWidth,
        ),
      ),
    ).toBeLessThanOrEqual(375);
    // Every control is tall enough for a finger
    const small = await page
      .locator(
        "main button:visible, main input[type=search]:visible, main .primary:visible, main .ghost:visible",
      )
      .evaluateAll((all) =>
        all
          .filter((el) => el.getBoundingClientRect().height < 40)
          .map((el) => el.textContent?.trim()),
      );
    expect(small).toEqual([]);
    await context.close();
  });
}

// The bar carries every page: it must hold them, or fold into its menu
for (const width of [761, 900, 1024, 1100, 1280, 1440]) {
  test(`the bar fits at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/smart-mix");
    const links = page.locator(".nav .links");
    if (await links.isVisible()) {
      const boxes = await links
        .locator("a")
        .evaluateAll((all) =>
          all.map((a) => a.getBoundingClientRect().toJSON()),
        );
      // on one row, with a side gutter and clear of the brand
      const brand = await page.locator(".nav .brand").boundingBox();
      for (const box of boxes)
        expect(box.right).toBeLessThanOrEqual(width - 20);
      expect(boxes[0].left).toBeGreaterThanOrEqual(
        brand!.x + brand!.width + 12,
      );
      expect(new Set(boxes.map((box) => Math.round(box.top))).size).toBe(1);
    } else {
      await expect(page.getByRole("button", { name: "Menu" })).toBeVisible();
    }
  });
}

test("the bar and the phone menu lead to Crate, and the tab wears the heavier mark", async ({
  page,
}) => {
  await stubDemoAudio(page);
  await page.setViewportSize({ width: 1440, height: 800 });
  await page.goto("/stems");
  await expect(
    page.locator(".nav").getByRole("link", { name: "Crate", exact: true }),
  ).toHaveAttribute("href", "https://cratemusic.app");
  await expect(
    page.locator('link[rel="icon"][type="image/svg+xml"]'),
  ).toHaveAttribute("href", "/icons/favicon.svg");
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole("button", { name: "Menu" }).click();
  await expect(
    page
      .locator("#site-menu")
      .getByRole("link", { name: "Crate", exact: true }),
  ).toBeInViewport();
});

// The replica of the app's toolbar wears the mark as the app does at that
// size: the heavier cut
test("the replica's toolbar wears the app's mark", async ({ page }) => {
  await stubDemoAudio(page);
  await page.goto("/");
  await expect(
    page.locator(".decks-hero .tb-brand img").first(),
  ).toHaveAttribute("src", "/icons/favicon.svg");
});
