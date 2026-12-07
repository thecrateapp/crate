import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import { GenreFacetsPane } from "./GenreFacetsPane";
import type { InventoryPage, SourcePage } from "./facet-types";

const { useApiMock } = vi.hoisted(() => ({ useApiMock: vi.fn() }));

vi.mock("@/hooks/use-api", () => ({ useApi: useApiMock }));

const inventory: InventoryPage = {
  dimensions: ["era", "scene"],
  items: [
    {
      dimension: "scene",
      slug: "madchester",
      name: "Madchester",
      artist_count: 2,
      hybrid_count: 1,
    },
  ],
  next_offset: null,
};

const sources: SourcePage = {
  items: [
    {
      kind: "artist",
      slug: "happy-mondays",
      name: "Happy Mondays",
      artist_id: 7,
      artist_slug: "happy-mondays",
      canonical_slug: null,
      canonical_name: null,
      revision: "a".repeat(64),
      facets: [
        {
          dimension: "scene",
          slug: "madchester",
          name: "Madchester",
          provenance: "catalog",
          provenance_model: null,
          confidence: "high",
          rationale: "catalog:2026-12-05",
          source_reference: null,
        },
      ],
    },
    {
      kind: "hybrid",
      slug: "baggy",
      name: "baggy",
      artist_id: null,
      artist_slug: null,
      canonical_slug: "indie-dance",
      canonical_name: "Indie dance",
      revision: "b".repeat(64),
      facets: [
        {
          dimension: "scene",
          slug: "madchester",
          name: "Madchester",
          provenance: "hybrid_mapping",
          provenance_model: null,
          confidence: null,
          rationale: null,
          source_reference: "baggy",
        },
      ],
    },
  ],
  next_offset: null,
};

function inventoryUrls(): string[] {
  return useApiMock.mock.calls
    .map(([url]) => url as string | null)
    .filter(
      (url): url is string =>
        typeof url === "string" &&
        url.startsWith("/api/genres/taxonomy/facets?"),
    );
}

function lastInventoryUrl(): string | undefined {
  const urls = inventoryUrls();
  return urls[urls.length - 1];
}

describe("GenreFacetsPane", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useApiMock.mockImplementation((url: string | null) => ({
      data: !url ? null : url.includes("/sources") ? sources : inventory,
      loading: false,
      error: null,
      refetch: vi.fn(),
    }));
  });

  it("filters facet values by source and resets the page", async () => {
    const user = userEvent.setup();
    renderWithAdminProviders(<GenreFacetsPane canCurate />);
    expect(lastInventoryUrl()).not.toContain("provenance=");

    const sourceFilter = screen.getByRole("group", { name: "Filter by source" });
    expect(
      within(sourceFilter).getByRole("button", { name: "All sources" }),
    ).toHaveAttribute("aria-pressed", "true");
    await user.click(
      within(sourceFilter).getByRole("button", { name: "Catalog" }),
    );

    await waitFor(() => {
      const url = new URL(lastInventoryUrl() ?? "", "http://admin.test");
      expect(url.searchParams.get("provenance")).toBe("catalog");
      expect(url.searchParams.get("offset")).toBe("0");
    });
  });

  it("offers the registry tab when the catalog publishes the selected value", () => {
    useApiMock.mockImplementation((url: string | null) => ({
      data: !url
        ? null
        : url.includes("/registry/")
          ? { slug: "madchester" }
          : url.includes("/sources")
            ? sources
            : inventory,
      loading: false,
      error: null,
      refetch: vi.fn(),
    }));
    renderWithAdminProviders(<GenreFacetsPane canCurate />, {
      route: "/genres?facet=scene:madchester",
    });

    expect(screen.getAllByRole("link", { name: "View in Scenes" })).toHaveLength(
      1,
    );
    expect(screen.getByRole("link", { name: "View in Scenes" })).toHaveAttribute(
      "href",
      "/genres?view=scenes&scene=madchester",
    );
  });

  it("does not offer the registry tab for an unpublished value", () => {
    renderWithAdminProviders(<GenreFacetsPane canCurate />, {
      route: "/genres?facet=scene:madchester",
    });

    expect(screen.queryByRole("link", { name: /View in/ })).toBeNull();
  });

  it("keeps catalog assignments read-only while hybrid tags stay editable", () => {
    renderWithAdminProviders(<GenreFacetsPane canCurate />, {
      route: "/genres?facet=scene:madchester",
    });
    const artists = screen.getByRole("list", { name: "Artists" });
    expect(within(artists).getByText("Catalog")).toBeVisible();
    expect(
      within(artists).queryByRole("button", { name: /edit facets/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Edit facets for baggy" }),
    ).toBeVisible();
  });
});
