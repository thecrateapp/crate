import { act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ItemActionMenuEntry } from "@/components/actions/ItemActionMenu";
import { startShapedRadio } from "@/lib/radio";
import { openShareSheet } from "@/lib/social-share";
import {
  createMockTrack,
  renderWithListenProviders,
} from "@/test/render-with-listen-providers";

import { useFacetPageActions } from "./use-facet-page-actions";

const viewportState = vi.hoisted(() => ({ isDesktop: false }));
const notify = vi.hoisted(() => ({
  info: vi.fn(),
  error: vi.fn(),
  success: vi.fn(),
}));

vi.mock("@/lib/radio", () => ({ startShapedRadio: vi.fn() }));
vi.mock("@crate/ui/lib/notify", () => ({ notify }));
vi.mock("@/lib/social-share", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/social-share")>()),
  openShareSheet: vi.fn(() => true),
}));
vi.mock("@crate/ui/lib/use-breakpoint", () => ({
  useIsDesktop: () => viewportState.isDesktop,
}));

type Actions = ReturnType<typeof useFacetPageActions>;

function renderActions(
  props: Parameters<typeof useFacetPageActions>[0] = {
    kind: "scene",
    slug: "madchester",
    name: "Madchester",
    imageUrl: null,
  },
) {
  const result: { current: Actions | null } = { current: null };
  function Harness() {
    result.current = useFacetPageActions(props);
    return null;
  }
  const rendered = renderWithListenProviders(<Harness />);
  return { result, ...rendered };
}

function actions(result: { current: Actions | null }): Actions {
  if (!result.current) throw new Error("hook did not render");
  return result.current;
}

function menuKeys(entries: ItemActionMenuEntry[]) {
  return entries.map((entry) => entry.key);
}

describe("useFacetPageActions", () => {
  beforeEach(() => {
    viewportState.isDesktop = false;
    vi.mocked(startShapedRadio).mockReset();
    vi.mocked(openShareSheet).mockClear();
    notify.info.mockReset();
    notify.error.mockReset();
    notify.success.mockReset();
  });

  it("starts the facet radio for the kind and slug and plays it", async () => {
    const track = createMockTrack();
    const source = { type: "radio" as const, name: "Madchester Radio" };
    vi.mocked(startShapedRadio).mockResolvedValue({
      sessionId: "s1",
      seedLabel: "Madchester",
      tracks: [track],
      source,
    });
    const { result, playerActionsValue } = renderActions();

    await act(() => actions(result).playRadio());

    expect(startShapedRadio).toHaveBeenCalledWith(
      "seeded",
      "facet",
      "scene:madchester",
    );
    expect(playerActionsValue.playAll).toHaveBeenCalledWith([track], 0, source);
    expect(notify.info).not.toHaveBeenCalled();
  });

  it.each([
    {
      kind: "scene" as const,
      slug: "madchester",
      name: "Madchester",
      seedLabel: "scene: Madchester",
    },
    {
      kind: "label" as const,
      slug: "factory-records",
      name: "Factory Records",
      seedLabel: "label: Factory Records",
    },
  ])(
    "names the $kind radio after the page, without the seed prefix",
    async ({ kind, slug, name, seedLabel }) => {
      const track = createMockTrack();
      const radio = { seedType: "facet" as const, seedId: `${kind}:${slug}` };
      vi.mocked(startShapedRadio).mockResolvedValue({
        sessionId: "s1",
        seedLabel,
        tracks: [track],
        source: { type: "radio", name: `${seedLabel} Radio`, radio },
      });
      const { result, playerActionsValue } = renderActions({
        kind,
        slug,
        name,
        imageUrl: null,
      });

      await act(() => actions(result).playRadio());

      const source = vi.mocked(playerActionsValue.playAll).mock.calls[0]?.[2];
      expect(source).toEqual({ type: "radio", name: `${name} Radio`, radio });
      expect(source?.name).not.toMatch(/scene:|label:/);
    },
  );

  it("tells the listener when the radio has no tracks", async () => {
    vi.mocked(startShapedRadio).mockResolvedValue({
      sessionId: "s1",
      seedLabel: "Madchester",
      tracks: [],
      source: { type: "radio", name: "Madchester Radio" },
    });
    const { result, playerActionsValue } = renderActions();

    await act(() => actions(result).playRadio());

    expect(notify.info).toHaveBeenCalledWith(
      "Scene radio is not available yet",
    );
    expect(playerActionsValue.playAll).not.toHaveBeenCalled();
  });

  it("treats a missing radio as unavailable", async () => {
    vi.mocked(startShapedRadio).mockResolvedValue(null);
    const { result } = renderActions();

    await act(() => actions(result).playRadio());

    expect(notify.info).toHaveBeenCalledWith(
      "Scene radio is not available yet",
    );
  });

  it("reports a failed radio start", async () => {
    vi.mocked(startShapedRadio).mockRejectedValue(new Error("boom"));
    const { result } = renderActions();

    await act(() => actions(result).playRadio());

    expect(notify.error).toHaveBeenCalledWith("Failed to start scene radio");
    expect(actions(result).startingRadio).toBe(false);
  });

  it("puts share in the menu on mobile", () => {
    const { result } = renderActions();

    expect(menuKeys(actions(result).menuActions)).toEqual([
      "share",
      "copy-link",
    ]);
  });

  it("keeps only copy link in the menu on desktop", () => {
    viewportState.isDesktop = true;
    const { result } = renderActions();

    expect(menuKeys(actions(result).menuActions)).toEqual(["copy-link"]);
  });

  it("opens the share sheet with the scene kind and page link", () => {
    const { result } = renderActions();

    act(() => actions(result).share());

    expect(openShareSheet).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "scene",
        title: "Madchester",
        subtitle: "Scene",
        url: expect.stringMatching(/\/scenes\/madchester$/),
      }),
    );
  });

  it("copies the public page link", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    const { result } = renderActions();
    const copy = actions(result).menuActions.find(
      (entry) => entry.key === "copy-link",
    );
    if (!copy || !("onSelect" in copy)) throw new Error("no copy link entry");

    await act(async () => {
      await copy.onSelect();
    });

    expect(writeText).toHaveBeenCalledWith(
      expect.stringMatching(/\/scenes\/madchester$/),
    );
    expect(notify.success).toHaveBeenCalledWith("Link copied");
  });
});
