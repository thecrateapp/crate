import type { TFunction } from "i18next";
import { describe, expect, it } from "vitest";
import { buildFacetPageModel } from "./facet-page-model";
import type { LabelDetail, SceneDetail } from "./facet-types";

const t = ((key: string, params?: Record<string, unknown>) =>
  params ? `${key}${JSON.stringify(params)}` : key) as unknown as TFunction;

function member(id: number, overrides: Record<string, unknown> = {}) {
  return {
    artist_id: id,
    name: `Artist ${id}`,
    slug: `artist-${id}`,
    album_count: 2,
    top_albums: [],
    ...overrides,
  };
}

function scene(overrides: Partial<SceneDetail> = {}): SceneDetail {
  return {
    slug: "bristol-sound",
    name: "Bristol Sound",
    kind: "city",
    description: "Heavy bass and slow tempos.",
    place: "Bristol",
    country: "United Kingdom",
    genre_slug: "trip-hop",
    first_year: 1991,
    last_year: 1999,
    artist_count: 12,
    aliases: ["Bristol Scene", "Trip Hop Capital"],
    broader: { slug: "uk-bass", name: "UK Bass" },
    narrower: [{ slug: "st-pauls", name: "St Pauls" }],
    anchors: [{ slug: "wall-of-sound", name: "Wall of Sound" }],
    members: [1, 2, 3, 4, 5].map((id) => member(id)),
    cover_url: "/api/scenes/bristol-sound/cover",
    ...overrides,
  };
}

function label(overrides: Partial<LabelDetail> = {}): LabelDetail {
  return {
    slug: "wall-of-sound",
    name: "Wall of Sound",
    description: "Independent label.",
    country: "United Kingdom",
    artist_count: 3,
    aliases: [],
    anchored_scenes: [{ slug: "bristol-sound", name: "Bristol Sound" }],
    members: [member(9)],
    ...overrides,
  };
}

const sparseScene = scene({
  description: "",
  place: null,
  country: null,
  genre_slug: null,
  first_year: null,
  last_year: null,
  artist_count: 0,
  aliases: [],
  broader: null,
  narrower: [],
  anchors: [],
  members: [],
  cover_url: null,
});

describe("buildFacetPageModel", () => {
  it("shapes a full scene", () => {
    const model = buildFacetPageModel("scene", scene(), t);

    expect(model).toMatchObject({
      kind: "scene",
      slug: "bristol-sound",
      name: "Bristol Sound",
      eyebrow: "facet.kind.scene",
      description: "Heavy bass and slow tempos.",
      artistCount: 12,
      coverUrl: "/api/scenes/bristol-sound/cover",
      mosaicArtistIds: [1, 2, 3, 4],
      membersTitle: "facet.scene.membersTitle",
      albumsTitle: "facet.scene.albumsTitle",
    });
    expect(model.subtitle).toContain("Bristol");
    expect(model.subtitle).toContain("United Kingdom");
    expect(model.subtitle).toContain(
      'facet.years.range{"first":1991,"last":1999}',
    );
    expect(model.subtitle!.indexOf("Bristol")).toBeLessThan(
      model.subtitle!.indexOf("United Kingdom"),
    );
    expect(model.subtitle!.indexOf("United Kingdom")).toBeLessThan(
      model.subtitle!.indexOf("facet.years.range"),
    );
    expect(model.facets).toEqual([
      {
        dimension: "facet.dimension.genre",
        slug: "trip-hop",
        name: "trip hop",
        href: "/genres/trip-hop",
      },
      {
        dimension: "facet.dimension.origin",
        slug: "origin-united-kingdom",
        name: "United Kingdom",
      },
      {
        dimension: "facet.dimension.alsoKnownAs",
        slug: "alias-bristol-scene",
        name: "Bristol Scene",
      },
      {
        dimension: "facet.dimension.alsoKnownAs",
        slug: "alias-trip-hop-capital",
        name: "Trip Hop Capital",
      },
    ]);
    expect(model.context).toEqual({
      title: "facet.scene.contextTitle",
      subtitle: "facet.scene.contextSubtitle",
      tiles: [
        {
          kind: "scene",
          slug: "uk-bass",
          name: "UK Bass",
          relation: "facet.context.partOf",
          href: "/scenes/uk-bass",
        },
        {
          kind: "scene",
          slug: "st-pauls",
          name: "St Pauls",
          relation: "facet.context.inside",
          href: "/scenes/st-pauls",
        },
        {
          kind: "label",
          slug: "wall-of-sound",
          name: "Wall of Sound",
          relation: "facet.context.label",
          href: "/labels/wall-of-sound",
        },
      ],
    });
  });

  it("shapes a label with its anchored scenes", () => {
    const model = buildFacetPageModel("label", label(), t);

    expect(model.kind).toBe("label");
    expect(model.eyebrow).toBe("facet.kind.label");
    expect(model.membersTitle).toBe("facet.label.membersTitle");
    expect(model.context.title).toBe("facet.label.contextTitle");
    expect(model.context.tiles).toEqual([
      {
        kind: "scene",
        slug: "bristol-sound",
        name: "Bristol Sound",
        relation: "facet.context.scene",
        href: "/scenes/bristol-sound",
      },
    ]);
    expect(model.facets.map((f) => f.dimension)).toEqual([
      "facet.dimension.origin",
    ]);
    expect(model.coverUrl).toBeNull();
    expect(model.mosaicArtistIds).toEqual([9]);
  });

  it("returns empty collections for a sparse scene without throwing", () => {
    const model = buildFacetPageModel("scene", sparseScene, t);

    expect(model.description).toBeNull();
    expect(model.subtitle).toBeNull();
    expect(model.facets).toEqual([]);
    expect(model.context.tiles).toEqual([]);
    expect(model.members).toEqual([]);
    expect(model.albums).toEqual([]);
    expect(model.mosaicArtistIds).toEqual([]);
    expect(model.coverUrl).toBeNull();
    expect(model.artistCount).toBe(0);
  });

  it("returns empty collections for a label with no members or scenes", () => {
    const model = buildFacetPageModel(
      "label",
      label({
        members: [],
        anchored_scenes: [],
        country: null,
        description: "  ",
      }),
      t,
    );
    expect(model.members).toEqual([]);
    expect(model.albums).toEqual([]);
    expect(model.mosaicArtistIds).toEqual([]);
    expect(model.context.tiles).toEqual([]);
    expect(model.facets).toEqual([]);
    expect(model.description).toBeNull();
  });

  it("flattens member albums with the member name and dedupes by id", () => {
    const model = buildFacetPageModel(
      "scene",
      scene({
        members: [
          member(1, {
            top_albums: [
              { id: 10, name: "Dummy", slug: "dummy", year: "1994" },
              { id: 11, name: "Portishead", slug: null, year: null },
            ],
          }),
          member(2, {
            top_albums: [
              { id: 10, name: "Dummy", slug: "dummy", year: "1994" },
              { id: 12, name: "Maxinquaye" },
            ],
          }),
        ],
      }),
      t,
    );

    expect(model.albums).toEqual([
      {
        albumId: 10,
        slug: "dummy",
        name: "Dummy",
        artist: "Artist 1",
        year: "1994",
      },
      {
        albumId: 11,
        slug: null,
        name: "Portishead",
        artist: "Artist 1",
        year: null,
      },
      {
        albumId: 12,
        slug: null,
        name: "Maxinquaye",
        artist: "Artist 2",
        year: null,
      },
    ]);
  });

  it("uses only the years it has", () => {
    const from = buildFacetPageModel(
      "scene",
      scene({ place: null, country: null, last_year: null }),
      t,
    );
    expect(from.subtitle).toBe('facet.years.from{"first":1991}');

    const until = buildFacetPageModel(
      "scene",
      scene({ place: null, country: null, first_year: null }),
      t,
    );
    expect(until.subtitle).toBe('facet.years.until{"last":1999}');
  });

  it("shows a single year when the first and last year match", () => {
    const model = buildFacetPageModel(
      "scene",
      scene({ place: null, country: null, first_year: 1988, last_year: 1988 }),
      t,
    );
    expect(model.subtitle).toBe("1988");
  });

  it("keeps a member without a slug and its id", () => {
    const model = buildFacetPageModel(
      "label",
      label({ members: [member(7, { slug: null, album_count: null })] }),
      t,
    );
    expect(model.members).toEqual([
      { artistId: 7, slug: null, name: "Artist 7", albumCount: null },
    ]);
    expect(model.mosaicArtistIds).toEqual([7]);
  });

  it("maps a member that omits slug and album_count to null", () => {
    const bare = { artist_id: 8, name: "Bare", top_albums: [] };
    const model = buildFacetPageModel("label", label({ members: [bare] }), t);
    expect(model.members).toEqual([
      { artistId: 8, slug: null, name: "Bare", albumCount: null },
    ]);
  });
});
