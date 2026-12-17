import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext, type AuthContextValue } from "@/contexts/auth-context";
import { createMockAuthValue } from "@/test/render-with-listen-providers";

const mocks = vi.hoisted(() => ({ useApi: vi.fn() }));
vi.mock("@/hooks/use-api", () => ({ useApi: mocks.useApi }));

import { useFacetSummary } from "./use-facet-summary";

const SUMMARY = {
  kind: "scene",
  slug: "madchester",
  window: "90d",
  plays: 12,
  heard_artists: 3,
  total_artists: 20,
  new_artists: 10,
  last_played_at: null,
};

function wrapperFor(auth: Partial<AuthContextValue> = {}) {
  const value = createMockAuthValue(auth);
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
    );
  };
}

describe("useFacetSummary", () => {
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

  it("requests the summary with the slug encoded once", () => {
    renderHook(() => useFacetSummary("label", "r&s/records"), {
      wrapper: wrapperFor(),
    });
    expect(mocks.useApi).toHaveBeenCalledWith(
      "/api/me/facets/label/r%26s%2Frecords/summary",
    );
  });

  it("returns the summary once it loads", () => {
    mocks.useApi.mockReturnValue({
      data: SUMMARY,
      loading: false,
      error: null,
      status: 200,
      refetch: vi.fn(),
    });
    const { result } = renderHook(
      () => useFacetSummary("scene", "madchester"),
      { wrapper: wrapperFor() },
    );
    expect(result.current).toEqual({ summary: SUMMARY, loading: false });
  });

  it("returns no summary when the request fails", () => {
    mocks.useApi.mockReturnValue({
      data: null,
      loading: false,
      error: "Not found",
      status: 404,
      refetch: vi.fn(),
    });
    const { result } = renderHook(() => useFacetSummary("genre", "nope"), {
      wrapper: wrapperFor(),
    });
    expect(result.current.summary).toBeNull();
  });

  it("skips the request without a signed-in session", () => {
    const { result } = renderHook(
      () => useFacetSummary("scene", "madchester"),
      {
        wrapper: wrapperFor({ user: null, accessMode: "unauthenticated" }),
      },
    );
    expect(mocks.useApi).toHaveBeenCalledWith(null);
    expect(result.current).toEqual({ summary: null, loading: false });
  });

  it("skips the request in offline mode", () => {
    renderHook(() => useFacetSummary("scene", "madchester"), {
      wrapper: wrapperFor({ accessMode: "offline" }),
    });
    expect(mocks.useApi).toHaveBeenCalledWith(null);
  });
});
