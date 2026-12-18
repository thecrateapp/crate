import { fireEvent, screen } from "@testing-library/react";
import { Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useApi } from "@/hooks/use-api";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { Explore } from "./Explore";

vi.mock("@/hooks/use-api", () => ({
  useApi: vi.fn(),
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

function Location() {
  const location = useLocation();
  return (
    <output aria-label="Location">
      {location.pathname}
      {location.search}
      {location.hash}
    </output>
  );
}

function renderExplore(route: string) {
  return renderWithListenProviders(
    <>
      <Routes>
        <Route path="/explore" element={<Explore />} />
        <Route path="*" element={null} />
      </Routes>
      <Location />
    </>,
    { route },
  );
}

describe("Explore", () => {
  beforeEach(() => {
    vi.mocked(useApi).mockReset();
  });

  it("does not request Home discovery by default", () => {
    vi.mocked(useApi).mockReturnValue({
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
    });

    renderWithListenProviders(<Explore />, {
      route: "/explore",
      path: "/explore",
    });

    expect(useApi).toHaveBeenCalledWith("/api/browse/explore-page");
    expect(useApi).toHaveBeenCalledTimes(1);
    expect(useApi).not.toHaveBeenCalledWith(
      "/api/me/home/discovery",
      expect.anything(),
      expect.anything(),
      expect.anything(),
    );
  });

  it("loads decade details from the canonical catalog", () => {
    vi.mocked(useApi).mockReturnValue({
      data: { items: [], total: 0, page: 1, per_page: 50 },
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Explore />, {
      route: "/explore?decade=1990s",
      path: "/explore",
    });

    expect(useApi).toHaveBeenCalledWith(
      "/api/catalog/artists?decade=1990s&per_page=50",
    );
  });

  it("renders stronger feature cards and genre room editorial copy", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        playlists: [],
        moods: [],
        filters: {
          genres: [
            {
              name: "Mathcore",
              count: 12,
              description: "Angular hardcore, odd meters and controlled chaos.",
              top_artists: ["Converge", "Botch", "The Dillinger Escape Plan"],
              cover_url: "/api/genres/mathcore/cover",
            },
          ],
          decades: [],
          formats: [],
          moods: [],
        },
      },
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Explore />, {
      route: "/explore",
      path: "/explore",
    });

    expect(
      screen.getByText("Start from a track, artist, album or genre."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Find the route between scenes, artists and records."),
    ).toBeInTheDocument();
    expect(
      screen
        .getByText("Start from a track, artist, album or genre.")
        .closest('[data-slot="card"]'),
    ).toHaveAttribute("data-slot", "card");
    expect(screen.getByText("Mathcore").closest("article")).toHaveAttribute(
      "data-slot",
      "card",
    );
    expect(screen.getByText("Mathcore").closest("button")).toBeInTheDocument();
    expect(
      screen.getByText("Angular hardcore, odd meters and controlled chaos."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Scene")).toBeNull();
    expect(screen.queryByText("12 artists indexed")).toBeNull();
  });

  it("both hidden when the payload predates the keys", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        playlists: [],
        moods: [],
        filters: {
          genres: [{ name: "Mathcore", count: 12 }],
          decades: [],
          formats: [],
          moods: [],
        },
      },
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Explore />, {
      route: "/explore",
      path: "/explore",
    });

    expect(screen.getByText("Genre rooms")).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Scenes" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Labels" }),
    ).not.toBeInTheDocument();
  });

  it("sections sit after the genre rooms", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        playlists: [],
        moods: [],
        scenes: [
          {
            kind: "scene",
            slug: "madchester",
            name: "Madchester",
            artist_count: 12,
            cover_url: null,
            top_artist_ids: [],
          },
        ],
        labels: [
          {
            kind: "label",
            slug: "factory-records",
            name: "Factory Records",
            artist_count: 7,
            cover_url: null,
            top_artist_ids: [],
          },
        ],
        filters: {
          genres: [{ name: "Mathcore", count: 12 }],
          decades: [],
          formats: [],
          moods: [],
        },
      },
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Explore />, {
      route: "/explore",
      path: "/explore",
    });

    const genres = screen.getByText("Genre rooms");
    const scenes = screen.getByRole("heading", { name: "Scenes" });
    const labels = screen.getByRole("heading", { name: "Labels" });
    expect(
      genres.compareDocumentPosition(scenes) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      scenes.compareDocumentPosition(labels) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("renders the Just landed rail from the Explore payload", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        playlists: [],
        moods: [],
        recent_global_artists: [
          {
            id: 12,
            name: "Rival Schools",
            album_count: 2,
            track_count: 20,
            has_photo: false,
          },
        ],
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
    });

    renderWithListenProviders(<Explore />, {
      route: "/explore",
      path: "/explore",
    });

    expect(screen.getByText("Just landed")).toBeInTheDocument();
    expect(screen.getAllByText("Rival Schools")).not.toHaveLength(0);
  });

  it("localizes the Explore landing sections", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        playlists: [],
        moods: [],
        filters: {
          genres: [
            {
              name: "Mathcore",
              count: 12,
              description: "Angular hardcore, odd meters and controlled chaos.",
              top_artists: ["Converge"],
              cover_url: "/api/genres/mathcore/cover",
            },
          ],
          decades: ["1990s"],
          formats: [],
          moods: [],
        },
      },
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Explore />, {
      route: "/explore",
      path: "/explore",
      locale: "es",
    });

    expect(
      screen.getByRole("heading", { name: "Explorar" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Empieza desde una canción, artista, álbum o género."),
    ).toBeInTheDocument();
    expect(screen.getByText("Salas de género")).toBeInTheDocument();
    expect(screen.getByText("Túneles temporales")).toBeInTheDocument();
    expect(screen.getByText("Sala de género")).toBeInTheDocument();
  });

  it("opens the genre page using the backend-provided genre slug", () => {
    vi.mocked(useApi).mockImplementation((url: string | null) => ({
      data:
        url === "/api/browse/explore-page"
          ? {
              playlists: [],
              moods: [],
              filters: {
                genres: [
                  {
                    name: "Punk/Hardcore",
                    slug: "punk-hardcore",
                    count: 4,
                    top_artists: ["Converge"],
                    cover_url:
                      "/api/genres/punk-hardcore/cover?size=640&format=webp",
                  },
                ],
                decades: [],
                formats: [],
                moods: [],
              },
            }
          : null,
      loading: false,
      error: null,
      refetch: vi.fn(),
    }));

    renderExplore("/explore");

    fireEvent.click(
      screen.getByText("Punk/Hardcore").closest("button") as HTMLElement,
    );

    expect(screen.getByLabelText("Location")).toHaveTextContent(
      "/genres/punk-hardcore",
    );
  });

  it("redirects /explore?genre=hardcore to /genres/hardcore", () => {
    vi.mocked(useApi).mockReturnValue({
      data: null,
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderExplore("/explore?genre=hardcore");

    expect(screen.getByLabelText("Location")).toHaveTextContent(
      "/genres/hardcore",
    );
  });

  it("keeps the Explore landing for a blank genre param", () => {
    vi.mocked(useApi).mockReturnValue({
      data: null,
      loading: true,
      error: null,
      refetch: vi.fn(),
    });

    renderExplore("/explore?genre=");

    expect(screen.getByLabelText("Location")).toHaveTextContent("/explore");
  });
});
