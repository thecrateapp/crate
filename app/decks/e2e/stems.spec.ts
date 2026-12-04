import { expect, test } from "@playwright/test";

import { expectEngineeringPage } from "./engineering";

test("stems are explained from separation to the deck, with what was measured", async ({ page }) => {
  const main = await expectEngineeringPage(
    page,
    "/stems",
    ["From a track to four stems", "Separating on your computer", "The stem file", "Refining a plan", "What was measured", "What this does not show", "The files"],
    "user-manual",
  );
  for (const fact of ["macOS 14", "13.4", "174 MB", "off by default", "26 of 31", "−130 dBFS", "3 December 2026", "No listening", "Never downloads"]) {
    await expect(main).toContainText(fact, { ignoreCase: true });
  }
});
