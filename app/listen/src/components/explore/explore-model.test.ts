import { describe, expect, it } from "vitest";

import { toGenreArtist } from "./explore-model";

describe("toGenreArtist", () => {
  it("maps a filtered genre artist to a genre page row", () => {
    expect(
      toGenreArtist({
        artist_name: "Converge",
        artist_id: 7,
        artist_slug: "converge",
        album_count: 9,
        track_count: 80,
        has_photo: 1,
        listeners: 1200,
      }),
    ).toEqual({
      artist_name: "Converge",
      artist_id: 7,
      artist_slug: "converge",
      album_count: 9,
      track_count: 80,
      has_photo: true,
      listeners: 1200,
    });
  });

  it("keeps an explicit missing photo", () => {
    expect(
      toGenreArtist({ artist_name: "Botch", has_photo: 0 }).has_photo,
    ).toBe(false);
    expect(
      toGenreArtist({ artist_name: "Botch", has_photo: false }).has_photo,
    ).toBe(false);
  });

  it("leaves an unknown photo undefined so the card keeps its fallback", () => {
    expect(
      toGenreArtist({ artist_name: "Botch", has_photo: null }).has_photo,
    ).toBeUndefined();
    expect(toGenreArtist({ artist_name: "Botch" }).has_photo).toBeUndefined();
  });

  it("fills missing counts and ids", () => {
    expect(toGenreArtist({ artist_name: "Botch" })).toEqual({
      artist_name: "Botch",
      artist_id: undefined,
      artist_slug: undefined,
      album_count: 0,
      track_count: 0,
      has_photo: undefined,
      listeners: null,
    });
  });
});
