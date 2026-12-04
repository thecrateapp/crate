import { expect, test } from "@playwright/test";

import { expectEngineeringPage } from "./engineering";

test("the library is explained from the server to the deck, with what was measured", async ({ page }) => {
  const main = await expectEngineeringPage(
    page,
    "/library",
    ["From server to deck", "A copy of the library", "Loading a track", "Playing while it downloads", "What was measured", "What this does not show", "The files"],
    "library",
  );
  for (const fact of [
    "bpm:120-128",
    "off by default",
    "29 November 2026",
    "1.2 times",
    "when you show it",
    "88 ms",
    "no sound card",
    "What you play, like, rate and correct goes back to your server, also after working offline. History, synced cues and corrections need Crate 3.5.0.",
  ]) {
    await expect(main).toContainText(fact);
  }
});
