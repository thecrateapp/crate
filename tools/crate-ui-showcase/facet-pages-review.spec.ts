import { expect, test } from "@playwright/test";
for (const host of ["storybook", "standalone"] as const)
  for (const width of [375, 1200]) {
    test(`${host} facet pages contracts ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 1000 });
      const errors: string[] = [],
        requests: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      page.on("request", (request) => {
        if (new URL(request.url()).pathname.startsWith("/api/"))
          requests.push(request.url());
      });
      await page.goto(
        host === "storybook"
          ? "http://127.0.0.1:6006/iframe.html?id=reviews-1bf-facet-pages--complete&viewMode=story"
          : "http://127.0.0.1:5186/review-1bf-facet-pages.html",
      );
      await expect(
        page.getByRole("heading", { name: "Madchester", exact: true }),
      ).toBeVisible({ timeout: 30000 });
      await expect(
        page.getByText("Manchester · United Kingdom · 1988 to 1992", {
          exact: true,
        }),
      ).toBeVisible();

      // Hero meta carries only the artist count.
      const meta = page.getByTestId("page-hero-meta");
      await expect(meta).toHaveText("23 artists");

      // One primary action: Play starts the facet radio.
      const play = page.getByRole("button", {
        name: "Play scene radio",
        exact: true,
      });
      await expect(play).toBeVisible();
      await expect(play).toHaveText("Play");
      await expect(page.getByRole("button", { name: /radio/i })).toHaveCount(1);
      await play.click();
      await expect(page.getByLabel("Fixture event")).toHaveText(
        "Madchester radio requested",
      );

      const share = page.getByRole("button", {
        name: "Share scene",
        exact: true,
      });
      const more = page.getByRole("button", { name: "More", exact: true });
      if (width === 375) {
        await expect(share).toHaveCount(0);
        await more.click();
        const sheet = page.getByRole("dialog");
        await expect(sheet).toBeVisible();
        await expect(
          sheet.getByRole("menuitem", { name: "Share scene", exact: true }),
        ).toBeVisible();
        await expect(
          sheet.getByRole("menuitem", { name: "Copy link", exact: true }),
        ).toBeVisible();
        await sheet
          .getByRole("menuitem", { name: "Share scene", exact: true })
          .click();
        await expect(page.getByLabel("Fixture event")).toHaveText(
          "Share Madchester requested",
        );
        await expect(sheet).toBeHidden();
      } else {
        await expect(share).toBeVisible();
        await share.click();
        await expect(page.getByLabel("Fixture event")).toHaveText(
          "Share Madchester requested",
        );
        await more.click();
        const menu = page.getByRole("menu");
        await expect(menu).toBeVisible();
        await expect(page.getByRole("dialog")).toHaveCount(0);
        await expect(menu.getByRole("menuitem")).toHaveCount(1);
        await expect(
          menu.getByRole("menuitem", { name: "Copy link", exact: true }),
        ).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(menu).toBeHidden();
      }

      // Context tiles show the relation kicker and the name, no detail line.
      const context = page.getByRole("heading", {
        name: "Around this scene",
        exact: true,
      });
      await expect(context).toBeVisible();
      const tile = page.getByRole("button", {
        name: "Part of British indie",
        exact: true,
      });
      await expect(tile.getByText("Part of", { exact: true })).toBeVisible();
      await expect(tile).toHaveText("Part ofBritish indie");
      await tile.click();
      await expect(page.getByLabel("Fixture event")).toHaveText(
        "Open /scenes/british-indie",
      );
      const pills = page.locator('[data-slot="facet-pill-row"]');
      await expect(pills).toHaveCount(1);
      await expect(pills.getByText(/baggy/i)).toBeVisible();

      // The mosaic adapts to the number of artists instead of leaving gaps.
      await page.getByRole("radio", { name: "Mosaic", exact: true }).click();
      const mosaic = page.locator("[data-mosaic-count]");
      await expect(mosaic).toHaveAttribute("data-mosaic-count", "4");
      for (const count of ["3", "2", "1"]) {
        await page.getByRole("radio", { name: count, exact: true }).click();
        await expect(mosaic).toHaveAttribute("data-mosaic-count", count);
        await expect(mosaic.locator("img")).toHaveCount(Number(count));
      }
      await page.getByRole("radio", { name: "4", exact: true }).click();
      await page
        .getByRole("radio", { name: "Admin cover", exact: true })
        .click();
      await expect(mosaic).toHaveCount(0);

      await page.getByRole("radio", { name: "Sparse", exact: true }).click();
      await expect(pills).toHaveCount(0);
      await expect(context).toHaveCount(0);
      await expect(meta).toHaveText("3 artists");
      await expect(
        page.getByRole("heading", { name: "Top albums", exact: true }),
      ).toHaveCount(0);

      await page.getByRole("radio", { name: "Full", exact: true }).click();
      await page.getByRole("radio", { name: "Label", exact: true }).click();
      await expect(
        page.getByRole("heading", { name: "Factory Records", exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("heading", { name: "Scenes it anchors", exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("heading", { name: "Roster", exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Play label radio", exact: true }),
      ).toBeVisible();

      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(requests).toEqual([]);
      expect(errors).toEqual([]);
    });
  }
