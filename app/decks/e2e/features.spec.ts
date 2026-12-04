import { expect, test } from "@playwright/test";

const PAGES = [
  ["/smart-mix", ["Auto DJ", "bass handoff"]],
  ["/library", ["bpm:120-128", "off by default", "need Crate 3.5.0"]],
  ["/stems", ["macOS 14", "13.4", "off by default"]],
  ["/everything-else", ["164 controller mappings", "never touches a Mixxx installation"]],
] as const;

for (const [path, facts] of PAGES) {
  test(`${path} says what it does, with its manual and Download`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    expect((await page.goto(path))?.status()).toBe(200);
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    const main = page.locator("main");
    for (const fact of facts) await expect(main).toContainText(fact);
    if (path === "/library") await expect(main).toContainText("What you play, like, rate and correct goes back to your server, also after working offline. History, synced cues and corrections need Crate 3.5.0.");
    await expect(main.locator('a[href^="https://docs.cratemusic.app/decks/"]').first()).toBeVisible();
    await expect(main.locator('a[href="/#download"]')).toHaveCount(1);
    await expect(page.locator("#footer")).toHaveCount(1);
    expect(errors).toEqual([]);
  });
}
