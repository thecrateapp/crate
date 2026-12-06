import type { ComponentType } from "react";

import { CRATE_BRAIN_PATH } from "@/lib/crate-brain";

import { ArtistFacetsSection } from "./artist-facets/ArtistFacetsSection";

/**
 * The Crate Brain page's sections, one per integrated capability. The
 * capability list itself comes from the API (`/api/admin/brain/status`);
 * integrating another part of the catalog adds an entry here and its
 * component, and the page grows a tab for it.
 */
export interface BrainSection {
  /** The API capability key this section manages. */
  capability: string;
  /** The `?view=` value and tab value. */
  view: string;
  label: string;
  Component: ComponentType;
}

export const BRAIN_SECTIONS: readonly BrainSection[] = [
  {
    capability: "artist_facets",
    view: "artist-facets",
    label: "Artist facets",
    Component: ArtistFacetsSection,
  },
];

export function sectionFor(capability: string): BrainSection | undefined {
  return BRAIN_SECTIONS.find((section) => section.capability === capability);
}

export function sectionHref(section: BrainSection): string {
  return `${CRATE_BRAIN_PATH}?view=${section.view}`;
}
