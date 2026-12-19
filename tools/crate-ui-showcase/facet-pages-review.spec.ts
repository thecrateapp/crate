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

      // Play queues the members; Radio is its own action beside it.
      const play = page.getByRole("button", {
        name: "Play scene",
        exact: true,
      });
      await expect(play).toBeVisible();
      await expect(play).toHaveText("Play");
      const radio = page.getByRole("button", {
        name: "Play scene radio",
        exact: true,
      });
      await expect(radio).toBeVisible();
      await expect(radio).toHaveText("Radio");
      await expect(page.getByRole("button", { name: /radio/i })).toHaveCount(1);
      await play.click();
      await expect(page.getByLabel("Fixture event")).toHaveText(
        "Madchester play requested",
      );
      await radio.click();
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

      // Context tiles show the relation kicker, the name, the artist count
      // and a dimmed backdrop: the cover, else a mosaic of top artists.
      const context = page.getByRole("heading", {
        name: "Around this scene",
        exact: true,
      });
      await expect(context).toBeVisible();
      const tile = page.getByRole("button", {
        name: /^Part of\s*British indie\s*7 artists$/,
      });
      await expect(tile.getByText("Part of", { exact: true })).toBeVisible();
      await expect(tile.getByText("7 artists", { exact: true })).toBeVisible();
      const tileCard = page.locator("article").filter({ has: tile });
      const tileMosaic = tileCard.locator("[data-mosaic-count]");
      await expect(tileMosaic).toHaveAttribute("data-mosaic-count", "3");
      await expect(tileMosaic.locator("img")).toHaveCount(3);
      await expect(tileMosaic).toHaveClass(/opacity-35/);
      const coverTile = page.locator("article").filter({
        has: page.getByRole("button", {
          name: /^Inside\s*Rave indie\s*12 artists$/,
        }),
      });
      await expect(coverTile.locator("img")).toHaveCount(1);
      await expect(coverTile.locator("img")).toHaveClass(/opacity-35/);
      await expect(coverTile.locator("[data-mosaic-count]")).toHaveCount(0);
      // No members: no count line and no backdrop.
      const plainTile = page.locator("article").filter({
        has: page.getByRole("button", {
          name: /^Label\s*Heavenly$/,
        }),
      });
      await expect(plainTile).toHaveText("LabelHeavenly");
      await expect(plainTile.locator("img")).toHaveCount(0);
      await expect(
        plainTile.locator(".explore-genre-card-overlay-image"),
      ).toHaveCount(0);
      await tile.click();
      await expect(page.getByLabel("Fixture event")).toHaveText(
        "Open /scenes/british-indie",
      );
      const pills = page.locator('[data-slot="facet-pill-row"]');
      await expect(pills).toHaveCount(1);
      await expect(pills.getByText(/baggy/i)).toBeVisible();

      // "Your listening": one quiet line with the 90-day plays and heard
      // artists, then the all-time new count as its own clause.
      const listening = page.getByTestId("facet-listening-line");
      await expect(listening).toBeVisible();
      await expect(
        listening.getByText("Your listening", { exact: true }),
      ).toBeVisible();
      await expect(
        listening.getByText(
          "12 plays and 3 of 23 artists heard in the last 90 days",
          { exact: true },
        ),
      ).toBeVisible();
      await expect(
        listening.getByText("10 new to you", { exact: true }),
      ).toBeVisible();
      // The heard-over-total bar is the shared progress hairline, hidden from
      // assistive tech because the sentence carries the numbers.
      const hairline = listening.getByRole("progressbar", {
        name: "3 of 23 artists heard in the last 90 days",
        includeHidden: true,
      });
      await expect(listening.getByRole("progressbar")).toHaveCount(0);
      await expect(hairline).toHaveAttribute("aria-valuenow", /^13(\.\d+)?$/);
      await expect(hairline).toHaveClass(/crate-progress-hairline/);
      await expect(
        listening.getByText(
          "12 plays and 3 of 23 artists heard in the last 90 days",
          { exact: true },
        ),
      ).not.toContainText("new to you");
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);

      // The filter sits in the artists header with a visible all-time note.
      const artists = page.getByTestId("facet-artists");
      const cards = artists.getByRole("button", { name: /^Open / });
      await expect(
        artists.getByText("Filters: all time", { exact: true }),
      ).toBeVisible();
      const filter = artists.getByRole("radiogroup", {
        name: "Artists by all-time listening",
      });
      await expect(filter.getByRole("radio")).toHaveText([
        "All",
        "Heard",
        "New to you",
      ]);
      await expect(filter.getByRole("radio", { name: "All" })).toBeChecked();
      await expect(cards).toHaveCount(8);
      await filter.getByRole("radio", { name: "Heard", exact: true }).click();
      await expect(cards).toHaveCount(4);
      await expect(
        artists.getByRole("button", { name: "Open Happy Mondays" }),
      ).toBeVisible();
      await expect(
        artists.getByRole("button", { name: "Open World of Twist" }),
      ).toHaveCount(0);
      await filter
        .getByRole("radio", { name: "New to you", exact: true })
        .click();
      await expect(cards).toHaveCount(4);
      await expect(
        artists.getByRole("button", { name: "Open World of Twist" }),
      ).toBeVisible();

      // Every artist heard: no "new to you" clause and no New to you chip; a
      // chosen New falls back to All.
      const state = page.getByRole("radiogroup", {
        name: "Listening",
        exact: true,
      });
      await state
        .getByRole("radio", { name: "All heard", exact: true })
        .click();
      await expect(
        listening.getByText(
          "31 plays and 3 of 23 artists heard in the last 90 days",
          {
            exact: true,
          },
        ),
      ).toBeVisible();
      await expect(listening.getByText(/new to you/)).toHaveCount(0);
      await expect(filter.getByRole("radio")).toHaveText(["All", "Heard"]);
      await expect(filter.getByRole("radio", { name: "All" })).toBeChecked();
      await expect(cards).toHaveCount(8);

      // No plays: no line, no filter and no note; every artist stays listed.
      await state.getByRole("radio", { name: "No plays", exact: true }).click();
      await expect(listening).toHaveCount(0);
      await expect(artists.getByRole("radiogroup")).toHaveCount(0);
      await expect(artists.getByText("Filters: all time")).toHaveCount(0);
      await expect(cards).toHaveCount(8);
      await state.getByRole("radio", { name: "Played", exact: true }).click();
      await expect(listening).toBeVisible();
      // The page keeps the chosen chip while it is hidden, as the real hook does.
      await expect(
        filter.getByRole("radio", { name: "New to you" }),
      ).toBeChecked();
      await filter.getByRole("radio", { name: "All", exact: true }).click();
      await expect(cards).toHaveCount(8);

      // The mosaic adapts to the number of artists instead of leaving gaps.
      await page.getByRole("radio", { name: "Mosaic", exact: true }).click();
      const mosaic = page
        .getByTestId("page-hero")
        .locator("[data-mosaic-count]");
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
      const sceneTile = page.getByRole("button", {
        name: /^Scene\s*Madchester\s*23 artists$/,
      });
      await expect(sceneTile).toBeVisible();
      await expect(
        page
          .locator("article")
          .filter({ has: sceneTile })
          .locator("[data-mosaic-count]"),
      ).toHaveAttribute("data-mosaic-count", "4");
      const quietScene = page.locator("article").filter({
        has: page.getByRole("button", {
          name: /^Scene\s*Post-punk revival$/,
        }),
      });
      await expect(quietScene).toHaveText("ScenePost-punk revival");
      await expect(quietScene.locator("img")).toHaveCount(0);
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
