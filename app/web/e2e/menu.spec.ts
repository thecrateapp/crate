import { expect, test } from "@playwright/test";

test.describe("mobile menu", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

  test("opens a panel with every primary link and moves focus into it", async ({
    page,
  }) => {
    await page.goto("/");
    const toggle = page.getByRole("button", { name: "Menu" });
    const menu = page.locator("#site-menu");

    await expect(page.locator(".nav .links")).toBeHidden();
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(menu).toBeHidden();

    await toggle.click();

    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(menu).toBeVisible();
    await expect(page.locator("[data-menu-close]")).toBeFocused();
    for (const name of [
      "Listen",
      "Admin",
      "Decks",
      "Architecture",
      "Developers",
      "Install",
      "Docs",
      "GitHub",
    ])
      await expect(menu.getByRole("link", { name })).toBeInViewport();
    await expect(page.locator("html")).toHaveCSS("overflow", "hidden");
  });

  test("navigates from a menu link and closes the panel", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "Menu" }).click();

    await page
      .locator("#site-menu")
      .getByRole("link", { name: "Architecture" })
      .click();

    await expect(page).toHaveURL(/\/architecture$/);
    await expect(page.locator("#site-menu")).toBeHidden();
    await expect(page.locator("html")).not.toHaveClass(/menu-open/);
    await expect(page.getByRole("button", { name: "Menu" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  test("Escape closes the panel and returns focus to the toggle", async ({
    page,
  }) => {
    await page.goto("/listen");
    const toggle = page.getByRole("button", { name: "Menu" });
    await toggle.click();
    await expect(page.locator("#site-menu")).toBeVisible();

    await page.keyboard.press("Escape");

    await expect(page.locator("#site-menu")).toBeHidden();
    await expect(toggle).toBeFocused();
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  test("the close button closes the panel and keeps focus inside while open", async ({
    page,
  }) => {
    await page.goto("/");
    const toggle = page.getByRole("button", { name: "Menu" });
    await toggle.click();

    await page.keyboard.press("Shift+Tab");
    await expect(page.locator("#site-menu .brand")).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(
      page.locator("#site-menu").getByRole("link", { name: "GitHub" }),
    ).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.locator("#site-menu .brand")).toBeFocused();

    await page.getByRole("button", { name: "Close" }).click();
    await expect(page.locator("#site-menu")).toBeHidden();
    await expect(toggle).toBeFocused();
  });
});

test("the menu toggle stays hidden on desktop", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Menu" })).toBeHidden();
  await expect(page.locator(".nav .links")).toBeVisible();
});

// The bar carries every page: it must hold them, or fold into its menu
for (const width of [761, 900, 1024, 1100, 1280, 1440]) {
  test(`the bar fits at ${width} px and leads to Decks`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/install");
    const links = page.locator(".nav .links");
    if (await links.isVisible()) {
      await expect(
        links.getByRole("link", { name: "Decks", exact: true }),
      ).toHaveAttribute("href", "https://decks.cratemusic.app");
      const boxes = await links
        .locator("a")
        .evaluateAll((all) =>
          all.map((a) => a.getBoundingClientRect().toJSON()),
        );
      // on one row, with a side gutter and clear of the brand
      const brand = await page.locator(".nav .brand").boundingBox();
      for (const box of boxes)
        expect(box.right).toBeLessThanOrEqual(width - 20);
      expect(boxes[0]!.left).toBeGreaterThanOrEqual(
        brand!.x + brand!.width + 12,
      );
      expect(new Set(boxes.map((box) => Math.round(box.top))).size).toBe(1);
    } else {
      await expect(page.getByRole("button", { name: "Menu" })).toBeVisible();
    }
  });
}
