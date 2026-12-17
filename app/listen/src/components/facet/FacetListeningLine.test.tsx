import { screen } from "@testing-library/react";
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

function barFill() {
  return screen.getByTestId("facet-listening-bar-fill");
}

describe("FacetListeningLine", () => {
  it("renders the 90-day plays, heard artists and new artists on one line", () => {
    renderWithListenProviders(<FacetListeningLine summary={summary()} />);
    const line = screen.getByTestId("facet-listening-line");
    expect(line).toHaveTextContent("Your listening");
    expect(line).toHaveTextContent("Last 90 days: 12 plays");
    expect(line).toHaveTextContent("3 of 20 artists heard");
    expect(line).toHaveTextContent("10 new to you");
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
    expect(line).toHaveTextContent("Last 90 days: 1 play");
    expect(line).not.toHaveTextContent("1 plays");
    expect(line).toHaveTextContent("1 of 1 artist heard");
    expect(line).toHaveTextContent("1 new to you");
  });

  it("draws the bar as heard over total", () => {
    renderWithListenProviders(<FacetListeningLine summary={summary()} />);
    expect(barFill().style.width).toBe("15%");
    expect(screen.getByTestId("facet-listening-bar")).toHaveAttribute(
      "aria-hidden",
      "true",
    );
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
    expect(barFill().style.width).toBe("100%");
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
    expect(barFill().style.width).toBe("0%");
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
    expect(line).toHaveTextContent("Últimos 90 días: 12 reproducciones");
    expect(line).toHaveTextContent("3 de 20 artistas escuchados");
    expect(line).toHaveTextContent("10 nuevos para ti");
  });
});
