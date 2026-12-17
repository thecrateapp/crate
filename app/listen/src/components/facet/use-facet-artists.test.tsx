import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext, type AuthContextValue } from "@/contexts/auth-context";
import { createMockAuthValue } from "@/test/render-with-listen-providers";

const mocks = vi.hoisted(() => ({ useApi: vi.fn() }));
vi.mock("@/hooks/use-api", () => ({ useApi: mocks.useApi }));

import type { FacetSummary } from "./facet-types";
import {
  effectiveFacetArtistFilter,
  useFacetArtistFilter,
  useFacetArtists,
} from "./use-facet-artists";

function summary(overrides: Partial<FacetSummary> = {}): FacetSummary {
  return {
    kind: "scene",
    slug: "madchester",
    window: "90d",
    plays: 12,
    heard_artists: 3,
    total_artists: 20,
    new_artists: 10,
    last_played_at: null,
    ...overrides,
  };
}

function wrapperFor(auth: Partial<AuthContextValue> = {}) {
  const value = createMockAuthValue(auth);
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
    );
  };
}

describe("useFacetArtists", () => {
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

  it("does not fetch for All", () => {
    const { result } = renderHook(
      () => useFacetArtists("scene", "madchester", "all"),
      { wrapper: wrapperFor() },
    );
    expect(mocks.useApi).toHaveBeenCalledWith(null);
    expect(result.current.artists).toBeNull();
    expect(result.current.loading).toBe(false);
  });

  it("fetches the heard list with the slug encoded once", () => {
    renderHook(() => useFacetArtists("label", "r&s/records", "heard"), {
      wrapper: wrapperFor(),
    });
    expect(mocks.useApi).toHaveBeenCalledWith(
      "/api/me/facets/label/r%26s%2Frecords/artists?filter=heard&limit=50",
    );
  });

  it("fetches the new list and returns its items", () => {
    const items = [{ artist_id: 1, name: "Happy Mondays", top_albums: [] }];
    mocks.useApi.mockReturnValue({
      data: items,
      loading: false,
      error: null,
      status: 200,
      refetch: vi.fn(),
    });
    const { result } = renderHook(
      () => useFacetArtists("genre", "shoegaze", "new"),
      { wrapper: wrapperFor() },
    );
    expect(mocks.useApi).toHaveBeenCalledWith(
      "/api/me/facets/genre/shoegaze/artists?filter=new&limit=50",
    );
    expect(result.current.artists).toEqual(items);
  });

  it("skips the request without a signed-in session", () => {
    renderHook(() => useFacetArtists("scene", "madchester", "heard"), {
      wrapper: wrapperFor({ user: null, accessMode: "unauthenticated" }),
    });
    expect(mocks.useApi).toHaveBeenCalledWith(null);
    expect(mocks.useApi).not.toHaveBeenCalledWith(
      expect.stringContaining("/artists"),
    );
  });

  it("returns the read state and refetch of the filtered read", () => {
    const refetch = vi.fn();
    mocks.useApi.mockReturnValue({
      data: null,
      loading: false,
      error: "boom",
      status: 500,
      refetch,
    });
    const { result } = renderHook(
      () => useFacetArtists("scene", "madchester", "new"),
      { wrapper: wrapperFor() },
    );
    expect(result.current.artists).toBeNull();
    expect(result.current.error).toBe("boom");
    result.current.refetch();
    expect(refetch).toHaveBeenCalled();
  });
});

describe("effectiveFacetArtistFilter", () => {
  it("keeps the chosen filter when the control shows it", () => {
    expect(effectiveFacetArtistFilter(summary(), "heard")).toBe("heard");
    expect(effectiveFacetArtistFilter(summary(), "new")).toBe("new");
  });

  it("falls back to All without a summary or without plays", () => {
    expect(effectiveFacetArtistFilter(null, "heard")).toBe("all");
    expect(effectiveFacetArtistFilter(summary({ plays: 0 }), "heard")).toBe(
      "all",
    );
  });

  it("falls back to All when New to you is hidden", () => {
    expect(effectiveFacetArtistFilter(summary({ new_artists: 0 }), "new")).toBe(
      "all",
    );
    expect(
      effectiveFacetArtistFilter(summary({ new_artists: 0 }), "heard"),
    ).toBe("heard");
  });
});

describe("useFacetArtistFilter", () => {
  it("resets to All when the facet changes", () => {
    const { result, rerender } = renderHook(
      ({ slug }) => useFacetArtistFilter("scene", slug, summary()),
      { initialProps: { slug: "madchester" } },
    );
    act(() => result.current.setFilter("heard"));
    expect(result.current.filter).toBe("heard");

    rerender({ slug: "bristol-sound" });
    expect(result.current.filter).toBe("all");
  });

  it("applies the fallback to the stored choice", () => {
    const { result, rerender } = renderHook(
      ({ current }) => useFacetArtistFilter("scene", "madchester", current),
      { initialProps: { current: summary() as FacetSummary | null } },
    );
    act(() => result.current.setFilter("new"));
    rerender({ current: summary({ new_artists: 0 }) });
    expect(result.current.filter).toBe("all");
  });
});
