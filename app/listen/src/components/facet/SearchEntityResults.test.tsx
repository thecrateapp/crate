import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router";
import { describe, expect, it } from "vitest";

import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { SearchEntityResults } from "./SearchEntityResults";

const SCENE = {
  slug: "madchester",
  name: "Madchester",
  place: "Manchester",
  country: "GB",
  artist_count: 12,
};
const LABEL = { slug: "factory", name: "Factory Records", artist_count: 1 };

function Location() {
  return <output aria-label="Route">{useLocation().pathname}</output>;
}

function renderResults(props: Parameters<typeof SearchEntityResults>[0]) {
  return renderWithListenProviders(
    <>
      <SearchEntityResults {...props} />
      <Location />
    </>,
    { path: "*", route: "/search?q=mad" },
  );
}

describe("SearchEntityResults", () => {
  it("renders a section per non-empty list", () => {
    renderResults({ scenes: [SCENE], labels: [LABEL] });
    expect(screen.getAllByRole("heading")).toHaveLength(2);
    expect(screen.getByRole("heading", { name: "Scenes" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Labels" })).toBeInTheDocument();
    expect(screen.getByText("12 artists")).toBeInTheDocument();
    expect(screen.getByText("1 artist")).toBeInTheDocument();
    expect(screen.getByText("Scene")).toBeInTheDocument();
    expect(screen.getByText("Label")).toBeInTheDocument();
  });

  it("renders only the scenes section when there are no labels", () => {
    renderResults({ scenes: [SCENE], labels: [] });
    expect(screen.getAllByRole("heading")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Scenes" })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Labels" }),
    ).not.toBeInTheDocument();
  });

  it("renders nothing when both lists are empty", () => {
    const { container } = renderResults({ scenes: [], labels: [] });
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    expect(container.querySelector("section")).toBeNull();
  });

  it("opens the scene page from a tile", async () => {
    renderResults({ scenes: [SCENE], labels: [LABEL] });
    await userEvent.click(screen.getByRole("button", { name: /Madchester/ }));
    expect(screen.getByLabelText("Route")).toHaveTextContent(
      "/scenes/madchester",
    );
  });

  it("opens the label page from a tile", async () => {
    renderResults({ scenes: [SCENE], labels: [LABEL] });
    await userEvent.click(
      screen.getByRole("button", { name: /Factory Records/ }),
    );
    expect(screen.getByLabelText("Route")).toHaveTextContent("/labels/factory");
  });
});
