import { expect, test } from "@playwright/test";

import { expectEngineeringPage } from "./engineering";

test("living with a fork: the patches, and how changes come from upstream", async ({ page }) => {
  const main = await expectEngineeringPage(
    page,
    "/living-with-a-fork",
    ["Where the line is", "Patching what is inherited", "Renaming without editing", "Bringing changes from Mixxx", "Checks and packages", "What it costs", "The files"],
    "user-manual",
  );
  for (const fact of ["bc49961", "does not follow", "case by case", "no change has been cherry-picked", "155", "152 of the 155", "no test on DJ hardware", "cherry-pick -x"]) {
    await expect(main).toContainText(fact);
  }
  await expect(main).not.toContainText("every patch is listed");
});
