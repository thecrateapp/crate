import { FacetPill } from "@crate/ui/domain/genres/FacetPill";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { facetKey, type FacetValue } from "./facet-types";

/** Selectable facet values with their artist plus hybrid-tag source count. */
export function FacetValueList({
  values,
  selectedKey,
  onSelect,
}: {
  values: FacetValue[];
  selectedKey: string;
  onSelect: (key: string) => void;
}) {
  return (
    <HairlineList as="ul" label="Facet values">
      {values.map((item) => {
        const key = facetKey(item);
        const artistCount = Number.isFinite(item.artist_count)
          ? item.artist_count
          : 0;
        const hybridCount = Number.isFinite(item.hybrid_count)
          ? item.hybrid_count
          : 0;
        const count = artistCount + hybridCount;
        return (
          <HairlineRow
            key={key}
            asChild
            active={key === selectedKey}
            trailing={
              <InfoBadge>
                {count} {count === 1 ? "source" : "sources"}
              </InfoBadge>
            }
          >
            <button
              type="button"
              aria-pressed={key === selectedKey}
              aria-label={`Select ${item.dimension}: ${item.name.toLowerCase()}`}
              onClick={() => onSelect(key)}
            >
              <FacetPill item={item} />
            </button>
          </HairlineRow>
        );
      })}
    </HairlineList>
  );
}
