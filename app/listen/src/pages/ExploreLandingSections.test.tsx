import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import type { FacetTileData } from "@/components/facet/facet-types";
import { useLocation } from "react-router";

import { FacetRooms, MoodBrowseSection } from "./ExploreLandingSections";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  api: vi.fn(),
}));

describe("MoodBrowseSection", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(api).mockReset();
  });

  it("plays a mood without creating its own AudioContext", async () => {
    const audioContext = vi.fn();
    vi.stubGlobal("AudioContext", audioContext);
    vi.mocked(api).mockResolvedValue({
      tracks: [
        {
          id: 7,
          title: "Marea",
          artist: "Costa Norte",
          album: "Luz",
          path: "/music/marea.flac",
        },
      ],
    });
    const playAll = vi.fn();

    renderWithListenProviders(
      <MoodBrowseSection moods={[{ name: "chill", track_count: 12 }]} />,
      { playerActions: { playAll } },
    );
    fireEvent.click(screen.getByRole("button", { name: /chill/i }));

    await waitFor(() => expect(playAll).toHaveBeenCalledTimes(1));
    expect(api).toHaveBeenCalledWith("/api/browse/mood/chill?limit=50");
    expect(audioContext).not.toHaveBeenCalled();
    expect(
      (window as unknown as Record<string, unknown>).__crateAudioCtx,
    ).toBeUndefined();
  });
});

const SCENE: FacetTileData = {
  kind: "scene",
  slug: "madchester",
  name: "Madchester",
  artist_count: 12,
  cover_url: null,
  top_artist_ids: [],
};

const LABEL: FacetTileData = {
  kind: "label",
  slug: "factory-records",
  name: "Factory Records",
  artist_count: 7,
  cover_url: null,
  top_artist_ids: [],
};

function Route() {
  return <output aria-label="Route">{useLocation().pathname}</output>;
}

describe("FacetRooms", () => {
  it("renders a Scenes section with tiles that open /scenes/<slug>", async () => {
    renderWithListenProviders(
      <>
        <FacetRooms kind="scene" tiles={[SCENE]} />
        <Route />
      </>,
      { path: "*", route: "/explore" },
    );

    expect(screen.getByRole("heading", { name: "Scenes" })).toBeInTheDocument();
    expect(screen.getByText("Scene")).toBeInTheDocument();
    expect(screen.getByText("12 artists")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Madchester/ }));
    expect(screen.getByLabelText("Route")).toHaveTextContent(
      "/scenes/madchester",
    );
  });

  it("renders Labels independently", async () => {
    renderWithListenProviders(
      <>
        <FacetRooms kind="label" tiles={[LABEL]} />
        <Route />
      </>,
      { path: "*", route: "/explore" },
    );

    expect(screen.getByRole("heading", { name: "Labels" })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Scenes" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Label")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /Factory Records/ }),
    );
    expect(screen.getByLabelText("Route")).toHaveTextContent(
      "/labels/factory-records",
    );
  });

  it("hides a section when its list is empty or missing", () => {
    const empty = renderWithListenProviders(
      <FacetRooms kind="scene" tiles={[]} />,
    );
    expect(empty.container.querySelector("section")).toBeNull();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    empty.unmount();

    const missing = renderWithListenProviders(
      <FacetRooms kind="label" tiles={undefined} />,
    );
    expect(missing.container.querySelector("section")).toBeNull();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });
});
