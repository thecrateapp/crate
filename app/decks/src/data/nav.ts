import type { SiteNavLink } from "@crate-web/components/nav/SiteNav.astro";

// The bar's anchors, in page order, the same shape as cratemusic.app's bar.
export const NAV_LINKS: SiteNavLink[] = [
  { href: "#what", label: "What it is" },
  { href: "#mixxx", label: "Built on Mixxx" },
  { href: "#crate", label: "Crate" },
  { href: "#download", label: "Download", accent: true },
  { href: "https://github.com/thecrateapp/crate-decks", label: "GitHub" },
];
