import { describe, expect, it } from "vitest";

import {
  IOS_SOURCE_PUBLISHED,
  SIDESTORE_SOURCE_URL,
} from "../../lib/downloads";
import { apps } from "./en";

describe("apps page content", () => {
  it("covers every platform with steps", () => {
    expect(apps.platforms.map((platform) => platform.id)).toEqual([
      "android",
      "ios",
      "macos",
      "windows",
      "linux",
    ]);
    for (const platform of apps.platforms) {
      expect(platform.steps.length).toBeGreaterThan(0);
    }
  });

  it("takes download links from the release assets, not hand-written URLs", () => {
    const android = apps.platforms.find((p) => p.id === "android");
    expect(android?.links.map((link) => link.url)).toEqual([
      "https://github.com/thecrateapp/crate/releases/latest/download/crate.apk",
    ]);
    for (const platform of apps.platforms.filter((p) => p.id !== "ios")) {
      expect(platform.links.length).toBeGreaterThan(0);
    }
  });

  it("points SideStore at the source the release workflow attaches", () => {
    expect(SIDESTORE_SOURCE_URL).toBe(
      "https://github.com/thecrateapp/crate/releases/latest/download/source.json",
    );
  });

  it("keeps the iOS section pending until a release has published the IPA", () => {
    expect(IOS_SOURCE_PUBLISHED).toBe(false);
  });

  it("tells Mac users the Open Anyway steps, not the old right-click trick", () => {
    const mac = apps.platforms.find((p) => p.id === "macos");
    const text = mac?.steps.join(" ") ?? "";
    expect(text).toContain("Open Anyway");
    expect(text).not.toMatch(/right-click/i);
  });

  it("names no streaming service and uses no emoji", () => {
    const text = JSON.stringify(apps);
    expect(text).not.toMatch(/spotify|apple music|tidal|deezer|youtube music/i);
    expect(text).not.toMatch(/\p{Extended_Pictographic}/u);
  });
});
