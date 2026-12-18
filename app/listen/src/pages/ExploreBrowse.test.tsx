import { fireEvent, screen } from "@testing-library/react";
import { Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useApi } from "@/hooks/use-api";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";
import { legacyGenreRedirect } from "@/components/explore/explore-navigation";
import { Explore } from "./Explore";
import { Genre } from "./Genre";
vi.mock("@/hooks/use-api", () => ({ useApi: vi.fn() }));
const ready = {
  playlists: [],
  moods: [],
  filters: { genres: [], decades: ["1990s"] },
};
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
function mount(route = "/explore") {
  return renderWithListenProviders(
    <>
      <Explore />
      <Location />
    </>,
    { route, path: "/explore" },
  );
}
function mountGenre(route = "/genres/ambient") {
  return renderWithListenProviders(
    <>
      <Routes>
        <Route path="/genres/:slug" element={<Genre />} />
        <Route path="*" element={null} />
      </Routes>
      <Location />
    </>,
    { route },
  );
}
describe("Explore browse contracts", () => {
  beforeEach(() => vi.mocked(useApi).mockReset());
  it("preserves unrelated query state and hash while opening a decade and returning", () => {
    vi.mocked(useApi).mockImplementation((url) => ({
      data:
        url === "/api/browse/explore-page" ? ready : { items: [], total: 0 },
      loading: false,
      error: null,
      refetch: vi.fn(),
    }));
    mount("/explore?keep=one&keep=two#browse");
    fireEvent.click(screen.getByRole("button", { name: "1990s" }));
    expect(screen.getByLabelText("Location")).toHaveTextContent(
      "?keep=one&keep=two&decade=1990s#browse",
    );
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByLabelText("Location")).toHaveTextContent(
      "?keep=one&keep=two#browse",
    );
  });
  it.each([
    ["/explore", mount],
    ["/explore?decade=1990s", mount],
    ["/explore?playlistCategory=editorial", mount],
    ["/genres/ambient", mountGenre],
  ])(
    "offers retry rather than empty/not-found on a failed read: %s",
    (route, mountRoute) => {
      const refetch = vi.fn();
      vi.mocked(useApi).mockReturnValue({
        data: null,
        loading: false,
        error: "gateway unavailable",
        status: 503,
        refetch,
      });
      mountRoute(route);
      expect(screen.getByRole("alert")).toBeInTheDocument();
      expect(screen.queryByText("Genre not found")).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect(refetch).toHaveBeenCalledTimes(1);
    },
  );
  it("keeps a real missing genre distinct from a retryable failure", () => {
    vi.mocked(useApi).mockReturnValue({
      data: null,
      loading: false,
      error: "not found",
      status: 404,
      refetch: vi.fn(),
    });
    mountGenre("/genres/missing?keep=one#browse");
    expect(screen.getByTestId("error-state")).toHaveAttribute(
      "data-kind",
      "notFound",
    );
    expect(
      screen.queryByRole("button", { name: "Retry" }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByLabelText("Location")).toHaveTextContent("/explore");
  });
  it("opens a related genre on its own page", () => {
    vi.mocked(useApi).mockImplementation((url) => ({
      data:
        url === "/api/browse/explore-page"
          ? ready
          : {
              id: 1,
              name: "Ambient",
              slug: "ambient",
              artists: [],
              albums: [],
              related_genres: [
                {
                  slug: "drone",
                  page_slug: "drone-music",
                  name: "Drone",
                  relation_type: "related",
                  relation_label: "Related",
                  artist_count: 0,
                  album_count: 0,
                },
              ],
            },
      loading: false,
      error: null,
      refetch: vi.fn(),
    }));
    mountGenre("/genres/ambient");
    fireEvent.click(screen.getByRole("button", { name: /Drone/ }));
    expect(screen.getByLabelText("Location")).toHaveTextContent(
      "/genres/drone-music",
    );
  });
  it("renders genre counts with the shared mono role, including zero", () => {
    vi.mocked(useApi).mockImplementation((url) => ({
      data:
        url === "/api/browse/explore-page"
          ? ready
          : {
              id: 1,
              name: "Ambient",
              slug: "ambient",
              artists: [],
              albums: [],
              artist_count: 0,
              album_count: 0,
              track_count: 0,
            },
      loading: false,
      error: null,
      refetch: vi.fn(),
    }));
    mountGenre("/genres/ambient");
    expect(screen.getByText("0 artists")).toHaveClass(
      "font-mono",
      "uppercase",
      "font-normal",
    );
  });
  it("keeps cached landing content visible and offers retry after revalidation fails", () => {
    const refetch = vi.fn();
    vi.mocked(useApi).mockReturnValue({
      data: ready,
      loading: false,
      error: "offline",
      refetch,
    });
    mount();
    expect(screen.getByRole("button", { name: "1990s" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});

describe("legacyGenreRedirect", () => {
  it.each([
    ["?genre=Post Hardcore&keep=1", "#x", "/genres/Post%20Hardcore?keep=1#x"],
    ["?genre=hardcore", "", "/genres/hardcore"],
    ["?genre=a%2Fb&decade=1990s&keep=1", "", "/genres/a%2Fb?keep=1"],
    [
      "?genre=ambient&playlistCategory=editorial&keep=one&keep=two",
      "#browse",
      "/genres/ambient?keep=one&keep=two#browse",
    ],
    ["?genre=", "", null],
    ["?decade=1990s", "", null],
    ["", "", null],
  ])("maps %s%s to %s", (search, hash, expected) => {
    expect(legacyGenreRedirect({ search, hash })).toBe(expected);
  });
});
