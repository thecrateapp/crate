import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// The site is built with the recorded release (DECKS_RELEASES unset).
const fixture = JSON.parse(readFileSync(new URL("../src/data/release.fixture.json", import.meta.url), "utf8"));
const release = fixture.releases.find((r: { tag_name: string }) => r.tag_name === "decks-v1.0.0-beta");
const packages: { name: string; browser_download_url: string }[] = release.assets.filter(
  (a: { name: string }) => !a.name.startsWith("SHA256SUMS"),
);
const url = (suffix: string) => packages.find((p) => p.name.endsWith(suffix))!.browser_download_url;

test("every package links to the release, with its size and checksum", async ({ page }) => {
  await page.goto("/");
  const download = page.locator("#download");
  expect(packages).toHaveLength(5);
  for (const p of packages) {
    await expect(download.locator(`a[href="${p.browser_download_url}"]`)).toHaveCount(1);
  }
  await expect(download.locator("[data-package]")).toHaveCount(5);
  for (const row of await download.locator("[data-package]").all()) {
    await expect(row).toContainText(/\d+ MB/);
    await expect(row.locator(".sha")).toHaveText(/^[0-9a-f]{64}$/);
  }
  await expect(download).toContainText("Open Anyway");
  await expect(download).toContainText("Run anyway");
  await expect(download).toContainText("PipeWire");
  await expect(download).toContainText("Crate server");
  await expect(download.locator(`a[href="${release.html_url}"]`)).toHaveCount(1);
  await expect(download.locator('a[href="https://github.com/thecrateapp/crate-decks/releases"]')).toHaveCount(1);
});

test.describe("a Windows visitor", () => {
  test.use({ userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0 Safari/537.36" });

  test("gets the installer first, in the section and in the hero", async ({ page }) => {
    await page.goto("/");
    const mine = page.locator("#download [data-mine] [data-package]");
    await expect(mine).toHaveCount(1);
    await expect(mine.locator("a")).toHaveAttribute("href", url(".msi"));
    await expect(page.locator("#download [data-all] [data-package]")).toHaveCount(4);
    const hero = page.locator("#entry [data-download]");
    await expect(hero).toHaveText("Download for Windows");
    await expect(hero).toHaveAttribute("href", url(".msi"));
  });
});

test.describe("a Mac visitor", () => {
  test.use({ userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.6) Version/17.5 Safari/605.1.15" });

  test("chooses between the two Mac packages", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("#download [data-mine] [data-package]")).toHaveCount(2);
    const hero = page.locator("#entry [data-download]");
    await expect(hero).toHaveText("Download for macOS");
    await expect(hero).toHaveAttribute("href", "#download");
  });
});

test.describe("an unknown system", () => {
  test.use({ userAgent: "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) Chrome/126.0 Safari/537.36" });

  test("sees every package listed equally", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("#download [data-mine]")).toBeHidden();
    await expect(page.locator("#download [data-all] [data-package]")).toHaveCount(5);
    const hero = page.locator("#entry [data-download]");
    await expect(hero).toHaveText("Download");
    await expect(hero).toHaveAttribute("href", "#download");
  });
});
