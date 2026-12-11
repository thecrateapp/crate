import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FacetDuplicateReviewDialog } from "./FacetDuplicateReviewDialog";
import type { DuplicatePage, FacetValue } from "./facet-types";

const { apiMock, useApiMock, toastSuccess } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  useApiMock: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock("sonner", () => ({ toast: { success: toastSuccess } }));
vi.mock("@/hooks/use-api", () => ({ useApi: useApiMock }));
vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message);
    }
  },
  api: apiMock,
}));

function value(slug: string, name: string): FacetValue {
  return {
    dimension: "scene",
    slug,
    name,
    artist_count: 3,
    hybrid_count: 0,
  };
}

const page: DuplicatePage = {
  items: [
    {
      dimension: "scene",
      left: value("dc-hardcore", "DC Hardcore"),
      right: value("d-c-hardcore", "D.C. Hardcore"),
      similarity: 0.92,
    },
  ],
};

describe("FacetDuplicateReviewDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useApiMock.mockReturnValue({
      data: page,
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    apiMock.mockResolvedValue({});
  });

  it("chooses the canonical value with filter chips and merges into it", async () => {
    const onMerged = vi.fn();
    render(
      <FacetDuplicateReviewDialog onClose={vi.fn()} onMerged={onMerged} />,
    );

    fireEvent.click(
      screen.getByRole("button", {
        name: "Review DC Hardcore and D.C. Hardcore",
      }),
    );

    const group = screen.getByRole("group", {
      name: "Canonical facet value to keep",
    });
    expect(group.querySelectorAll('[data-slot="chip"]')).toHaveLength(2);
    expect(screen.queryByRole("combobox")).toBeNull();
    const left = screen.getByRole("button", { name: "DC Hardcore" });
    const right = screen.getByRole("button", { name: "D.C. Hardcore" });
    expect(right).toHaveAttribute("aria-pressed", "true");
    expect(left).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(left);
    expect(left).toHaveAttribute("aria-pressed", "true");
    expect(right).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(
      screen.getByRole("button", { name: "Merge into DC Hardcore" }),
    );

    await waitFor(() =>
      expect(onMerged).toHaveBeenCalledWith("scene", "dc-hardcore"),
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/api/genres/taxonomy/facets/merge",
      "POST",
      {
        dimension: "scene",
        source_slug: "d-c-hardcore",
        target_slug: "dc-hardcore",
      },
    );
    expect(toastSuccess).toHaveBeenCalledWith(
      "D.C. Hardcore now points to DC Hardcore",
    );
  });
});
