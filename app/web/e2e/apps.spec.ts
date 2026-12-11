import { expect, test } from "@playwright/test";

const PLATFORMS = ["android", "ios", "macos", "windows", "linux"];

test.describe("apps page", () => {
  test("the device row links to the platform chapters, in order", async ({
    page,
  }) => {
    await page.goto("/apps");

    const hrefs = await page
      .locator(".devices a.device")
      .evaluateAll((links) => links.map((link) => link.getAttribute("href")));
    expect(hrefs).toEqual(PLATFORMS.map((id) => `#${id}`));

    for (const id of PLATFORMS) {
      await expect(page.locator(`section.chapter#${id}`)).toHaveCount(1);
    }
  });

  test("every chapter has its own scene, its steps and either downloads or the pending notice", async ({
    page,
  }) => {
    await page.goto("/apps");

    for (const id of PLATFORMS) {
      const chapter = page.locator(`section.chapter#${id}`);
      await expect(chapter.locator(`.scene-${id}`)).toHaveCount(1);
      expect(await chapter.locator("ol.steps > li").count()).toBeGreaterThan(0);
      const downloads = await chapter.locator("ul.downloads a.dl").count();
      const pending = await chapter.locator("p.pending").count();
      expect(downloads > 0 || pending === 1, id).toBe(true);
    }
    // The first release that carries the IPA is out, so iOS lists its source address.
    await expect(page.locator("#ios p.pending")).toHaveCount(0);
    await expect(page.locator("#ios ul.downloads a.dl")).toHaveAttribute(
      "href",
      "https://github.com/thecrateapp/crate/releases/latest/download/source.json",
    );
  });

  test("scene drawings are hidden from assistive tech and the page does not scroll sideways", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/apps");

    const exposed = await page.evaluate(
      () =>
        [...document.querySelectorAll(".scene svg, .devices svg")].filter(
          (svg) => svg.getAttribute("aria-hidden") !== "true",
        ).length,
    );
    expect(exposed).toBe(0);

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });

  for (const viewport of [
    { name: "desktop", width: 1509, height: 812 },
    { name: "mobile", width: 390, height: 844 },
  ]) {
    test(`device outlines are fully drawn at every size (${viewport.name})`, async ({
      page,
    }) => {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      });
      await page.goto("/apps");

      const drawings = page.locator(".dframe");
      const count = await drawings.count();
      expect(count).toBeGreaterThan(PLATFORMS.length);

      for (let index = 0; index < count; index++) {
        const drawing = drawings.nth(index);
        await drawing.scrollIntoViewIfNeeded();
        // The outline draws itself on a transition; wait for it to finish before measuring.
        await expect
          .poll(() =>
            drawing.evaluate((svg) =>
              [...svg.querySelectorAll(".o")].every(
                (outline) =>
                  getComputedStyle(outline).strokeDashoffset === "0px",
              ),
            ),
          )
          .toBe(true);
        await page.waitForTimeout(100);

        const short = await drawing.evaluate((svg) => {
          const box = svg.getBoundingClientRect();
          const scale =
            box.height /
            (svg as unknown as SVGSVGElement).viewBox.baseVal.height;
          // A dash of N path lengths covers the outline up to N times its natural size.
          return [...svg.querySelectorAll(".o")]
            .map((outline) =>
              parseFloat(getComputedStyle(outline).strokeDasharray),
            )
            .filter((dash) => !(dash >= scale));
        });
        expect(short, `drawing ${index}`).toEqual([]);
      }
    });
  }

  test("the Android scene plays while it is on screen", async ({ page }) => {
    await page.goto("/apps");
    await page.locator(".scene-android").scrollIntoViewIfNeeded();

    await expect
      .poll(() =>
        page.evaluate(() =>
          document
            .querySelector(".scene-android")
            ?.getAnimations({ subtree: true })
            .some((animation) => animation.playState === "running"),
        ),
      )
      .toBe(true);
  });

  test("reduced motion keeps every scene still", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/apps");

    for (const id of PLATFORMS) {
      await page.locator(`.scene-${id}`).scrollIntoViewIfNeeded();
      await page.waitForTimeout(250);
      const running = await page.evaluate(
        (scene) =>
          document
            .querySelector(`.scene-${scene}`)
            ?.getAnimations({ subtree: true })
            .filter(
              (animation) =>
                animation instanceof CSSAnimation &&
                animation.playState === "running",
            ).length,
        id,
      );
      expect(running, id).toBe(0);
    }
  });
});

test("Get Crate on the home sends every device to its chapter on /apps", async ({
  page,
}) => {
  await page.goto("/");

  const rows = page.locator("#get .apps .platform");
  await expect(rows).toHaveCount(5);
  await expect(rows.locator("a.row-link")).toHaveCount(5);
  const hrefs = await rows
    .locator("a.row-link")
    .evaluateAll((links) => links.map((link) => link.getAttribute("href")));
  expect(hrefs).toEqual([
    "/apps#macos",
    "/apps#windows",
    "/apps#linux",
    "/apps#android",
    "/apps#ios",
  ]);
  // The direct downloads moved to /apps, where the steps are.
  await expect(
    page.locator("#get a[href*='releases/latest/download']"),
  ).toHaveCount(0);
  await expect(page.locator("#get a[href='/apps']")).toHaveCount(1);

  await rows.nth(0).locator("a.row-link").click();
  await expect(page).toHaveURL(/\/apps#macos$/);
});

test("the Everywhere band on Listen keeps its five devices after sharing the drawings", async ({
  page,
}) => {
  await page.goto("/listen");

  await expect(page.locator(".devices .device-row > li")).toHaveCount(5);
  await expect(page.locator(".devices a.device")).toHaveCount(0);
  await expect(page.locator(".devices svg.dframe")).toHaveCount(5);
});
