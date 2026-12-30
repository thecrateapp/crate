import { Checkbox } from "@crate/ui/primitives/Checkbox";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Switch } from "@crate/ui/primitives/Switch";

import type { DiscographyReleaseGroup } from "./discographyTypes";

const ROW_GRID =
  "grid grid-cols-[auto_minmax(0,1fr)_4ch_minmax(5rem,9rem)] items-center gap-x-3.5 gap-y-2";

function releaseType(group: DiscographyReleaseGroup): string {
  return [group.primary_type, ...group.secondary_types]
    .filter(Boolean)
    .join(" · ");
}

export function DiscographySelectionList({
  groups,
  isSelected,
  isUpgrade,
  onToggle,
  onUpgrade,
}: {
  groups: DiscographyReleaseGroup[];
  isSelected: (group: DiscographyReleaseGroup) => boolean;
  isUpgrade: (group: DiscographyReleaseGroup) => boolean;
  onToggle: (group: DiscographyReleaseGroup, checked: boolean) => void;
  onUpgrade: (group: DiscographyReleaseGroup, enabled: boolean) => void;
}) {
  return (
    <div>
      <div className={`${ROW_GRID} px-3 pb-2`} aria-hidden="true">
        <span className="size-4" />
        <MonoLabel as="span">Title</MonoLabel>
        <MonoLabel as="span">Year</MonoLabel>
        <MonoLabel as="span">Type</MonoLabel>
      </div>
      <HairlineList label="Release groups">
        {groups.map((group) => (
          <HairlineRow key={group.release_group_mbid} truncate={false}>
            <div className="space-y-2">
              <div className={ROW_GRID}>
                {/* An owned album is driven only by "Search better quality". */}
                <Checkbox
                  aria-label={group.title}
                  checked={isSelected(group)}
                  disabled={group.in_library}
                  onCheckedChange={(checked) =>
                    onToggle(group, checked === true)
                  }
                />
                <span className="min-w-0 wrap-anywhere">{group.title}</span>
                <span className="font-mono text-label text-text-subtle tabular-nums">
                  {group.year}
                </span>
                <span className="font-mono text-label text-text-subtle">
                  {releaseType(group)}
                </span>
              </div>
              {group.in_library ? (
                <div className="flex flex-wrap items-center gap-3 pl-7">
                  <InfoBadge tone="success">In library</InfoBadge>
                  <label className="flex items-center gap-2">
                    <Switch
                      size="sm"
                      aria-label={`Search better quality: ${group.title}`}
                      checked={isUpgrade(group)}
                      onCheckedChange={(enabled) => onUpgrade(group, enabled)}
                    />
                    <MonoLabel as="span">Search better quality</MonoLabel>
                  </label>
                </div>
              ) : null}
            </div>
          </HairlineRow>
        ))}
      </HairlineList>
    </div>
  );
}
