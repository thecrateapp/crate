import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import {
  catalogFacetsUrls,
  type CatalogFacetSuppression,
} from "@/lib/catalog-facets";
import { CatalogSuppressionsPanel } from "./CatalogSuppressionsPanel";

const { useApiMock, clearMock, refetchMock } = vi.hoisted(() => ({
  useApiMock: vi.fn(),
  clearMock: vi.fn(),
  refetchMock: vi.fn(),
}));

vi.mock("@/hooks/use-api", () => ({ useApi: useApiMock }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/lib/catalog-facets", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/catalog-facets")>()),
  clearCatalogFacetSuppression: clearMock,
}));

const items: CatalogFacetSuppression[] = [
  {
    dimension: "origin",
    slug: "madchester",
    mode: "hidden",
    min_confidence: null,
    reason: "Not a real scene",
    created_by: 3,
    created_at: "2026-12-06T10:00:00Z",
    affected_artists: 12,
  },
  {
    dimension: "label",
    slug: "factory",
    mode: "min_confidence",
    min_confidence: "high",
    reason: "Reissue noise",
    created_by: null,
    created_at: "2026-12-05T10:00:00Z",
    affected_artists: 4,
  },
];

function setList(data: { items: CatalogFacetSuppression[] } | null) {
  useApiMock.mockImplementation((url: string | null) =>
    url === catalogFacetsUrls.suppressions
      ? { data, loading: false, error: null, refetch: refetchMock }
      : { data: null, loading: false, error: null, refetch: vi.fn() },
  );
}

beforeEach(() => {
  useApiMock.mockReset();
  clearMock.mockReset();
  refetchMock.mockReset();
  clearMock.mockResolvedValue({
    batch_id: 10,
    turned_active: 12,
    turned_inactive: 0,
  });
  setList({ items });
});

describe("CatalogSuppressionsPanel", () => {
  it("lists the reason, the mode and the artists affected", () => {
    renderWithAdminProviders(<CatalogSuppressionsPanel />);

    const row = screen.getByRole("row", { name: /madchester/ });
    expect(within(row).getByText("Not a real scene")).toBeInTheDocument();
    expect(within(row).getByText("Hidden")).toBeInTheDocument();
    expect(within(row).getByText("12")).toBeInTheDocument();
    const other = screen.getByRole("row", { name: /factory/ });
    expect(within(other).getByText("Only high confidence")).toBeInTheDocument();
  });

  it("says so when nothing is suppressed", () => {
    setList({ items: [] });
    renderWithAdminProviders(<CatalogSuppressionsPanel />);
    expect(
      screen.getByText(/No catalog values are suppressed/),
    ).toBeInTheDocument();
  });

  it("undo asks for confirmation and calls DELETE", async () => {
    const user = userEvent.setup();
    renderWithAdminProviders(<CatalogSuppressionsPanel />);

    await user.click(
      within(screen.getByRole("row", { name: /madchester/ })).getByRole(
        "button",
        { name: /Undo/ },
      ),
    );
    expect(clearMock).not.toHaveBeenCalled();

    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Undo suppression",
      }),
    );
    await waitFor(() =>
      expect(clearMock).toHaveBeenCalledWith("origin", "madchester"),
    );
    await waitFor(() => expect(refetchMock).toHaveBeenCalled());
  });

  it("hides the undo buttons without library.metadata.write", () => {
    renderWithAdminProviders(<CatalogSuppressionsPanel />, {
      auth: {
        hasCapability: vi.fn((c: string) => c !== "library.metadata.write"),
      },
    });
    expect(
      screen.queryByRole("button", { name: /Undo/ }),
    ).not.toBeInTheDocument();
  });
});
