import { readFileSync } from "node:fs";
import { expect, type Page } from "@playwright/test";

export const pin = JSON.parse(readFileSync(new URL("../src/data/pin.json", import.meta.url), "utf8"));

/// What every engineering page holds: its sections, excerpts at the pinned commit,
/// at most one capture, its manual page and Download.
export async function expectEngineeringPage(page: Page, path: string, headings: string[], manual: string) {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  expect((await page.goto(path))?.status()).toBe(200);
  const main = page.locator("main");
  for (const heading of headings) await expect(main.getByRole("heading", { name: heading })).toHaveCount(1);
  const links = await main.locator("[data-excerpt] figcaption a").evaluateAll((all) => all.map((a) => a.getAttribute("href")!));
  expect(links.length).toBeGreaterThanOrEqual(2);
  for (const href of links) {
    expect(href).toMatch(new RegExp(`^https://github\\.com/${pin.repo}/blob/${pin.commit}/.+#L\\d+-L\\d+$`));
  }
  expect(await main.locator("figure svg[aria-label]").count()).toBeGreaterThanOrEqual(1);
  expect(await main.locator("img").count()).toBeLessThanOrEqual(1);
  await expect(main.locator(`a[href="https://docs.cratemusic.app/decks/${manual}"]`)).toHaveCount(1);
  await expect(main.locator('a[href="/#download"]')).toHaveCount(1);
    await expect(main).toContainText("which comes after the 1.0.0-beta release");
  await expect(page.locator("#footer")).toHaveCount(1);
  // A tag starting a line of the source keeps the space before it
  const glued = await main.evaluate((root) =>
    Array.from(root.querySelectorAll("p a, p code, p em, p strong, li a, li code"))
      .filter((el) => /[A-Za-z0-9,;:.]$/.test(el.previousSibling?.textContent ?? ""))
      .map((el) => `${el.previousSibling!.textContent!.slice(-20)}|${el.textContent}`),
  );
  expect(glued).toEqual([]);
  expect(errors).toEqual([]);
  return main;
}
