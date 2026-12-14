import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation, useNavigate } from "react-router";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    api: vi.fn(),
  };
});

vi.mock("@/contexts/LikedTracksContext", () => ({
  useLikedTracks: () => ({
    isLiked: vi.fn(() => false),
    toggleTrackLike: vi.fn(async () => false),
  }),
}));

vi.mock("@/contexts/ArtistFollowsContext", () => ({
  useArtistFollows: () => ({
    isFollowing: vi.fn(() => false),
    toggleArtistFollow: vi.fn(async () => false),
  }),
}));

import { api, ApiError } from "@/lib/api";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { SearchResults } from "./SearchResults";

describe("SearchResults", () => {
  it("keeps previous results identified by their query while the next search is pending", async () => {
    let resolveNext!: (value: unknown) => void;
    vi.mocked(api).mockReset();
    const nextResult = new Promise((resolve) => {
      resolveNext = resolve;
    });
    vi.mocked(api).mockImplementation((path) =>
      path.includes("q=Beta")
        ? nextResult
        : Promise.resolve({
            artists: [],
            albums: [],
            tracks: [
              {
                title: "Alpha Track",
                artist: "Alpha",
                global_track_uid: "alpha",
                availability: { stream: true },
              },
            ],
          }),
    );
    function NextSearch() {
      const navigate = useNavigate();
      return (
        <button onClick={() => void navigate("/search?q=Beta")}>
          Next search
        </button>
      );
    }
    const playAll = vi.fn();
    renderWithListenProviders(
      <>
        <SearchResults />
        <NextSearch />
      </>,
      {
        path: "/search",
        route: "/search?q=Alpha",
        playerActions: { playAll },
      },
    );
    await screen.findByText("Alpha Track");
    await userEvent.click(screen.getByRole("button", { name: "Next search" }));
    expect(
      screen.getByRole("heading", { name: 'Results for "Alpha"' }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: 'Results for "Beta"' }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Finding your music...")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Play all" }));
    expect(playAll).toHaveBeenLastCalledWith(
      expect.any(Array),
      0,
      expect.objectContaining({ name: "Search: Alpha" }),
    );
    resolveNext({
      artists: [],
      albums: [],
      tracks: [
        {
          title: "Beta Track",
          artist: "Beta",
          global_track_uid: "beta",
          availability: { stream: true },
        },
      ],
    });
    await screen.findByText("Beta Track");
    expect(
      screen.getByRole("heading", { name: 'Results for "Beta"' }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Alpha Track")).not.toBeInTheDocument();
    expect(screen.queryByText("Finding your music...")).not.toBeInTheDocument();
  });
  it("retains other query parameters and the fragment when submitting search", async () => {
    vi.mocked(api).mockResolvedValue({ artists: [], albums: [], tracks: [] });
    function LocationReadout() {
      const location = useLocation();
      return (
        <output aria-label="Route">
          {location.search}
          {location.hash}
        </output>
      );
    }
    renderWithListenProviders(
      <>
        <SearchResults />
        <LocationReadout />
      </>,
      { path: "/search", route: "/search?node=peer&tag=a&tag=b#results" },
    );
    await userEvent.type(screen.getByRole("searchbox"), "Converge");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(screen.getByLabelText("Route")).toHaveTextContent(
      "?node=peer&tag=a&tag=b&q=Converge#results",
    );
  });
  it("offers a functional search form when opened without a query", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [],
      albums: [],
      tracks: [],
    });
    const user = userEvent.setup();
    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search",
    });

    const input = screen.getByPlaceholderText(
      "Search artists, albums, tracks...",
    );
    const surface = screen
      .getByRole("heading", { name: "Search" })
      .closest(".shadow-card");
    expect(surface).toBeNull();
    await user.type(input, "Converge");
    expect(screen.getByRole("button", { name: "Search" })).toHaveClass(
      "border",
      "border-accent-action",
      "bg-transparent",
    );
    await user.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(screen.getByText('Results for "Converge"')).toBeInTheDocument();
    });
  });

  it("shows a helpful empty state when no music matches the query", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [],
      albums: [],
      tracks: [],
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=imaginary-band",
    });

    await waitFor(() => {
      expect(screen.getByText("No music found")).toBeInTheDocument();
    });
    expect(api).toHaveBeenCalledWith(
      "/api/catalog/search?q=imaginary-band&limit=50",
      "GET",
      undefined,
      expect.any(Object),
    );
    expect(
      screen.getByText("Try another artist, album, or track."),
    ).toBeInTheDocument();
  });

  it("localizes the empty search state", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [],
      albums: [],
      tracks: [],
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=banda-imaginaria",
      locale: "es",
    });

    await waitFor(() => {
      expect(screen.getByText("No se encontró música")).toBeInTheDocument();
    });
    expect(
      screen.getByText("Prueba con otro artista, álbum o canción."),
    ).toBeInTheDocument();
  });

  it("shows an error state instead of no results when search fails", async () => {
    vi.mocked(api).mockRejectedValue(new ApiError(401, "Not authenticated"));

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=high-vis",
    });

    await waitFor(() => {
      expect(screen.getByText("Search unavailable")).toBeInTheDocument();
    });
    expect(screen.queryByText("No music found")).not.toBeInTheDocument();
  });

  it("retries a failed search from the error state", async () => {
    vi.mocked(api).mockRejectedValue(new ApiError(500, "Server error"));

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=high-vis",
    });

    const retry = await screen.findByRole("button", { name: "Retry" });
    vi.mocked(api).mockClear();
    vi.mocked(api).mockResolvedValue({ artists: [], albums: [], tracks: [] });
    await userEvent.click(retry);

    await waitFor(() => {
      expect(screen.getByText("No music found")).toBeInTheDocument();
    });
    expect(api).toHaveBeenCalled();
  });

  it("renders global catalog tracks as playable rows", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [],
      albums: [],
      tracks: [
        {
          title: "Travel by Telephone",
          artist: "Rival Schools",
          album: "United By Fate",
          album_entity_uid: "album-entity-1",
          global_track_uid: "track-global-1",
          global_album_uid: "album-global-1",
          availability: { catalog: true, stream: true, import: false },
        },
      ],
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=rival-schools",
    });

    await waitFor(() => {
      expect(screen.getByText("Travel by Telephone")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: "Play Travel by Telephone" }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
  });

  it("renders global artists and albums without federation labels", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [
        {
          name: "Rival Schools",
          global_artist_uid: "artist-global-1",
        },
      ],
      albums: [
        {
          name: "United By Fate",
          artist: "Rival Schools",
          year: "2001",
          has_cover: true,
          global_album_uid: "album-global-1",
        },
      ],
      tracks: [],
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=rival-schools",
    });

    await waitFor(() => {
      expect(screen.getByText("Rival Schools")).toBeInTheDocument();
      expect(screen.getByText("United By Fate")).toBeInTheDocument();
    });
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
    expect(screen.getByAltText("United By Fate")).toHaveAttribute(
      "src",
      expect.stringContaining("/api/catalog/albums/album-global-1/cover"),
    );
  });

  it("renders global artist photos when catalog reports a photo", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [
        {
          name: "Rival Schools",
          global_artist_uid: "artist-global-1",
          has_photo: true,
        },
      ],
      albums: [],
      tracks: [],
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=rival-schools",
    });

    await waitFor(() => {
      expect(screen.getByText("Rival Schools")).toBeInTheDocument();
    });
    expect(screen.getByAltText("Rival Schools")).toHaveAttribute(
      "src",
      expect.stringContaining("/api/catalog/artists/artist-global-1/photo"),
    );
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
  });

  it("renders global catalog results as one transparent collection", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [
        {
          name: "High Vis",
          global_artist_uid: "artist-global-1",
          entity_uid: "artist-global-1",
        },
      ],
      albums: [
        {
          name: "Blending",
          artist: "High Vis",
          year: "2022",
          has_cover: true,
          global_album_uid: "album-global-1",
          entity_uid: "album-global-1",
        },
      ],
      tracks: [
        {
          title: "Talk For Hours",
          artist: "High Vis",
          album: "Blending",
          globalTrackUid: "track-global-1",
          global_album_uid: "album-global-1",
          entity_uid: "track-global-1",
          album_entity_uid: "album-global-1",
          availability: {
            catalog: true,
            stream: true,
            import: false,
            local: false,
            remote: true,
            healthy: true,
          },
        },
      ],
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=high-vis",
    });

    await waitFor(() => {
      expect(screen.getByText("High Vis")).toBeInTheDocument();
      expect(screen.getAllByText("Blending").length).toBeGreaterThan(0);
      expect(screen.getByText("Talk For Hours")).toBeInTheDocument();
    });
    expect(screen.getByRole("link", { name: "Open High Vis" })).toHaveAttribute(
      "href",
      "/artists/high-vis",
    );
    const links = screen.getAllByRole("link");
    expect(
      links.find(
        (link) => link.getAttribute("href") === "/artists/high-vis/blending",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
  });

  it("links local catalog albums through local human routes even when they have global uids", async () => {
    vi.mocked(api).mockResolvedValue({
      artists: [],
      albums: [
        {
          id: 3,
          name: "Gris Klein",
          artist: "Birds In Row",
          has_cover: true,
          global_album_uid: "785621b5-738e-5922-b6e3-108984976091",
          entity_uid: "904e7879-9549-5f49-81c0-59843a562968",
        },
      ],
      tracks: [],
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=gris-klein",
    });

    await waitFor(() => {
      expect(screen.getByText("Gris Klein")).toBeInTheDocument();
    });
    expect(screen.getByRole("link", { name: /Gris Klein/i })).toHaveAttribute(
      "href",
      "/artists/birds-in-row/gris-klein",
    );
  });

  it("shows matching scenes and labels without the empty state when only entities match", async () => {
    vi.mocked(api).mockImplementation(async (path) => {
      if (path.startsWith("/api/scenes?"))
        return {
          items: [{ slug: "madchester", name: "Madchester", artist_count: 12 }],
          total: 1,
        };
      if (path.startsWith("/api/labels?"))
        return {
          items: [
            { slug: "factory", name: "Factory Records", artist_count: 7 },
          ],
          total: 1,
        };
      return { artists: [], albums: [], tracks: [] };
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=mad",
    });

    expect(
      await screen.findByRole("heading", { name: "Scenes" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Labels" })).toBeInTheDocument();
    expect(screen.getByText("Madchester")).toBeInTheDocument();
    expect(screen.queryByText("No music found")).not.toBeInTheDocument();
    expect(api).toHaveBeenCalledWith(
      "/api/scenes?q=mad&reviewed=true&limit=8",
      "GET",
      undefined,
      expect.any(Object),
    );
  });

  it("places the entity sections after the artists", async () => {
    vi.mocked(api).mockImplementation(async (path) => {
      if (path.startsWith("/api/scenes?"))
        return {
          items: [{ slug: "madchester", name: "Madchester", artist_count: 12 }],
          total: 1,
        };
      if (path.startsWith("/api/labels?")) return { items: [], total: 0 };
      return {
        artists: [{ id: 1, name: "Mad Artist", slug: "mad-artist" }],
        albums: [],
        tracks: [],
      };
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=mad",
    });

    const artists = await screen.findByRole("heading", {
      name: /^Artists \(1\)$/,
    });
    const scenes = await screen.findByRole("heading", { name: "Scenes" });
    expect(
      artists.compareDocumentPosition(scenes) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("keeps the empty state when no entity matches either", async () => {
    vi.mocked(api).mockImplementation(async (path) =>
      path.startsWith("/api/scenes?") || path.startsWith("/api/labels?")
        ? { items: [], total: 0 }
        : { artists: [], albums: [], tracks: [] },
    );

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=imaginary-band",
    });

    expect(await screen.findByText("No music found")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Scenes" }),
    ).not.toBeInTheDocument();
  });

  it("holds the empty state back while the entity search is in flight, then shows it", async () => {
    let resolveEntities!: () => void;
    const entities = new Promise<void>((resolve) => {
      resolveEntities = resolve;
    });
    vi.mocked(api).mockImplementation(async (path) => {
      if (path.startsWith("/api/scenes?") || path.startsWith("/api/labels?")) {
        await entities;
        return { items: [], total: 0 };
      }
      return { artists: [], albums: [], tracks: [] };
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=madchester",
    });

    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(
        "/api/catalog/search?q=madchester&limit=50",
        "GET",
        undefined,
        expect.any(Object),
      ),
    );
    await screen.findByRole("heading", { name: 'Results for "madchester"' });
    expect(screen.queryByText("No music found")).not.toBeInTheDocument();
    expect(screen.getByText("Finding your music...")).toBeInTheDocument();
    const region = screen
      .getByRole("heading", { name: 'Results for "madchester"' })
      .closest("[aria-busy]");
    expect(region).toHaveAttribute("aria-busy", "true");

    resolveEntities();
    expect(await screen.findByText("No music found")).toBeInTheDocument();
    expect(screen.queryByText("Finding your music...")).not.toBeInTheDocument();
    expect(region).toHaveAttribute("aria-busy", "false");
  });

  it("never shows the empty state when the late entity search finds matches", async () => {
    let resolveEntities!: () => void;
    const entities = new Promise<void>((resolve) => {
      resolveEntities = resolve;
    });
    vi.mocked(api).mockImplementation(async (path) => {
      if (path.startsWith("/api/scenes?")) {
        await entities;
        return {
          items: [{ slug: "madchester", name: "Madchester", artist_count: 12 }],
          total: 1,
        };
      }
      if (path.startsWith("/api/labels?")) {
        await entities;
        return { items: [], total: 0 };
      }
      return { artists: [], albums: [], tracks: [] };
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=madchester",
    });

    await screen.findByRole("heading", { name: 'Results for "madchester"' });
    expect(screen.queryByText("No music found")).not.toBeInTheDocument();
    resolveEntities();
    expect(await screen.findByText("Madchester")).toBeInTheDocument();
    expect(screen.queryByText("No music found")).not.toBeInTheDocument();
  });

  it("shows catalog results at once without waiting for the entity search", async () => {
    vi.mocked(api).mockImplementation(async (path) => {
      if (path.startsWith("/api/scenes?") || path.startsWith("/api/labels?"))
        return new Promise(() => undefined);
      return {
        artists: [{ id: 1, name: "Mad Artist", slug: "mad-artist" }],
        albums: [],
        tracks: [],
      };
    });

    renderWithListenProviders(<SearchResults />, {
      path: "/search",
      route: "/search?q=mad",
    });

    expect(await screen.findByText("Mad Artist")).toBeInTheDocument();
  });
});
