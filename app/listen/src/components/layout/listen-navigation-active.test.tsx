import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { MobileBottomNav } from "./MobileBottomNav";
import { SidebarNavigation } from "./sidebar/SidebarNavigation";

function highlighted(element: HTMLElement): boolean {
  return (
    element.getAttribute("aria-current") === "page" ||
    element.getAttribute("data-active") === "true"
  );
}

function highlightedLinks(nav: HTMLElement): string[] {
  return within(nav)
    .getAllByRole("link")
    .filter(highlighted)
    .map((link) => link.getAttribute("href") ?? "");
}

const surfaces = [
  {
    name: "desktop sidebar",
    render: (route: string) =>
      renderWithListenProviders(
        <SidebarNavigation expanded onToggleExpanded={() => {}} />,
        { route },
      ),
  },
  {
    name: "mobile bottom nav",
    render: (route: string) =>
      renderWithListenProviders(
        <MobileBottomNav collectionActive={false} hasTrack={false} />,
        { route },
      ),
  },
];

describe.each(surfaces)("Explore highlight in the $name", ({ render }) => {
  it.each([
    "/explore",
    "/genres/hardcore",
    "/genres/post%20hardcore",
    "/scenes/madchester",
    "/labels/factory",
  ])("highlights only Explore on %s", (route) => {
    render(route);
    expect(highlightedLinks(screen.getByRole("navigation"))).toEqual([
      "/explore",
    ]);
  });

  it.each(["/search", "/library", "/genres"])(
    "does not highlight Explore on %s",
    (route) => {
      render(route);
      expect(highlightedLinks(screen.getByRole("navigation"))).not.toContain(
        "/explore",
      );
    },
  );
});
