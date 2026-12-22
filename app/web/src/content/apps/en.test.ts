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

  it("gives every platform a device for the row, with a drawing the shared frame knows", () => {
    const known = new Set(["android", "iphone", "desktop", "terminal"]);
    for (const platform of apps.platforms) {
      expect(known.has(platform.device.kind)).toBe(true);
      expect(platform.device.label.length).toBeGreaterThan(0);
      expect(platform.device.sub.length).toBeGreaterThan(0);
    }
    expect(new Set(apps.platforms.map((p) => p.device.label)).size).toBe(
      apps.platforms.length,
    );
  });

  it("keeps the row and pending copy in the content, not in the page", () => {
    expect(apps.row.title.length).toBeGreaterThan(0);
    expect(apps.pending).toMatch(/next release/i);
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

  it("offers the SideStore source now that a release publishes the IPA", () => {
    expect(IOS_SOURCE_PUBLISHED).toBe(true);
    const ios = apps.platforms.find((p) => p.id === "ios");
    expect(ios?.links).toEqual([
      { label: "Source address", url: SIDESTORE_SOURCE_URL },
    ]);
  });

  it("presents Android Auto as a preview with its install step and limits", () => {
    const android = apps.platforms.find((p) => p.id === "android");
    expect(android?.note).toMatch(/Android Auto is a preview/);
    expect(android?.note).toMatch(/Unknown sources/);
    expect(android?.note).toMatch(/no Downloads section/i);
    expect(android?.note).toMatch(/Desktop Head Unit/);
    expect(android?.note).not.toMatch(/Play Store/i);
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
