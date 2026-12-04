import { expect, test, type Locator } from "@playwright/test";

import { stubDemoAudio } from "./demo";

// In view and done revealing: mid-transition a link is briefly painted above
// layers that cover it a moment later
async function settle(link: Locator) {
  await link.evaluate((element) => element.scrollIntoView({ block: "center" }));
  await link.page().waitForTimeout(1000);
}

// A link with the right address is no use if a click never reaches it: the
// entry's particle canvas is fixed over the whole page.
test("the home's cards and reference links lead where they say", async ({ page }) => {
  await stubDemoAudio(page);
  for (const [selector, path] of [
    ['#features [data-feature][href="/smart-mix"]', "/smart-mix"],
    ['#features [data-feature][href="/living-with-a-fork"]', "/living-with-a-fork"],
    ['#features a[href="/transitions"]', "/transitions"],
    ['#features a[href="/controllers"]', "/controllers"],
    ['#features a[href="/releases"]', "/releases"],
  ]) {
    await page.goto("/");
    await settle(page.locator(selector!));
    await page.locator(selector!).click({ timeout: 5000 });
    await expect(page).toHaveURL(new RegExp(`${path}$`));
  }
});

test("every link on the home can be clicked", async ({ page }) => {
  test.setTimeout(90_000);
  await stubDemoAudio(page);
  await page.goto("/");
  const links = page.locator("main a:visible, #footer a:visible");
  const blocked: string[] = [];
  for (const link of await links.all()) {
    // The same hit test a click makes, without following the link
    await settle(link);
    await link.click({ trial: true, timeout: 4000 }).catch(async () => blocked.push((await link.getAttribute("href"))!));
  }
  expect(await links.count()).toBeGreaterThan(12);
  expect(blocked).toEqual([]);
});
