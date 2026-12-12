import { describe, expect, it } from "vitest";

import { facetPagePath, isFacetPagePath } from "./facet-routes";

describe("isFacetPagePath", () => {
  it("matches genre, scene and label pages", () => {
    expect(isFacetPagePath("/genres/hardcore")).toBe(true);
    expect(isFacetPagePath("/scenes/madchester")).toBe(true);
    expect(isFacetPagePath("/labels/factory")).toBe(true);
    expect(isFacetPagePath("/labels/factory/")).toBe(true);
  });

  it("matches URL-encoded slugs", () => {
    expect(isFacetPagePath("/genres/post%20hardcore")).toBe(true);
    expect(isFacetPagePath(facetPagePath("genre", "Rock/Pop"))).toBe(true);
  });

  it("does not match the bare segments or other pages", () => {
    for (const pathname of [
      "/genres",
      "/scenes/",
      "/explore",
      "/search",
      "/library",
      "/artists/high-vis",
      "/genres/hardcore/extra",
      "/my/genres/hardcore",
    ]) {
      expect(isFacetPagePath(pathname)).toBe(false);
    }
  });
});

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
