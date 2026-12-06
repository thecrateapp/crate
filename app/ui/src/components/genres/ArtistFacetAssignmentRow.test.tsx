import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { ArtistFacetAssignmentRow } from "./ArtistFacetAssignmentRow";
import { assignmentKey, type FacetAssignment } from "./facet-types";

function assignment(overrides: Partial<FacetAssignment>): FacetAssignment {
  return {
    dimension: "era",
    slug: "1980s",
    name: "1980s",
    provenance: "manual",
    provenance_model: null,
    confidence: null,
    rationale: null,
    source_reference: null,
    ...overrides,
  };
}

const aiFacet = assignment({
  provenance: "ai_inference",
  provenance_model: "model-a",
  confidence: "high",
  rationale: "Formed in 1983.",
});
const hybridFacet = assignment({
  provenance: "hybrid_tag",
  source_reference: "80s-hardcore",
});

const catalogFacet = assignment({
  provenance: "catalog",
  confidence: "medium",
  rationale: "catalog:2026-12-05",
});

function renderRow(facets: FacetAssignment[], canManageCatalog = false) {
  return render(
    <MemoryRouter>
      <ArtistFacetAssignmentRow
        name="Basildon Band"
        artistSlug="basildon-band"
        facets={facets}
        canManageCatalog={canManageCatalog}
      />
    </MemoryRouter>,
  );
}

describe("ArtistFacetAssignmentRow", () => {
  it("keys assignments by facet, provenance and source", () => {
    expect(assignmentKey(aiFacet)).toBe("era:1980s:ai_inference:");
    expect(assignmentKey(hybridFacet)).toBe(
      "era:1980s:hybrid_tag:80s-hardcore",
    );
  });

  it("expands one provenance at a time and keeps it when the order changes", () => {
    const { rerender } = renderRow([aiFacet, hybridFacet]);
    const [aiToggle, hybridToggle] = screen.getAllByRole("button", {
      name: "Show provenance details for Basildon Band",
    });
    if (!aiToggle || !hybridToggle) throw new Error("Missing toggles");

    fireEvent.click(hybridToggle);
    expect(hybridToggle).toHaveAttribute("aria-expanded", "true");
    expect(aiToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("80s hardcore")).toBeVisible();
    expect(screen.queryByText("Formed in 1983.")).not.toBeInTheDocument();

    rerender(
      <MemoryRouter>
        <ArtistFacetAssignmentRow
          name="Basildon Band"
          artistSlug="basildon-band"
          facets={[hybridFacet, aiFacet]}
        />
      </MemoryRouter>,
    );
    // The hybrid assignment stays open after it moves to the first position.
    expect(screen.getByText("80s hardcore")).toBeVisible();
    expect(screen.queryByText("Formed in 1983.")).not.toBeInTheDocument();
    const [firstToggle] = screen.getAllByRole("button", {
      name: "Hide provenance details for Basildon Band",
    });
    expect(firstToggle).toHaveAttribute("aria-controls");
    const details = document.getElementById(
      firstToggle?.getAttribute("aria-controls") ?? "",
    );
    expect(details).toHaveTextContent(
      "Derived from the artist’s original hybrid tag",
    );
  });

  it("shows catalog values with their own badge, confidence and a read-only note", () => {
    renderRow([hybridFacet, catalogFacet], true);
    expect(screen.getByText("Catalog")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: /remove|edit/i }),
    ).not.toBeInTheDocument();

    const [, catalogToggle] = screen.getAllByRole("button", {
      name: "Show provenance details for Basildon Band",
    });
    if (!catalogToggle) throw new Error("Missing catalog toggle");
    fireEvent.click(catalogToggle);
    const details = document.getElementById(
      catalogToggle.getAttribute("aria-controls") ?? "",
    );
    expect(details).toHaveTextContent("Derived from the music catalog");
    expect(details).toHaveTextContent("medium");
    expect(details).toHaveTextContent("catalog:2026-12-05");
    expect(details).toHaveTextContent("Read-only here");
    expect(screen.getByRole("link", { name: "Crate Brain" })).toHaveAttribute(
      "href",
      "/brain?view=artist-facets",
    );
  });

  it("omits the Crate Brain link without catalog access", () => {
    renderRow([catalogFacet]);
    fireEvent.click(
      screen.getByRole("button", {
        name: "Show provenance details for Basildon Band",
      }),
    );
    expect(screen.getByText(/Read-only here/)).toBeVisible();
    expect(
      screen.queryByRole("link", { name: "Crate Brain" }),
    ).not.toBeInTheDocument();
  });
});
