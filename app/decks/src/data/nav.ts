import type { SiteNavLink } from "@crate-web/components/nav/SiteNav.astro";

// The bar's links, on every page: anchors name the home, so they work from any.
export const NAV_LINKS: SiteNavLink[] = [
  { href: "/smart-mix", label: "Smart Mix" },
  { href: "/library", label: "Library" },
  { href: "/stems", label: "Stems" },
  { href: "/living-with-a-fork", label: "Fork" },
  { href: "/transitions", label: "Transitions" },
  { href: "/controllers", label: "Controllers" },
  { href: "/releases", label: "Releases" },
  { href: "https://cratemusic.app", label: "Crate" },
  { href: "https://docs.cratemusic.app/decks", label: "Docs" },
  { href: "/#download", label: "Download", accent: true },
];
