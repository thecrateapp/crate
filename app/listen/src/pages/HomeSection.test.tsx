import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useApi } from "@/hooks/use-api";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { HomeSection } from "./HomeSection";

vi.mock("@/hooks/use-api", () => ({
  useApi: vi.fn(),
}));

function renderSection(sectionId: string) {
  return renderWithListenProviders(<HomeSection />, {
    path: "/home/section/:sectionId",
    route: `/home/section/${sectionId}`,
  });
}

describe("HomeSection", () => {
  beforeEach(() => {
    vi.mocked(useApi).mockReset();
  });

  it("renders the see-all grid for facet-map and unknown ids still show the not-found state", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        id: "facet-map",
        title: "Your map",
        subtitle: "Where your listening lives.",
        items: [
          {
            kind: "genre",
            slug: "post-punk",
            name: "Post-punk",
            artist_count: 31,
            cover_url: null,
            top_artist_ids: [],
          },
          {
            kind: "scene",
            slug: "madchester",
            name: "Madchester",
            artist_count: 12,
            cover_url: null,
            top_artist_ids: [],
          },
          {
            kind: "label",
            slug: "factory-records",
            name: "Factory Records",
            artist_count: 9,
            cover_url: null,
            top_artist_ids: [],
          },
        ],
      },
      loading: false,
      error: null,
      status: 200,
      refetch: vi.fn(),
    });

    const { unmount } = renderSection("facet-map");

    expect(vi.mocked(useApi).mock.calls[0]?.[0]).toBe(
      "/api/me/home/sections/facet-map?limit=42",
    );
    expect(
      screen.getByRole("heading", { name: "Your map" }),
    ).toBeInTheDocument();
    const grid = screen.getByTestId("media-grid");
    expect(
      within(grid).getByRole("button", { name: /Post-punk/ }),
    ).toBeInTheDocument();
    expect(within(grid).getByText("Genre")).toBeInTheDocument();
    expect(within(grid).getByText("Scene")).toBeInTheDocument();
    expect(within(grid).getByText("Label")).toBeInTheDocument();
    expect(within(grid).getByText("12 artists")).toBeInTheDocument();
    unmount();

    vi.mocked(useApi).mockReturnValue({
      data: null,
      loading: false,
      error: "404",
      status: 404,
      refetch: vi.fn(),
    });
    renderSection("nope");
    expect(screen.getByText("Section not found")).toBeInTheDocument();
  });

  it("titles the facet map from the catalog, not the server strings", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        id: "facet-map",
        title: "Server English title",
        subtitle: "Server English subtitle",
        items: [],
      },
      loading: false,
      error: null,
      status: 200,
      refetch: vi.fn(),
    });

    renderSection("facet-map");

    expect(
      screen.getByRole("heading", { name: "Your map" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Genres, scenes and labels, drawn from what you play."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Server English title")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Server English subtitle"),
    ).not.toBeInTheDocument();
  });

  it("shows the map empty state when the section has no items", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        id: "facet-map",
        title: "Your map",
        subtitle: "",
        items: [],
      },
      loading: false,
      error: null,
      status: 200,
      refetch: vi.fn(),
    });

    renderSection("facet-map");

    expect(screen.getByText(/map will start to fill in/i)).toBeInTheDocument();
  });

  it("labels near tiles in the see-all grid", () => {
    vi.mocked(useApi).mockReturnValue({
      data: {
        id: "facet-map",
        title: "Your map",
        subtitle: "",
        items: [
          {
            kind: "scene",
            slug: "madchester",
            name: "Madchester",
            artist_count: 12,
            cover_url: null,
            top_artist_ids: [],
            reason: "heard",
          },
          {
            kind: "scene",
            slug: "baggy",
            name: "Baggy",
            artist_count: 4,
            cover_url: null,
            top_artist_ids: [],
            reason: "near",
          },
        ],
      },
      loading: false,
      error: null,
      status: 200,
      refetch: vi.fn(),
    });

    renderSection("facet-map");

    const grid = screen.getByTestId("media-grid");
    expect(
      within(grid).getByRole("button", { name: /Baggy/ }),
    ).toHaveTextContent("Near what you play");
    expect(
      within(grid).getByRole("button", { name: /Madchester/ }),
    ).toHaveTextContent("Scene");
  });
});
