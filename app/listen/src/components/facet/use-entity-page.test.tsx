import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ useApi: vi.fn() }));
vi.mock("@/hooks/use-api", () => ({ useApi: mocks.useApi }));

import { useEntityPage } from "./use-entity-page";

describe("useEntityPage", () => {
  beforeEach(() => {
    mocks.useApi.mockReset();
    mocks.useApi.mockReturnValue({
      data: null,
      loading: true,
      error: null,
      status: null,
      refetch: vi.fn(),
    });
  });

  it("requests the scene endpoint with a bounded member page", () => {
    renderHook(() => useEntityPage("scene", "bristol-sound"));
    expect(mocks.useApi).toHaveBeenCalledWith(
      "/api/scenes/bristol-sound?limit=50",
    );
  });

  it("requests the label endpoint and encodes the slug", () => {
    renderHook(() => useEntityPage("label", "r&s/records"));
    expect(mocks.useApi).toHaveBeenCalledWith(
      "/api/labels/r%26s%2Frecords?limit=50",
    );
  });

  it("returns the fetch state and refetch from useApi", () => {
    const refetch = vi.fn();
    mocks.useApi.mockReturnValue({
      data: { slug: "x" },
      loading: false,
      error: "boom",
      status: 500,
      refetch,
    });
    const { result } = renderHook(() => useEntityPage("scene", "x"));
    expect(result.current).toEqual({
      data: { slug: "x" },
      loading: false,
      error: "boom",
      status: 500,
      refetch,
    });
  });
});
