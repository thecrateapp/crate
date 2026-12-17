import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { useLocation } from "react-router";
import { describe, expect, it, vi } from "vitest";

import type { FacetTileData } from "@/components/facet/facet-types";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { FacetMapSection } from "./HomeFacetMap";

function tile(
  kind: FacetTileData["kind"],
  index: number,
  overrides: Partial<FacetTileData> = {},
): FacetTileData {
  return {
    kind,
    slug: `${kind}-${index}`,
    name: `${kind} ${index}`,
    artist_count: index + 1,
    cover_url: null,
    top_artist_ids: [],
    ...overrides,
  };
}

const MIXED: FacetTileData[] = [
  tile("genre", 1),
  tile("scene", 1),
  tile("label", 1),
  tile("genre", 2),
  tile("scene", 2),
];

function Location() {
  return <output aria-label="Route">{useLocation().pathname}</output>;
}

function renderSection(
  items: FacetTileData[],
  onViewAll: (id: string) => void = vi.fn(),
) {
  let setList: (list: FacetTileData[]) => void = () => {};
  function Harness() {
    const [list, set] = useState(items);
    setList = set;
    return (
      <>
        <FacetMapSection items={list} onViewAll={onViewAll} />
        <Location />
      </>
    );
  }
  const result = renderWithListenProviders(<Harness />, {
    path: "*",
    route: "/",
  });
  return {
    ...result,
    rerenderItems: (list: FacetTileData[]) => act(() => setList(list)),
  };
}

describe("FacetMapSection", () => {
  it("renders nothing for an empty list", () => {
    const { container } = renderSection([]);
    expect(container.querySelector("section")).toBeNull();
    expect(screen.queryByText("Your map")).not.toBeInTheDocument();
  });

  it("shows the first 12 on All", () => {
    const many = Array.from({ length: 20 }, (_, i) => tile("genre", i));
    renderSection(many);
    expect(screen.getByText("genre 0")).toBeInTheDocument();
    expect(screen.getByText("genre 11")).toBeInTheDocument();
    expect(screen.queryByText("genre 12")).not.toBeInTheDocument();
  });

  it("keeps the server order on All", () => {
    renderSection(MIXED);
    const names = screen
      .getAllByRole("button", { name: /(genre|scene|label) \d/ })
      .map((el) => el.textContent ?? "");
    expect(names[0]).toContain("genre 1");
    expect(names[1]).toContain("scene 1");
    expect(names[2]).toContain("label 1");
  });

  it("chip filters by kind and hides chips for absent kinds", async () => {
    renderSection([tile("genre", 1), tile("scene", 1), tile("genre", 2)]);
    const chips = screen.getByRole("radiogroup");
    expect(within(chips).getByRole("radio", { name: "All" })).toBeChecked();
    expect(
      within(chips).queryByRole("radio", { name: "Labels" }),
    ).not.toBeInTheDocument();

    await userEvent.click(within(chips).getByRole("radio", { name: "Genres" }));
    expect(screen.getByText("genre 1")).toBeInTheDocument();
    expect(screen.getByText("genre 2")).toBeInTheDocument();
    expect(screen.queryByText("scene 1")).not.toBeInTheDocument();

    await userEvent.click(within(chips).getByRole("radio", { name: "Scenes" }));
    expect(screen.getByText("scene 1")).toBeInTheDocument();
    expect(screen.queryByText("genre 1")).not.toBeInTheDocument();
  });

  it("a kind chip shows every item of that kind, not only the first 12", async () => {
    const many = [
      ...Array.from({ length: 13 }, (_, i) => tile("genre", i)),
      tile("scene", 1),
    ];
    renderSection(many);
    await userEvent.click(screen.getByRole("radio", { name: "Genres" }));
    expect(screen.getByText("genre 12")).toBeInTheDocument();
  });

  it("chip selection resets when the list changes", async () => {
    const { rerenderItems } = renderSection(MIXED);
    await userEvent.click(screen.getByRole("radio", { name: "Scenes" }));
    expect(screen.queryByText("genre 1")).not.toBeInTheDocument();

    rerenderItems([tile("genre", 1), tile("label", 1)]);

    expect(screen.getByRole("radio", { name: "All" })).toBeChecked();
    expect(screen.getByText("genre 1")).toBeInTheDocument();
    expect(screen.getByText("label 1")).toBeInTheDocument();
    expect(
      screen.queryByRole("radio", { name: "Scenes" }),
    ).not.toBeInTheDocument();

    // The old selection does not come back when the kind returns.
    rerenderItems(MIXED);
    expect(screen.getByRole("radio", { name: "All" })).toBeChecked();
  });

  it('View all calls onViewAll("facet-map")', async () => {
    const onViewAll = vi.fn();
    renderSection(MIXED, onViewAll);
    await userEvent.click(screen.getByRole("button", { name: /view all/i }));
    expect(onViewAll).toHaveBeenCalledWith("facet-map");
  });

  it("tile opens the facet page", async () => {
    renderSection([
      tile("scene", 1, { name: "Madchester", slug: "madchester" }),
    ]);
    await userEvent.click(screen.getByRole("button", { name: /Madchester/ }));
    expect(screen.getByLabelText("Route")).toHaveTextContent(
      "/scenes/madchester",
    );
  });

  it("labels each tile with its kind", () => {
    renderSection(MIXED);
    expect(screen.getAllByText("Genre").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Scene").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Label").length).toBeGreaterThan(0);
  });

  it("labels a near tile as near what you play, and heard tiles by kind", () => {
    renderSection([
      tile("scene", 1, { name: "Madchester", reason: "heard" }),
      tile("scene", 2, { name: "Baggy", reason: "near" }),
    ]);
    const near = screen.getByRole("button", { name: /Baggy/ });
    expect(near).toHaveTextContent("Near what you play");
    expect(near).not.toHaveTextContent("Scene");
    const heard = screen.getByRole("button", { name: /Madchester/ });
    expect(heard).toHaveTextContent("Scene");
    expect(heard).not.toHaveTextContent("Near what you play");
  });
});
