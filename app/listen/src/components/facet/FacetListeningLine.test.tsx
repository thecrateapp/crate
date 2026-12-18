import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { FacetListeningLine } from "./FacetListeningLine";
import type { FacetSummary } from "./facet-types";

function summary(overrides: Partial<FacetSummary> = {}): FacetSummary {
  return {
    kind: "scene",
    slug: "madchester",
    window: "90d",
    plays: 12,
    heard_artists: 3,
    total_artists: 20,
    new_artists: 10,
    last_played_at: "2026-12-01T10:00:00+00:00",
    ...overrides,
  };
}

function bar() {
  return screen.getByRole("progressbar", { hidden: true });
}

describe("FacetListeningLine", () => {
  it("renders the 90-day plays, heard artists and new artists on one line", () => {
    renderWithListenProviders(<FacetListeningLine summary={summary()} />);
    const line = screen.getByTestId("facet-listening-line");
    expect(line).toHaveTextContent("Your listening");
    expect(
      within(line).getByText(
        "12 plays and 3 of 20 artists heard in the last 90 days",
      ),
    ).toBeInTheDocument();
    expect(within(line).getByText("10 new to you")).toBeInTheDocument();
  });

  it("keeps the all-time new count out of the 90-day clause", () => {
    renderWithListenProviders(<FacetListeningLine summary={summary()} />);
    const line = screen.getByTestId("facet-listening-line");
    const windowed = within(line).getByText(/in the last 90 days/);
    expect(windowed).not.toHaveTextContent("new to you");
    expect(within(line).getByText("10 new to you")).not.toHaveTextContent(
      "90 days",
    );
    expect(line).not.toHaveTextContent("Last 90 days:");
  });

  it("uses the singular forms", () => {
    renderWithListenProviders(
      <FacetListeningLine
        summary={summary({
          plays: 1,
          heard_artists: 1,
          total_artists: 1,
          new_artists: 1,
        })}
      />,
    );
    const line = screen.getByTestId("facet-listening-line");
    expect(
      within(line).getByText(
        "1 play and 1 of 1 artist heard in the last 90 days",
      ),
    ).toBeInTheDocument();
    expect(within(line).getByText("1 new to you")).toBeInTheDocument();
    expect(bar()).toHaveAccessibleName(
      "1 of 1 artist heard in the last 90 days",
    );
  });

  it("draws the shared progress hairline as heard over total", () => {
    renderWithListenProviders(<FacetListeningLine summary={summary()} />);
    const hairline = bar();
    // The sentence carries the numbers: the bar is hidden from assistive tech.
    expect(screen.getByTestId("facet-listening-bar")).toHaveAttribute(
      "aria-hidden",
      "true",
    );
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(hairline).toHaveClass("crate-progress-hairline");
    expect(hairline).toHaveAccessibleName(
      "3 of 20 artists heard in the last 90 days",
    );
    expect(hairline).toHaveAttribute(
      "aria-valuetext",
      "3 of 20 artists heard in the last 90 days",
    );
    expect(Number(hairline.getAttribute("aria-valuenow"))).toBeCloseTo(15);
  });

  it("clamps a stale heard count to the total", () => {
    renderWithListenProviders(
      <FacetListeningLine
        summary={summary({ heard_artists: 25, total_artists: 20 })}
      />,
    );
    expect(screen.getByTestId("facet-listening-line")).toHaveTextContent(
      "20 of 20 artists heard",
    );
    expect(Number(bar().getAttribute("aria-valuenow"))).toBe(100);
  });

  it("draws an empty bar when the facet has no artists", () => {
    renderWithListenProviders(
      <FacetListeningLine
        summary={summary({
          heard_artists: 0,
          total_artists: 0,
          new_artists: 0,
        })}
      />,
    );
    expect(Number(bar().getAttribute("aria-valuenow"))).toBe(0);
  });

  it("leaves out the new part when every artist has been heard", () => {
    renderWithListenProviders(
      <FacetListeningLine summary={summary({ new_artists: 0 })} />,
    );
    expect(screen.getByTestId("facet-listening-line")).not.toHaveTextContent(
      "new to you",
    );
  });

  it("renders nothing without plays or heard artists", () => {
    renderWithListenProviders(
      <FacetListeningLine summary={summary({ plays: 0, heard_artists: 0 })} />,
    );
    expect(screen.queryByTestId("facet-listening-line")).toBeNull();
  });

  it("renders nothing without a summary", () => {
    renderWithListenProviders(<FacetListeningLine summary={null} />);
    expect(screen.queryByTestId("facet-listening-line")).toBeNull();
  });

  it("translates the line", () => {
    renderWithListenProviders(<FacetListeningLine summary={summary()} />, {
      locale: "es",
    });
    const line = screen.getByTestId("facet-listening-line");
    expect(line).toHaveTextContent("Tu escucha");
    expect(
      within(line).getByText(
        "12 reproducciones y 3 de 20 artistas escuchados en los últimos 90 días",
      ),
    ).toBeInTheDocument();
    expect(within(line).getByText("10 nuevos para ti")).toBeInTheDocument();
  });
});
