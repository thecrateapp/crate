import { expect, test } from "@playwright/test";
for (const host of ["storybook", "standalone"] as const) {
  for (const width of [375, 1200]) {
    test(`${host} Home/Library roles and read/action states ${width}px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 1000 });
      const apiRequests: string[] = [];
      const errors: string[] = [];
      page.on("request", (request) => {
        if (new URL(request.url()).pathname.startsWith("/api/"))
          apiRequests.push(request.url());
      });
      page.on("pageerror", (error) => errors.push(error.message));
      await page.goto(
        host === "storybook"
          ? "/iframe.html?id=reviews-1bb-home-library--complete&viewMode=story"
          : "http://127.0.0.1:5186/review-1bb-home-library.html",
      );
      await expect(
        page.getByRole("heading", { name: "Home and Library" }),
      ).toHaveCSS("font-family", /Bricolage Grotesque/);
      for (const text of [
        "84 plays",
        "2 albums · 0 tracks",
        "12 tracks · 52m",
        "Purchases",
      ]) {
        await expect(page.getByText(text, { exact: true })).toHaveCSS(
          "text-transform",
          "uppercase",
        );
        await expect(page.getByText(text, { exact: true })).toHaveCSS(
          "font-family",
          /JetBrains/,
        );
        await expect(page.getByText(text, { exact: true })).toHaveCSS(
          "font-size",
          "11px",
        );
      }
      const labelGaps = await page
        .locator('[data-slot="form-field"]')
        .evaluateAll((fields) =>
          fields.map((field) => {
            const label = field.querySelector(
              '[data-slot="form-field-label"]',
            )!;
            const group = field.querySelector(
              '[role="group"], [role="combobox"]',
            )!;
            return (
              group.getBoundingClientRect().top -
              label.getBoundingClientRect().bottom
            );
          }),
        );
      for (const gap of labelGaps) expect(gap).toBe(8);
      const follow = page.getByRole("button", { name: "Follow Chelsea Wolfe" });
      await follow.focus();
      await expect(page.getByRole("tooltip")).toHaveText("Follow");

      // "Your map": All shows twelve of the interleaved tiles, the chips pick
      // one kind, and each tile opens its own page.
      const map = page.getByTestId("facet-map");
      await expect(
        map.getByRole("heading", { name: "Your map", exact: true }),
      ).toBeVisible();
      await expect(
        map.getByText("Genres, scenes and labels, drawn from what you play."),
      ).toBeVisible();
      const mapTiles = map.locator('[data-variant="room"]');
      await expect(mapTiles).toHaveCount(12);
      const chips = map.getByRole("radiogroup", { name: "Your map" });
      await expect(chips.getByRole("radio")).toHaveText([
        "All",
        "Genres",
        "Scenes",
        "Labels",
      ]);
      await expect(chips.getByRole("radio", { name: "All" })).toBeChecked();
      await expect(
        map.getByRole("button", { name: /^Genre\s*Hardcore\s*12 artists$/ }),
      ).toBeVisible();
      // A scene next to what the user plays says so in its kicker; the scenes
      // they play keep the plain kind. Near tiles still open their own page.
      const near = map.getByRole("button", {
        name: /^Near what you play\s*Krautrock\s*8 artists$/,
      });
      await expect(near).toBeVisible();
      await expect(
        near.getByText("Near what you play", { exact: true }),
      ).toBeVisible();
      await expect(
        map.getByText("Near what you play", { exact: true }),
      ).toHaveCount(2);
      await chips.getByRole("radio", { name: "Scenes", exact: true }).click();
      await expect(mapTiles).toHaveCount(5);
      await expect(map.getByText("Scene", { exact: true })).toHaveCount(2);
      await expect(
        map.getByText("Near what you play", { exact: true }),
      ).toHaveCount(3);
      await map.getByRole("button", { name: /Krautrock/ }).click();
      await expect(page.getByLabel("Fixture action")).toHaveText(
        "/scenes/krautrock",
      );
      await chips.getByRole("radio", { name: "Labels", exact: true }).click();
      await expect(mapTiles).toHaveCount(4);
      const heavenly = map.locator("article").filter({
        has: page.getByRole("button", { name: /^Label\s*Heavenly$/ }),
      });
      await expect(heavenly).toHaveText("LabelHeavenly");
      await expect(heavenly.locator("img")).toHaveCount(0);
      await map.getByRole("button", { name: /Sub Pop/ }).click();
      await expect(page.getByLabel("Fixture action")).toHaveText(
        "/labels/sub-pop",
      );
      await chips.getByRole("radio", { name: "Genres", exact: true }).click();
      await expect(mapTiles).toHaveCount(5);
      await chips.getByRole("radio", { name: "All", exact: true }).click();
      await expect(mapTiles).toHaveCount(12);
      const mosaic = map
        .locator("article")
        .filter({
          has: page.getByRole("button", { name: /^Genre\s*Post-punk/ }),
        })
        .locator("[data-mosaic-count]");
      await expect(mosaic).toHaveAttribute("data-mosaic-count", "3");
      await map.getByRole("button", { name: "View All", exact: true }).click();
      await expect(page.getByLabel("Fixture action")).toHaveText(
        "Open /home/sections/facet-map",
      );
      // One kind only: no chip row. Nothing at all: no section.
      const data = page.getByRole("radiogroup", { name: "Map data" });
      await data.getByRole("radio", { name: "Genres only" }).click();
      await expect(map.getByRole("radiogroup")).toHaveCount(0);
      await expect(mapTiles).toHaveCount(5);
      await data.getByRole("radio", { name: "Empty" }).click();
      await expect(map).toHaveCount(0);
      await data.getByRole("radio", { name: "Full" }).click();
      await expect(map).toBeVisible();

      const exports = page.getByRole("button", {
        name: "Export: Night music",
        exact: true,
      });
      const exportSize = await exports.boundingBox();
      expect(exportSize?.height).toBe(44);
      expect(exportSize?.width).toBe(44);
      await expect(
        page.getByRole("button", {
          name: "Export: Pending record",
          exact: true,
        }),
      ).toBeDisabled();
      for (const cover of await page
        .locator('[data-slot="entity-row"] [data-slot="media-cover"]')
        .all()) {
        const size = await cover.boundingBox();
        expect(size?.height).toBe(56);
        expect(size?.width).toBe(56);
      }
      await exports.click();
      await expect(page.getByLabel("Fixture action")).toHaveText(
        "Export Night music requested",
      );
      await page
        .getByRole("button", { name: "Remove contribution: Night music" })
        .click();
      const dialog = page.getByRole("alertdialog", {
        name: "Remove contribution?",
      });
      await expect(dialog).toBeVisible();
      await page.getByRole("button", { name: "Keep it" }).click();
      await expect(dialog).not.toBeVisible();
      await expect(
        page.getByRole("button", { name: "Remove contribution: Night music" }),
      ).toBeFocused();
      const state = page.getByRole("combobox", { name: "Read state" });
      await state.click();
      await page.getByRole("option", { name: "loading", exact: true }).click();
      await expect(page.getByTestId("loading-state")).toBeVisible();
      await state.click();
      await page.getByRole("option", { name: "error", exact: true }).click();
      await expect(page.getByRole("alert")).toBeVisible();
      await page.getByRole("button", { name: "Retry", exact: true }).click();
      await expect(page.getByLabel("Fixture action")).toHaveText(
        "Read retried",
      );
      await page
        .getByRole("button", { name: "Remove contribution: Night music" })
        .click();
      await page
        .getByRole("button", { name: "Remove contribution", exact: true })
        .click();
      await expect(
        page.getByRole("button", { name: "Remove contribution", exact: true }),
      ).toBeDisabled();
      await expect(page.getByLabel("Fixture action")).toHaveText(
        "Contribution removed in fixture",
      );
      await expect(
        page.getByText("No contributions", { exact: true }),
      ).toBeVisible();
      const columns = await page
        .locator('[data-slot="crate-index-grid"]')
        .evaluate(
          (el) => getComputedStyle(el).gridTemplateColumns.split(" ").length,
        );
      expect(columns).toBe(width < 640 ? 2 : 6);
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(apiRequests).toEqual([]);
      expect(errors).toEqual([]);
    });
  }
}
