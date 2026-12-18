import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useApi } from "@/hooks/use-api";
import { recordAssetInvalidationScope } from "@/lib/library-routes";
import { startShapedRadio } from "@/lib/radio";
import { SHARE_REQUEST_EVENT, type SharePayload } from "@/lib/social-share";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { Genre } from "./Genre";

const viewportState = vi.hoisted(() => ({ isDesktop: false }));

vi.mock("@/hooks/use-api", () => ({
  useApi: vi.fn(),
}));

vi.mock("@/lib/radio", () => ({
  startShapedRadio: vi.fn(),
}));

vi.mock("@crate/ui/lib/use-breakpoint", () => ({
  useIsDesktop: () => viewportState.isDesktop,
}));

vi.mock("@/contexts/SavedAlbumsContext", () => ({
  useSavedAlbums: () => ({
    isSaved: () => false,
    toggleAlbumSaved: vi.fn(async () => false),
  }),
}));

vi.mock("@/contexts/ArtistFollowsContext", () => ({
  useArtistFollows: () => ({
    isFollowing: vi.fn(() => false),
    toggleArtistFollow: vi.fn(),
  }),
}));

describe("Genre", () => {
  beforeEach(() => {
    viewportState.isDesktop = false;
    vi.mocked(useApi).mockReset();
    vi.mocked(startShapedRadio).mockReset();
  });

  it("renders a public genre hero with cover, description, and stats", () => {
    vi.mocked(useApi).mockImplementation((url: string | null) => {
      if (url === "/api/browse/explore-page") {
        return {
          data: {
            playlists: [],
            moods: [],
            filters: {
              genres: [],
              decades: [],
              formats: [],
              moods: [],
            },
          },
          loading: false,
          error: null,
          refetch: vi.fn(),
        };
      }

      if (url === "/api/catalog/genres/hardcore") {
        return {
          data: {
            id: 1,
            name: "hardcore",
            slug: "hardcore",
            canonical_slug: "hardcore-punk",
            description: "Fast, urgent and built around community pressure.",
            cover_url: "/api/genres/hardcore/cover?size=640&format=webp",
            artist_count: 12,
            album_count: 43,
            track_count: 118,
            artists: [],
            albums: [],
            shows: [],
          },
          loading: false,
          error: null,
          refetch: vi.fn(),
        };
      }

      return { data: null, loading: false, error: null, refetch: vi.fn() };
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(
      screen.getByRole("heading", { level: 1, name: "hardcore" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Fast, urgent and built around community pressure."),
    ).toBeInTheDocument();
    expect(screen.getByText("12 artists")).toBeInTheDocument();
    expect(screen.getByText("43 albums")).toBeInTheDocument();
    expect(screen.getByText("118 tracks")).toBeInTheDocument();
    expect(screen.queryByText("Mapped")).toBeNull();
    expect(screen.queryByText("Unmapped")).toBeNull();
    expect(screen.getByAltText("hardcore genre cover")).toHaveAttribute(
      "src",
      "/api/genres/hardcore/cover?size=1280&format=webp",
    );
    expect(screen.getByAltText("hardcore genre cover")).toHaveAttribute(
      "fetchpriority",
      "high",
    );
    expect(useApi).toHaveBeenCalledWith(
      "/api/catalog/genres/hardcore",
      "GET",
      undefined,
      { revalidateIfCached: "never" },
    );
  });

  it("renders genre hero actions, shows, and no internal back button", () => {
    mockGenreDetail({
      shows: [
        {
          id: 10,
          type: "show",
          date: "2030-07-03",
          artist: "Converge",
          artist_id: 1,
          artist_slug: "converge",
          title: "Circolo Magnolia",
          subtitle: "Segrate, Italy",
          cover_url: null,
          status: "onsale",
          venue: "Circolo Magnolia",
          city: "Segrate",
          country: "Italy",
          genres: ["hardcore"],
          is_upcoming: true,
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(
      screen.queryByRole("button", { name: "Back to Explore" }),
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: "Play genre radio" }),
    ).toHaveTextContent("Play");
    expect(
      screen.getByRole("button", { name: "Play genre radio" }),
    ).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "Open next genre show in Radar" }),
    ).toHaveTextContent("Next show");
    expect(
      screen.getByTestId("hero-mobile-menu-trigger").parentElement,
    ).toHaveClass("fixed", "z-app-header");
    expect(screen.getByRole("heading", { name: "Shows" })).toBeInTheDocument();
    expect(screen.getByText("Converge")).toBeInTheDocument();
    expect(screen.getByText("Circolo Magnolia")).toBeInTheDocument();
  });

  it("hides the inline secondary genre action row on mobile", () => {
    mockGenreDetail();

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(
      screen.queryByRole("group", { name: "Secondary genre actions" }),
    ).toBeNull();
    expect(screen.queryByRole("button", { name: "Share genre" })).toBeNull();
    expect(screen.getByTestId("hero-mobile-menu-trigger")).toBeInTheDocument();
  });

  it("groups public genre actions into primary pills and secondary icon labels", () => {
    viewportState.isDesktop = true;
    mockGenreDetail({
      shows: [
        {
          id: 10,
          type: "show",
          date: "2030-07-03",
          artist: "Converge",
          artist_id: 1,
          artist_slug: "converge",
          title: "Circolo Magnolia",
          subtitle: "Segrate, Italy",
          cover_url: null,
          status: "onsale",
          venue: "Circolo Magnolia",
          city: "Segrate",
          country: "Italy",
          genres: ["hardcore"],
          is_upcoming: true,
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    const primary = screen.getByRole("group", {
      name: "Primary genre actions",
    });
    expect(
      within(primary).getByRole("button", { name: "Play genre radio" }),
    ).toHaveTextContent("Play");
    expect(
      within(primary).getByRole("button", {
        name: "Open next genre show in Radar",
      }),
    ).toHaveTextContent("Next show");

    const secondary = screen.getByRole("group", {
      name: "Secondary genre actions",
    });
    expect(
      within(secondary).getByRole("button", { name: "Share genre" }),
    ).toHaveTextContent("Share");
    expect(
      within(secondary).getByRole("button", { name: "More" }),
    ).toHaveTextContent("More");
  });

  it("opens the shared share sheet for public genres", () => {
    viewportState.isDesktop = true;
    mockGenreDetail();
    let sharePayload: SharePayload | null = null;
    const onShare = (event: Event) => {
      sharePayload = (event as CustomEvent<SharePayload>).detail;
    };
    window.addEventListener(SHARE_REQUEST_EVENT, onShare);

    try {
      renderWithListenProviders(<Genre />, {
        route: "/genres/hardcore",
        path: "/genres/:slug",
      });

      fireEvent.click(screen.getByRole("button", { name: "Share genre" }));

      expect(sharePayload).toMatchObject({
        kind: "genre",
        title: "hardcore",
        subtitle: "Genre",
        imageUrl: "/api/genres/hardcore/cover?size=1280&format=webp",
        url: expect.stringContaining("/genres/hardcore"),
      });
    } finally {
      window.removeEventListener(SHARE_REQUEST_EVENT, onShare);
    }
  });

  it("uses the first ranked artist when the genre has no curated cover", () => {
    mockGenreDetail({
      coverUrl: null,
      artists: [
        {
          artist_id: 111,
          artist_name: "Top Ranked Artist",
          artist_slug: "top-ranked-artist",
          album_count: 3,
          track_count: 6,
          has_photo: true,
          listeners: 120,
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.getByAltText("hardcore genre cover")).toHaveAttribute(
      "src",
      "/api/artists/111/background?size=1280&format=webp",
    );
  });

  it("falls back to the canonical genre cover when hero image fails to load", async () => {
    mockGenreDetail();

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    const heroImage = screen.getByAltText("hardcore genre cover");

    expect(heroImage).toHaveAttribute(
      "src",
      "/api/genres/hardcore/cover?size=1280&format=webp",
    );

    fireEvent.error(heroImage);

    await waitFor(() => {
      expect(screen.getByAltText("hardcore genre cover")).toHaveAttribute(
        "src",
        "/api/genres/hardcore-punk/cover?size=1280&format=webp",
      );
    });
  });

  it("keeps the API membership order when choosing a fallback hero", () => {
    mockGenreDetail({
      coverUrl: null,
      artists: [
        {
          artist_id: 111,
          artist_name: "Core Artist",
          artist_slug: "core-artist",
          album_count: 3,
          track_count: 6,
          has_photo: true,
          listeners: 120,
        },
        {
          artist_id: 222,
          artist_name: "Popular Adjacent Artist",
          artist_slug: "popular-adjacent-artist",
          album_count: 5,
          track_count: 9,
          has_photo: true,
          listeners: 999,
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.getByAltText("hardcore genre cover")).toHaveAttribute(
      "src",
      "/api/artists/111/background?size=1280&format=webp",
    );
  });

  it("does not skip the first ranked artist when selecting fallback artwork", () => {
    mockGenreDetail({
      coverUrl: null,
      artists: [
        {
          artist_id: 111,
          artist_name: "Top Artist Without Artwork",
          artist_slug: "top-artist-without-artwork",
          album_count: 3,
          track_count: 6,
          has_photo: false,
          listeners: 120,
        },
        {
          artist_id: 222,
          artist_name: "Second Artist With Artwork",
          artist_slug: "second-artist-with-artwork",
          album_count: 5,
          track_count: 9,
          has_photo: true,
          listeners: 999,
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.queryByAltText("hardcore genre cover")).toBeNull();
  });

  it("rebuilds cached generated hero URLs through the invalidation-aware helper", () => {
    recordAssetInvalidationScope("artist:222", "artist-artwork-222");
    mockGenreDetail({
      coverUrl:
        "/api/catalog/artists/global-222/background?size=1280&format=webp",
      artists: [
        {
          artist_id: 222,
          global_artist_uid: "global-222",
          artist_name: "Cached Artist",
          artist_slug: "cached-artist",
          album_count: 5,
          track_count: 9,
          has_photo: true,
          listeners: 999,
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.getByAltText("hardcore genre cover")).toHaveAttribute(
      "src",
      "/api/catalog/artists/global-222/background?size=1280&v=artist-artwork-222&format=webp",
    );
  });

  it("does not probe an absent canonical cover without a ranked artist", () => {
    mockGenreDetail({ coverUrl: null, artists: [] });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.queryByAltText("hardcore genre cover")).toBeNull();
  });

  it("starts seeded radio from the canonical genre slug", async () => {
    const playAll = vi.fn();
    vi.mocked(startShapedRadio).mockResolvedValue({
      sessionId: "radio-1",
      seedLabel: "Hardcore Punk",
      tracks: [
        {
          id: "track-1",
          title: "Track",
          artist: "Artist",
        },
      ],
      source: {
        type: "radio",
        name: "Hardcore Punk Radio",
        radio: {
          seedType: "genre",
          seedId: "hardcore-punk",
          shapedSessionId: "radio-1",
        },
      },
    });
    mockGenreDetail();

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
      playerActions: { playAll },
    });

    fireEvent.click(screen.getByRole("button", { name: "Play genre radio" }));

    expect(startShapedRadio).toHaveBeenCalledWith(
      "seeded",
      "genre",
      "hardcore-punk",
    );
    await waitFor(() => {
      expect(playAll).toHaveBeenCalled();
    });
  });

  it("limits public genre artists and albums on mobile", () => {
    mockGenreDetail();

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.getByText("Genre Artist 12")).toBeInTheDocument();
    expect(screen.queryByText("Genre Artist 13")).toBeNull();
    expect(screen.getByText("Genre Album 12")).toBeInTheDocument();
    expect(screen.queryByText("Genre Album 13")).toBeNull();
  });

  it("limits public related genres on mobile", () => {
    mockGenreDetail({
      relatedGenres: Array.from({ length: 8 }, (_, index) => ({
        slug: `related-${index + 1}`,
        page_slug: `related-${index + 1}`,
        name: `Related Genre ${index + 1}`,
        relation_type: "related",
        relation_label: "Related",
        artist_count: 8 - index,
        album_count: 2,
      })),
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.getByText("Related Genre 6")).toBeInTheDocument();
    expect(screen.queryByText("Related Genre 7")).toBeNull();
  });

  it("uses available top artist artwork without probing missing genre covers", () => {
    mockGenreDetail({
      relatedGenres: [
        {
          slug: "post-hardcore",
          page_slug: "post-hardcore-scene",
          name: "Post-hardcore",
          relation_type: "related",
          relation_label: "Related",
          artist_count: 8,
          album_count: 20,
          cover_url: null,
          top_artist_photo_url: "/api/artists/42/photo?size=640&format=webp",
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    const card = screen
      .getByRole("button", { name: /Post-hardcore/i })
      .closest("article")!;
    const image = card.querySelector("img");

    expect(image).toHaveAttribute("loading", "eager");
    expect(image).toHaveAttribute("decoding", "async");
    expect(card.querySelector("img")).toHaveAttribute(
      "src",
      "/api/artists/42/photo?size=640&format=webp",
    );
  });

  it("unmounts exhausted related genre artwork so fresh data can remount it", () => {
    mockGenreDetail({
      relatedGenres: [
        {
          slug: "emo",
          page_slug: "emo",
          name: "Emo",
          relation_type: "related",
          relation_label: "Related",
          artist_count: 1,
          album_count: 0,
          cover_url: null,
          top_artist_photo_url: null,
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });
    const card = screen
      .getByRole("button", { name: /Emo/i })
      .closest("article")!;

    fireEvent.error(card.querySelector("img")!);

    expect(card.querySelector("img")).toBeNull();
  });

  it("keeps the full public genre grid on desktop", () => {
    viewportState.isDesktop = true;
    mockGenreDetail();

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.getByText("Genre Artist 13")).toBeInTheDocument();
    expect(screen.getByText("Genre Album 13")).toBeInTheDocument();
  });

  it("keeps inherited taxonomy members out of the primary genre grids", () => {
    viewportState.isDesktop = true;
    mockGenreDetail({
      artistCount: 2,
      albumCount: 2,
      trackCount: 12,
      artists: [
        {
          artist_id: 1,
          artist_name: "Direct Punk Artist",
          album_count: 1,
          track_count: 3,
          has_photo: false,
          listeners: 0,
          membership: "direct",
        },
        {
          artist_id: 2,
          artist_name: "Inherited Hardcore Artist",
          album_count: 1,
          track_count: 9,
          has_photo: false,
          listeners: 0,
          membership: "inherited",
        },
      ],
      albums: [
        {
          album_id: 1,
          artist: "Direct Punk Artist",
          name: "Direct Punk Album",
          year: "2024",
          track_count: 3,
          has_cover: false,
          membership: "direct",
        },
        {
          album_id: 2,
          artist: "Inherited Hardcore Artist",
          name: "Inherited Hardcore Album",
          year: "2023",
          track_count: 9,
          has_cover: false,
          membership: "inherited",
        },
      ],
    });

    renderWithListenProviders(<Genre />, {
      route: "/genres/hardcore",
      path: "/genres/:slug",
    });

    expect(screen.getByText("Direct Punk Artist")).toBeInTheDocument();
    expect(screen.queryByText("Inherited Hardcore Artist")).toBeNull();
    expect(screen.getByText("Direct Punk Album")).toBeInTheDocument();
    expect(screen.queryByText("Inherited Hardcore Album")).toBeNull();
    const hero = screen
      .getByRole("heading", { level: 1, name: "hardcore" })
      .closest("section");
    expect(hero).not.toBeNull();
    expect(within(hero!).getByText("1 artist")).toBeInTheDocument();
    expect(within(hero!).getByText("1 album")).toBeInTheDocument();
    expect(within(hero!).getByText("3 tracks")).toBeInTheDocument();
  });
  describe("your listening", () => {
    const SUMMARY_URL = "/api/me/facets/genre/hardcore/summary";
    const HEARD_URL =
      "/api/me/facets/genre/hardcore/artists?filter=heard&limit=50";

    function withListening(extra: Record<string, unknown>) {
      const base = vi.mocked(useApi).getMockImplementation()!;
      vi.mocked(useApi).mockImplementation(((
        url: string | null,
        ...rest: unknown[]
      ) =>
        url && url in extra
          ? {
              data: extra[url],
              loading: false,
              error: null,
              refetch: vi.fn(),
            }
          : (base as (...args: unknown[]) => unknown)(
              url,
              ...rest,
            )) as typeof useApi);
    }

    function artistsSection() {
      const section = screen
        .getByRole("heading", { name: "Artists" })
        .closest("section");
      if (!section) throw new Error("no artists section");
      return section;
    }

    const SUMMARY = {
      kind: "genre",
      slug: "hardcore",
      window: "90d",
      plays: 40,
      heard_artists: 4,
      total_artists: 13,
      new_artists: 8,
      last_played_at: null,
    };

    it("shows the line under the hero", () => {
      mockGenreDetail();
      withListening({ [SUMMARY_URL]: SUMMARY });

      renderWithListenProviders(<Genre />, {
        route: "/genres/hardcore",
        path: "/genres/:slug",
      });

      expect(useApi).toHaveBeenCalledWith(SUMMARY_URL);
      const line = screen.getByTestId("facet-listening-line");
      expect(line).toHaveTextContent(
        "40 plays and 4 of 13 artists heard in the last 90 days",
      );
      expect(line).toHaveTextContent("8 new to you");
      const hero = screen.getByRole("heading", { level: 1, name: "hardcore" });
      expect(
        hero.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(
        line.compareDocumentPosition(
          screen.getByRole("heading", { name: "Artists" }),
        ) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    });

    it("renders no line and no filter without a summary", () => {
      mockGenreDetail();

      renderWithListenProviders(<Genre />, {
        route: "/genres/hardcore",
        path: "/genres/:slug",
      });

      expect(screen.queryByTestId("facet-listening-line")).toBeNull();
      expect(within(artistsSection()).queryByRole("radiogroup")).toBeNull();
      expect(screen.queryByText("Filters: all time")).toBeNull();
    });

    it("filters the genre artists through the heard list", () => {
      mockGenreDetail();
      withListening({
        [SUMMARY_URL]: SUMMARY,
        [HEARD_URL]: [
          {
            artist_id: 77,
            artist_name: "Heard Genre Artist",
            artist_slug: "heard-genre-artist",
            weight: 1,
            membership_score: 0.9,
            membership_tier: "core",
            source: "tags",
            album_count: 2,
            track_count: 9,
            has_photo: 0,
            spotify_popularity: null,
            listeners: null,
          },
        ],
      });

      renderWithListenProviders(<Genre />, {
        route: "/genres/hardcore",
        path: "/genres/:slug",
      });

      expect(
        within(artistsSection()).getByText("Filters: all time"),
      ).toBeVisible();
      const chips = within(artistsSection()).getByRole("radiogroup");
      fireEvent.click(within(chips).getByRole("radio", { name: "Heard" }));

      expect(useApi).toHaveBeenCalledWith(HEARD_URL);
      let artists = artistsSection();
      expect(
        within(artists).getByRole("link", { name: "Open Heard Genre Artist" }),
      ).toHaveAttribute("href", expect.stringContaining("/artists/"));
      expect(within(artists).getByText("2 albums")).toBeInTheDocument();
      expect(within(artists).queryByText("Genre Artist 1")).toBeNull();

      fireEvent.click(
        within(within(artistsSection()).getByRole("radiogroup")).getByRole(
          "radio",
          { name: "All" },
        ),
      );
      artists = artistsSection();
      expect(within(artists).getByText("Genre Artist 1")).toBeInTheDocument();
      expect(within(artists).queryByText("Heard Genre Artist")).toBeNull();
    });

    function showHeardArtists(count: number) {
      mockGenreDetail();
      withListening({
        [SUMMARY_URL]: SUMMARY,
        [HEARD_URL]: Array.from({ length: count }, (_, index) => ({
          artist_id: 200 + index,
          artist_name: `Heard ${index + 1}`,
          artist_slug: `heard-${index + 1}`,
          weight: 1,
          membership_score: 0.9,
          membership_tier: "core",
          source: "tags",
          album_count: 1,
          track_count: 3,
          has_photo: 0,
          spotify_popularity: null,
          listeners: null,
        })),
      });
      renderWithListenProviders(<Genre />, {
        route: "/genres/hardcore",
        path: "/genres/:slug",
      });
      fireEvent.click(
        within(within(artistsSection()).getByRole("radiogroup")).getByRole(
          "radio",
          { name: "Heard" },
        ),
      );
      return artistsSection();
    }

    it("shows the first 12 filtered artists on mobile", () => {
      const artists = showHeardArtists(14);

      expect(within(artists).getByText("Heard 12")).toBeInTheDocument();
      expect(within(artists).queryByText("Heard 13")).toBeNull();
    });

    it("shows every filtered artist on desktop", () => {
      viewportState.isDesktop = true;
      const artists = showHeardArtists(14);

      expect(within(artists).getByText("Heard 14")).toBeInTheDocument();
    });
  });
});

function mockGenreDetail(
  overrides: {
    coverUrl?: string | null;
    artists?: Array<{
      artist_id: number;
      global_artist_uid?: string;
      artist_name: string;
      artist_slug?: string;
      album_count: number;
      track_count: number;
      has_photo: boolean;
      listeners: number | null;
      membership?: "direct" | "inherited";
    }>;
    albums?: Array<{
      album_id: number;
      artist: string;
      name: string;
      year: string;
      track_count: number;
      has_cover: boolean;
      membership?: "direct" | "inherited";
    }>;
    artistCount?: number;
    albumCount?: number;
    trackCount?: number;
    relatedGenres?: Array<Record<string, unknown>>;
    shows?: Array<Record<string, unknown>>;
  } = {},
) {
  vi.mocked(useApi).mockImplementation((url: string | null) => {
    if (url === "/api/browse/explore-page") {
      return {
        data: {
          playlists: [],
          moods: [],
          filters: {
            genres: [],
            decades: [],
            formats: [],
            moods: [],
          },
        },
        loading: false,
        error: null,
        refetch: vi.fn(),
      };
    }

    if (url === "/api/catalog/genres/hardcore") {
      return {
        data: {
          id: 1,
          name: "hardcore",
          slug: "hardcore",
          canonical_slug: "hardcore-punk",
          description: "Fast, urgent and built around community pressure.",
          cover_url:
            overrides.coverUrl === undefined
              ? "/api/genres/hardcore/cover?size=640&format=webp"
              : overrides.coverUrl,
          artist_count: overrides.artistCount ?? 13,
          album_count: overrides.albumCount ?? 13,
          track_count: overrides.trackCount ?? 39,
          related_genres: overrides.relatedGenres || [],
          artists: Array.from({ length: 13 }, (_, index) => ({
            artist_id: index + 1,
            artist_name: `Genre Artist ${index + 1}`,
            artist_slug: `genre-artist-${index + 1}`,
            album_count: index + 1,
            track_count: index + 1,
            has_photo: false,
            listeners: 0,
          })),
          ...(overrides.artists
            ? {
                artists: overrides.artists,
              }
            : {}),
          albums: Array.from({ length: 13 }, (_, index) => ({
            album_id: index + 1,
            album_slug: `genre-album-${index + 1}`,
            artist: "Genre Artist 1",
            name: `Genre Album ${index + 1}`,
            year: 2020 + index,
            track_count: 1,
            has_cover: true,
          })),
          ...(overrides.albums
            ? {
                albums: overrides.albums,
              }
            : {}),
          shows: overrides.shows || [],
        },
        loading: false,
        error: null,
        refetch: vi.fn(),
      };
    }

    return { data: null, loading: false, error: null, refetch: vi.fn() };
  });
}
