import type { GenreFacetProfileItem } from "@crate/ui/domain/genres/FacetPill";

import { facetPagePath } from "@/lib/facet-routes";

import type { ArtistLabel, ArtistScene } from "./artist-model";

type EntityKind = "scene" | "label";

interface ArtistFacetPillSource {
  facet_profile?: GenreFacetProfileItem[];
  scenes?: Pick<ArtistScene, "slug" | "name">[];
  labels?: Pick<ArtistLabel, "slug" | "name">[];
}

function isEntityKind(dimension: string): dimension is EntityKind {
  return dimension === "scene" || dimension === "label";
}

/**
 * Artist facet pills for the bio sheet. Scenes and labels link to their pages;
 * those listed on the artist but missing from the facet profile are appended.
 */
export function buildArtistFacetPills({
  facet_profile,
  scenes,
  labels,
}: ArtistFacetPillSource): GenreFacetProfileItem[] {
  const pills: GenreFacetProfileItem[] = [];
  const seen = new Set<string>();

  const add = (item: GenreFacetProfileItem) => {
    const key = `${item.dimension}:${item.slug}`;
    if (seen.has(key)) return;
    seen.add(key);
    pills.push(
      isEntityKind(item.dimension)
        ? { ...item, href: facetPagePath(item.dimension, item.slug) }
        : item,
    );
  };

  for (const item of facet_profile ?? []) add(item);
  for (const { slug, name } of scenes ?? []) {
    add({ dimension: "scene", slug, name });
  }
  for (const { slug, name } of labels ?? []) {
    add({ dimension: "label", slug, name });
  }
  return pills;
}
