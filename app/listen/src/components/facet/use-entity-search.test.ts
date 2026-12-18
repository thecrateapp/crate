import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({ api: vi.fn() }));

import { api } from "@/lib/api";

import { useEntitySearch } from "./use-entity-search";

const SCENE = {
  slug: "madchester",
  name: "Madchester",
  place: "Manchester",
  country: "GB",
  artist_count: 12,
};
const LABEL = { slug: "factory", name: "Factory Records", artist_count: 7 };

function answer(path: string) {
  if (path.startsWith("/api/scenes?")) return { items: [SCENE], total: 1 };
  if (path.startsWith("/api/labels?")) return { items: [LABEL], total: 1 };
  return { items: [], total: 0 };
}

describe("useEntitySearch", () => {
  beforeEach(() => {
    vi.mocked(api).mockReset();
    vi.mocked(api).mockImplementation(async (path) => answer(path) as never);
  });

  it("makes no request for a query shorter than two characters", () => {
    const { result } = renderHook(() => useEntitySearch(" m "));
    expect(api).not.toHaveBeenCalled();
    expect(result.current).toMatchObject({ scenes: [], labels: [] });
  });

  it("requests reviewed scenes and labels with limit 8 and returns the items", async () => {
    const { result } = renderHook(() => useEntitySearch("  mad "));
    await waitFor(() => expect(result.current.scenes).toEqual([SCENE]));
    expect(result.current.labels).toEqual([LABEL]);
    const paths = vi.mocked(api).mock.calls.map((call) => call[0]);
    expect(paths).toEqual(
      expect.arrayContaining([
        "/api/scenes?q=mad&reviewed=true&limit=8",
        "/api/labels?q=mad&reviewed=true&limit=8",
      ]),
    );
    expect(paths).toHaveLength(2);
  });

  it("drops entities with no artists", async () => {
    const empty = { slug: "ghost", name: "Ghost", artist_count: 0 };
    const missing = { slug: "none", name: "None" };
    vi.mocked(api).mockImplementation(async (path) => {
      const items = [
        empty,
        missing,
        path.startsWith("/api/scenes?") ? SCENE : LABEL,
      ];
      return { items, total: items.length } as never;
    });
    const { result } = renderHook(() => useEntitySearch("mad"));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.scenes).toEqual([SCENE]);
    expect(result.current.labels).toEqual([LABEL]);
  });

  it("settles with empty lists when every entity is empty", async () => {
    vi.mocked(api).mockImplementation(async () => {
      const items = [{ slug: "ghost", name: "Ghost", artist_count: 0 }];
      return { items, total: 1 } as never;
    });
    const { result } = renderHook(() => useEntitySearch("mad"));
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current).toMatchObject({ scenes: [], labels: [] });
  });

  it("encodes the query once", async () => {
    renderHook(() => useEntitySearch("r&s /records"));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
    expect(vi.mocked(api).mock.calls[0]?.[0]).toBe(
      "/api/scenes?q=r%26s%20%2Frecords&reviewed=true&limit=8",
    );
  });

  it("returns empty lists and does not throw when a request rejects", async () => {
    vi.mocked(api).mockImplementation(async (path) => {
      if (path.startsWith("/api/scenes?")) throw new Error("boom");
      return answer(path) as never;
    });
    const { result } = renderHook(() => useEntitySearch("mad"));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.labels).toEqual([LABEL]));
    expect(result.current.scenes).toEqual([]);
  });

  it("returns empty lists for an unexpected response shape", async () => {
    vi.mocked(api).mockResolvedValue({ artists: [], albums: [] } as never);
    const { result } = renderHook(() => useEntitySearch("mad"));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
    expect(result.current).toMatchObject({ scenes: [], labels: [] });
  });

  it("aborts the previous request when the query changes or on unmount", async () => {
    vi.mocked(api).mockImplementation(() => new Promise(() => undefined));
    const { rerender, unmount } = renderHook(
      ({ query }) => useEntitySearch(query),
      { initialProps: { query: "mad" } },
    );
    const signals = () =>
      vi
        .mocked(api)
        .mock.calls.map((call) => (call[3] as { signal: AbortSignal }).signal);
    const first = signals();
    expect(first.every((signal) => !signal.aborted)).toBe(true);
    rerender({ query: "manc" });
    expect(first.every((signal) => signal.aborted)).toBe(true);
    const second = signals().slice(2);
    expect(second).toHaveLength(2);
    expect(second.every((signal) => !signal.aborted)).toBe(true);
    unmount();
    expect(second.every((signal) => signal.aborted)).toBe(true);
  });

  it("drops stale lists once the query changes", async () => {
    const { result, rerender } = renderHook(
      ({ query }) => useEntitySearch(query),
      { initialProps: { query: "mad" } },
    );
    await waitFor(() => expect(result.current.scenes).toEqual([SCENE]));
    vi.mocked(api).mockImplementation(() => new Promise(() => undefined));
    rerender({ query: "m" });
    expect(result.current).toMatchObject({ scenes: [], labels: [] });
  });

  it("reports settled only once both requests have finished", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    vi.mocked(api).mockImplementation(async (path) => {
      await gate;
      return answer(path) as never;
    });
    const { result, rerender } = renderHook(
      ({ query }) => useEntitySearch(query),
      { initialProps: { query: "mad" } },
    );
    expect(result.current.settled).toBe(false);
    release();
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current.scenes).toEqual([SCENE]);

    vi.mocked(api).mockImplementation(() => new Promise(() => undefined));
    rerender({ query: "manc" });
    expect(result.current.settled).toBe(false);
  });

  it("settles after a failed request", async () => {
    vi.mocked(api).mockRejectedValue(new Error("boom"));
    const { result } = renderHook(() => useEntitySearch("mad"));
    expect(result.current.settled).toBe(false);
    await waitFor(() => expect(result.current.settled).toBe(true));
    expect(result.current).toMatchObject({ scenes: [], labels: [] });
  });

  it("is settled for a query too short to search", () => {
    const { result, rerender } = renderHook(
      ({ query }) => useEntitySearch(query),
      { initialProps: { query: "" } },
    );
    expect(result.current.settled).toBe(true);
    rerender({ query: " m " });
    expect(result.current.settled).toBe(true);
  });
});
