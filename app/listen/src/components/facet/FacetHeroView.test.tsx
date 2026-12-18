import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { FacetHeroView } from "./FacetHeroView";

describe("FacetHeroView", () => {
  it("shows the eyebrow, subtitle and the name as the heading", () => {
    renderWithListenProviders(
      <FacetHeroView
        name="Madchester"
        eyebrow="Scene"
        subtitle="Manchester, England"
        counts={{ artists: 12, albums: 30, tracks: 400 }}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Madchester" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Scene")).toBeInTheDocument();
    expect(screen.getByText("Manchester, England")).toBeInTheDocument();
    expect(screen.getByText("12 artists")).toBeInTheDocument();
    expect(screen.getByText("30 albums")).toBeInTheDocument();
    expect(screen.getByText("400 tracks")).toBeInTheDocument();
  });

  it("renders only the counts that are present, keeping zero", () => {
    renderWithListenProviders(
      <FacetHeroView name="Empty" counts={{ artists: 0 }} />,
    );
    expect(screen.getByText("0 artists")).toBeInTheDocument();
    expect(screen.queryByText(/album/)).not.toBeInTheDocument();
    expect(screen.queryByText(/track/)).not.toBeInTheDocument();
  });

  it("renders neither eyebrow nor subtitle when they are absent", () => {
    renderWithListenProviders(
      <FacetHeroView name="Plain" counts={{ tracks: 1 }} />,
    );
    expect(screen.getByRole("heading", { name: "Plain" })).toBeInTheDocument();
    expect(screen.queryByText("Scene")).not.toBeInTheDocument();
    expect(screen.queryByText("Manchester, England")).not.toBeInTheDocument();
    expect(screen.getByText("1 track")).toBeInTheDocument();
  });
});
