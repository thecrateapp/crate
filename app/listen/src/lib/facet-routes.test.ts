import { describe, expect, it } from "vitest";

import { facetPagePath } from "./facet-routes";

describe("facetPagePath", () => {
  it("builds a genre page path and encodes spaces", () => {
    expect(facetPagePath("genre", "post hardcore")).toBe(
      "/genres/post%20hardcore",
    );
  });

  it("builds scene and label page paths", () => {
    expect(facetPagePath("scene", "madchester")).toBe("/scenes/madchester");
    expect(facetPagePath("label", "factory-records")).toBe(
      "/labels/factory-records",
    );
  });

  it("encodes the slug exactly once, slash included", () => {
    expect(facetPagePath("genre", "Rock/Pop")).toBe("/genres/Rock%2FPop");
  });
});
