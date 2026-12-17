import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { FacetTile } from "@/components/facet/FacetTile";
import type { FacetTileData } from "@/components/facet/facet-types";
import type { FacetPageKind } from "@/lib/facet-routes";
import { MediaRail, SectionHeader } from "@crate/ui/domain/lists";
import { SegmentedControl } from "@crate/ui/primitives/SegmentedControl";

import type { HomeSectionId } from "./home-model";

/** How many tiles the rail shows on All; the see-all view lists the rest. */
export const FACET_MAP_RAIL_LIMIT = 12;

type FacetMapChip = "all" | FacetPageKind;

const KIND_ORDER: readonly FacetPageKind[] = ["genre", "scene", "label"];

const KICKER_KEY: Record<FacetPageKind, string> = {
  genre: "genre.kind",
  scene: "facet.kind.scene",
  label: "facet.kind.label",
};

/** The i18n key of a tile's kicker: its kind as an eyebrow. */
export function facetKindKickerKey(kind: FacetPageKind): string {
  return KICKER_KEY[kind];
}

/**
 * The i18n key of a Home map tile's kicker: "Near what you play" for a scene
 * next to the user's listening, otherwise its kind.
 */
export function facetMapKickerKey(tile: FacetTileData): string {
  return tile.reason === "near"
    ? "home.facetMap.near"
    : facetKindKickerKey(tile.kind);
}

export function facetTileKey(tile: FacetTileData): string {
  return `${tile.kind}:${tile.slug}`;
}

export function FacetMapSection({
  items,
  onViewAll,
}: {
  items: FacetTileData[];
  onViewAll: (sectionId: HomeSectionId) => void;
}) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<FacetMapChip>("all");

  const kinds = useMemo(
    () => KIND_ORDER.filter((kind) => items.some((tile) => tile.kind === kind)),
    [items],
  );

  // A list that no longer has the selected kind falls back to All for good,
  // so the selection does not come back if that kind returns later.
  if (selected !== "all" && !kinds.includes(selected)) {
    setSelected("all");
  }
  const active: FacetMapChip =
    selected !== "all" && kinds.includes(selected) ? selected : "all";

  const visible = useMemo(
    () =>
      active === "all"
        ? items.slice(0, FACET_MAP_RAIL_LIMIT)
        : items.filter((tile) => tile.kind === active),
    [items, active],
  );

  const chips = useMemo(
    () => [
      { value: "all" as FacetMapChip, label: t("home.facetMap.chips.all") },
      ...kinds.map((kind) => ({
        value: kind as FacetMapChip,
        label: t(`home.facetMap.chips.${kind}`),
      })),
    ],
    [kinds, t],
  );

  if (!items.length) return null;

  return (
    <section className="space-y-4">
      <SectionHeader
        title={t("home.facetMap.title")}
        subtitle={t("home.facetMap.subtitle")}
        actionLabel={t("common.viewAll")}
        onAction={() => onViewAll("facet-map")}
      />
      {kinds.length > 1 ? (
        <SegmentedControl<FacetMapChip>
          items={chips}
          value={active}
          onValueChange={setSelected}
          as="radio"
          size="sm"
          label={t("home.facetMap.title")}
        />
      ) : null}
      <MediaRail fit="columns">
        {visible.map((tile) => (
          <FacetTile
            key={facetTileKey(tile)}
            tile={tile}
            variant="room"
            kicker={t(facetMapKickerKey(tile))}
          />
        ))}
      </MediaRail>
    </section>
  );
}
