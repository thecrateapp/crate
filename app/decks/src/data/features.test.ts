import { describe, expect, it } from "vitest";
import { FEATURES } from "./features";
import { shotById } from "./shots";

describe("FEATURES", () => {
  it("names the four pages once each", () => {
    expect(FEATURES.map((f) => f.slug)).toEqual(["smart-mix", "library", "stems", "everything-else"]);
  });

  it("shows only captures that exist and links each page to its manual", () => {
    for (const feature of FEATURES) {
      for (const id of [feature.cardShot, ...feature.shots]) expect(shotById(id).src).toContain(id);
      expect(feature.manual).toMatch(/^https:\/\/docs\.cratemusic\.app\/decks\//);
      expect(feature.blocks.length).toBeGreaterThan(2);
    }
  });

  it("refuses an unknown capture", () => {
    expect(() => shotById("nothing")).toThrow(/nothing/);
  });
});
