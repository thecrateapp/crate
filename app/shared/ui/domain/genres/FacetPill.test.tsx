import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { FacetPill, FacetPillRow } from "./FacetPill";

describe("FacetPill", () => {
  it("shows lowercase facet dimension and value with the GenrePill separator", () => {
    const { container } = render(
      <FacetPill
        item={{ dimension: "Origin", slug: "france", name: "France" }}
      />,
    );
    const pill = container.querySelector("[data-slot=facet-pill]");
    expect(pill).toHaveTextContent("origin: france");
    expect(screen.getByText("france")).toHaveClass(
      "crate-facet-pill-value",
      "border-l",
      "border-border-quiet",
    );
    expect(container.querySelector("[data-slot=facet-pill]")).toHaveClass(
      "rounded-full",
      "min-h-8",
      "font-mono",
    );
  });

  it("exposes the dimension and value as real text, not a hidden label", () => {
    const { container } = render(
      <FacetPill item={{ dimension: "era", slug: "1980s", name: "1980s" }} />,
    );
    const pill = container.querySelector("[data-slot=facet-pill]");
    expect(pill).not.toHaveAttribute("aria-label");
    expect(pill?.querySelector("[aria-hidden=true]")).toBeNull();
    expect(screen.getByText(":")).toHaveClass("sr-only");
    expect(screen.getByText("1980s")).toBeVisible();
    // No native browser tooltip: the full text is already visible and read.
    expect(pill).not.toHaveAttribute("title");
  });

  it("renders a bounded row keyed by facet dimension and slug", () => {
    const { container } = render(
      <FacetPillRow
        max={1}
        items={[
          { dimension: "origin", slug: "france", name: "France" },
          { dimension: "era", slug: "1960s", name: "1960s" },
        ]}
      />,
    );
    expect(container.querySelectorAll('[data-slot="facet-pill"]')).toHaveLength(
      1,
    );
  });

  it("says how many facets it left out instead of cutting them silently", () => {
    const { container } = render(
      <FacetPillRow
        max={2}
        items={[
          { dimension: "scene", slug: "madchester", name: "madchester" },
          { dimension: "origin", slug: "uk", name: "UK" },
          { dimension: "era", slug: "1990s", name: "1990s" },
          { dimension: "label", slug: "factory", name: "Factory" },
        ]}
      />,
    );
    expect(container.querySelectorAll('[data-slot="facet-pill"]')).toHaveLength(
      2,
    );
    const overflow = container.querySelector(
      '[data-slot="facet-pill-overflow"]',
    );
    expect(overflow).toHaveTextContent("+2");
    expect(overflow).toHaveTextContent("more facets");
  });

  const crowded = [
    { dimension: "scene", slug: "madchester", name: "madchester" },
    { dimension: "label", slug: "factory", name: "Factory" },
    { dimension: "origin", slug: "uk", name: "UK" },
    { dimension: "era", slug: "1990s", name: "1990s" },
  ];

  it("expands the hidden facets when the overflow marker is pressed", () => {
    const { container } = render(<FacetPillRow max={2} items={crowded} />);
    const toggle = screen.getByRole("button", { name: /\+2 more facets/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(container.querySelectorAll('[data-slot="facet-pill"]')).toHaveLength(
      4,
    );
    expect(screen.getByRole("button", { name: /show fewer facets/i })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("folds the facets back when the expanded row is collapsed", () => {
    const { container } = render(<FacetPillRow max={2} items={crowded} />);
    fireEvent.click(screen.getByRole("button", { name: /\+2 more facets/ }));
    fireEvent.click(screen.getByRole("button", { name: /show fewer facets/i }));
    expect(container.querySelectorAll('[data-slot="facet-pill"]')).toHaveLength(
      2,
    );
    expect(screen.getByRole("button", { name: /\+2 more facets/ })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("links a pill that carries an href and leaves the others plain", () => {
    render(
      <MemoryRouter>
        <FacetPillRow
          max={6}
          items={[
            { dimension: "scene", slug: "madchester", name: "madchester", href: "/scenes/madchester" },
            { dimension: "origin", slug: "uk", name: "UK" },
          ]}
        />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: /scene:\s?madchester/ })).toHaveAttribute(
      "href",
      "/scenes/madchester",
    );
    expect(screen.queryByRole("link", { name: /origin/ })).toBeNull();
  });

  it("shows no overflow marker when every facet fits", () => {
    const { container } = render(
      <FacetPillRow
        max={6}
        items={[{ dimension: "origin", slug: "uk", name: "UK" }]}
      />,
    );
    expect(
      container.querySelector('[data-slot="facet-pill-overflow"]'),
    ).toBeNull();
  });
});
