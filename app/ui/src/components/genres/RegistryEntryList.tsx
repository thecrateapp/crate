import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import type { RegistryEntry, RegistryMark } from "@/lib/catalog-registry";

const MARK_LABEL: Record<RegistryMark, string> = {
  reviewed: "reviewed",
  draft: "draft",
  fixed: "fixed",
  fixed_unreviewed: "fixed, unreviewed",
  tag_only: "tag only",
};

/** Selectable registry entries with what the catalog says about each. */
export function RegistryEntryList({
  items,
  selectedKey,
  onSelect,
}: {
  items: RegistryEntry[];
  selectedKey: string | null;
  onSelect: (entryKey: string) => void;
}) {
  return (
    <HairlineList as="ul" label="Registry entries">
      {items.map((item) => {
        const active = item.entry_key === selectedKey;
        return (
          <HairlineRow
            key={item.entry_key}
            asChild
            active={active}
            trailing={
              <span className="flex flex-wrap justify-end gap-1">
                <InfoBadge>
                  {item.state === "candidate" ? "candidate" : "published"}
                </InfoBadge>
                {item.mark ? <InfoBadge>{MARK_LABEL[item.mark]}</InfoBadge> : null}
              </span>
            }
          >
            <button
              type="button"
              aria-pressed={active}
              aria-label={`Select ${item.kind}: ${item.name.toLowerCase()}`}
              onClick={() => onSelect(item.entry_key)}
            >
              <MonoLabel size="label">{item.name}</MonoLabel>
            </button>
          </HairlineRow>
        );
      })}
    </HairlineList>
  );
}
