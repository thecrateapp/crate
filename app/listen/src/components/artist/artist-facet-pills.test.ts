import { describe, expect, it } from "vitest";

import { buildArtistFacetPills } from "./artist-facet-pills";

describe("buildArtistFacetPills", () => {
  it("links scene and label facets from the profile to their pages", () => {
    expect(
      buildArtistFacetPills({
        facet_profile: [
          {
            dimension: "scene",
            slug: "dublin-hip-hop",
            name: "Dublin hip hop",
          },
          { dimension: "label", slug: "heavenly", name: "Heavenly" },
        ],
      }),
    ).toEqual([
      {
        dimension: "scene",
        slug: "dublin-hip-hop",
        name: "Dublin hip hop",
        href: "/scenes/dublin-hip-hop",
      },
      {
        dimension: "label",
        slug: "heavenly",
        name: "Heavenly",
        href: "/labels/heavenly",
      },
    ]);
  });

  it("keeps era and origin facets as plain pills in their original order", () => {
    const result = buildArtistFacetPills({
      facet_profile: [
        { dimension: "scene", slug: "belfast", name: "Belfast" },
        { dimension: "era", slug: "2020s", name: "2020s" },
        { dimension: "origin", slug: "ireland", name: "Ireland" },
      ],
    });

    expect(result.map((item) => item.slug)).toEqual([
      "belfast",
      "2020s",
      "ireland",
    ]);
    expect(result[1]).not.toHaveProperty("href");
    expect(result[2]).not.toHaveProperty("href");
  });

  it("appends scenes and labels missing from the profile exactly once", () => {
    const result = buildArtistFacetPills({
      facet_profile: [{ dimension: "era", slug: "2020s", name: "2020s" }],
      scenes: [
        { slug: "belfast", name: "Belfast" },
        { slug: "belfast", name: "Belfast" },
      ],
      labels: [{ slug: "heavenly", name: "Heavenly" }],
    });

    expect(result).toEqual([
      { dimension: "era", slug: "2020s", name: "2020s" },
      {
        dimension: "scene",
        slug: "belfast",
        name: "Belfast",
        href: "/scenes/belfast",
      },
      {
        dimension: "label",
        slug: "heavenly",
        name: "Heavenly",
        href: "/labels/heavenly",
      },
    ]);
  });

  it("does not duplicate a scene present in both the profile and scenes", () => {
    const result = buildArtistFacetPills({
      facet_profile: [{ dimension: "scene", slug: "belfast", name: "Belfast" }],
      scenes: [{ slug: "belfast", name: "Belfast" }],
    });

    expect(result).toEqual([
      {
        dimension: "scene",
        slug: "belfast",
        name: "Belfast",
        href: "/scenes/belfast",
      },
    ]);
  });

  it("treats the same slug in different dimensions as different pills", () => {
    const result = buildArtistFacetPills({
      facet_profile: [{ dimension: "scene", slug: "x", name: "X" }],
      labels: [{ slug: "x", name: "X" }],
    });

    expect(result.map((item) => item.href)).toEqual(["/scenes/x", "/labels/x"]);
  });

  it("returns an empty list when nothing is provided", () => {
    expect(buildArtistFacetPills({})).toEqual([]);
    expect(
      buildArtistFacetPills({
        facet_profile: undefined,
        scenes: undefined,
        labels: undefined,
      }),
    ).toEqual([]);
  });
});
