import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router";
import { describe, expect, it } from "vitest";

import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { FacetTile } from "./FacetTile";
import type { FacetTileData } from "./facet-types";

const SCENE: FacetTileData = {
  kind: "scene",
  slug: "madchester",
  name: "Madchester",
  artist_count: 12,
  cover_url: null,
  top_artist_ids: [],
};

function Location() {
  return <output aria-label="Route">{useLocation().pathname}</output>;
}

function renderTile(
  tile: FacetTileData,
  props: { variant?: "room" | "related" } = {},
) {
  return renderWithListenProviders(
    <>
      <FacetTile tile={tile} kicker="Scene" {...props} />
      <Location />
    </>,
    { path: "*", route: "/" },
  );
}

describe("FacetTile", () => {
  it("renders kicker, name and the artist count", () => {
    renderTile(SCENE);
    expect(screen.getByText("Scene")).toBeInTheDocument();
    expect(screen.getByText("Madchester")).toBeInTheDocument();
    expect(screen.getByText("12 artists")).toBeInTheDocument();
  });

  it("hides the count when artist_count is 0", () => {
    renderTile({ ...SCENE, artist_count: 0 });
    expect(screen.getByText("Madchester")).toBeInTheDocument();
    expect(screen.queryByText(/artist/)).not.toBeInTheDocument();
  });

  it("opens /scenes/<slug> with a single encode for a slug containing spaces and ampersands", async () => {
    renderTile({ ...SCENE, slug: "drum & bass" });
    await userEvent.click(screen.getByRole("button", { name: /Madchester/ }));
    expect(screen.getByLabelText("Route")).toHaveTextContent(
      "/scenes/drum%20%26%20bass",
    );
  });

  it("renders the backdrop for a cover and for mosaic ids, none otherwise", () => {
    const none = renderTile(SCENE);
    expect(none.container.querySelectorAll("img")).toHaveLength(0);
    none.unmount();

    const cover = renderTile({
      ...SCENE,
      cover_url: "/api/scenes/madchester/cover?size=640&format=webp",
    });
    expect(cover.container.querySelectorAll("img")).toHaveLength(1);
    cover.unmount();

    const mosaic = renderTile({ ...SCENE, top_artist_ids: [11, 12] });
    expect(mosaic.container.querySelectorAll("img")).toHaveLength(2);
  });

  it("genre kind opens /genres/<slug>", async () => {
    renderTile({ ...SCENE, kind: "genre", slug: "shoegaze", name: "Shoegaze" });
    await userEvent.click(screen.getByRole("button", { name: /Shoegaze/ }));
    expect(screen.getByLabelText("Route")).toHaveTextContent(
      "/genres/shoegaze",
    );
  });

  it("passes the room variant to the tile", () => {
    const { container } = renderTile(SCENE, { variant: "room" });
    expect(container.querySelector("[data-variant='room']")).not.toBeNull();
  });
});
