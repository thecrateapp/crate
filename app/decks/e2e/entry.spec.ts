import { expect, test } from "@playwright/test";

const HEADLINE = "Your whole library as a DJ library.";

test("the entry says what Decks is, over the particle hero", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const loaded = new Set<string>();
  page.on("response", (r) => r.status() === 200 && loaded.add(new URL(r.url()).pathname));
  await page.goto("/");
  const entry = page.locator("#entry");
  await expect(entry.getByRole("heading", { level: 1 })).toHaveText(HEADLINE);
  await expect(entry).toContainText("Smart Mix plans the transition, Decks plays it.");
  await expect(entry).toContainText("Needs a Crate server, 3.4.0 or later");
  await expect(entry.locator('a[href="#listen"]')).toHaveCount(1);
  await expect(page.locator("#field")).toHaveCount(1);
  await expect.poll(() => [...loaded]).toContain("/data/library-cloud.bin");
  expect([...loaded].some((path) => /^\/backdrop\/mixer-\d+\.jpg$/.test(path))).toBe(true);
  await expect(page.locator(".statement")).toContainText("built on Mixxx");
  expect(errors).toEqual([]);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("loads the upright crop of the mixer, and nothing else behind the page", async ({ page }) => {
    const photos: string[] = [];
    page.on("request", (r) => {
      const path = new URL(r.url()).pathname;
      if (path.startsWith("/backdrop/")) photos.push(path);
    });
    await page.goto("/");
    await expect(page.locator(".backdrop img")).toHaveJSProperty("complete", true);
    expect(photos).toHaveLength(1);
    expect(photos[0]).toMatch(/^\/backdrop\/mixer-portrait-\d+\.jpg$/);
  });
});

test("the headline is in the HTML from the start", async ({ request }) => {
  const html = await (await request.get("/")).text();
  expect(html).toContain(HEADLINE);
});

test("without WebGL the still mark stands and nothing throws", async ({ page }) => {
  await page.addInitScript(() => {
    const real = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: unknown[]) {
      return kind.startsWith("webgl") ? null : (real as Function).call(this, kind, ...rest);
    } as typeof real;
  });
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await expect(page.locator(".mark-static")).toHaveCSS("opacity", "1");
  await expect(page.locator("#entry h1")).toBeVisible();
  expect(errors).toEqual([]);
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });

  test("shows the still mark and no particles", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator(".mark-static")).toHaveCSS("opacity", "1");
    await page.waitForTimeout(1200);
    await expect(page.locator("#field")).toHaveCSS("opacity", "0");
  });
});
