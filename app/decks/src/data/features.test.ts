import { describe, expect, it } from "vitest";
import { FEATURES } from "./features";
import { shotById } from "./shots";

describe("FEATURES", () => {
  it("names the four pages once each, with a line for the index", () => {
    expect(FEATURES.map((f) => f.slug)).toEqual(["smart-mix", "library", "stems", "living-with-a-fork"]);
    for (const feature of FEATURES) expect(feature.line.length).toBeGreaterThan(30);
  });

  it("refuses an unknown capture", () => {
    expect(() => shotById("nothing")).toThrow(/nothing/);
  });
});
