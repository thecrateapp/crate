import { render, screen } from "@testing-library/react";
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
});
