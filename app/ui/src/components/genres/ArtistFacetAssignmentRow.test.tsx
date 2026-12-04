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

function renderRow(facets: FacetAssignment[]) {
  return render(
    <MemoryRouter>
      <ArtistFacetAssignmentRow
        name="Basildon Band"
        artistSlug="basildon-band"
        facets={facets}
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
});
