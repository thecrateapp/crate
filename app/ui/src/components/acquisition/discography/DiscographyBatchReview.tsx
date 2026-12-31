import { AdminSelect } from "@/components/ui/AdminSelect";
import { Checkbox } from "@crate/ui/primitives/Checkbox";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";

import {
  INCOMPLETE_CANDIDATE_COPY,
  itemStatusInfo,
  formatCandidate,
  hasCandidates,
} from "./discographyStatus";
import type { DiscographyItem } from "./discographyTypes";

export function DiscographyBatchReview({
  items,
  interactive,
  isChecked,
  candidateIndex,
  onToggle,
  onCandidate,
}: {
  items: DiscographyItem[];
  /** Review mode: found and doubtful items can be checked and re-pointed. */
  interactive: boolean;
  isChecked: (item: DiscographyItem) => boolean;
  candidateIndex: (item: DiscographyItem) => number;
  onToggle: (item: DiscographyItem, checked: boolean) => void;
  onCandidate: (item: DiscographyItem, index: number) => void;
}) {
  return (
    <HairlineList label="Albums">
      {items.map((item) => {
        const status = itemStatusInfo(item.status);
        const pickable = interactive && hasCandidates(item.status);
        const shown = item.candidates[candidateIndex(item)];
        return (
          <HairlineRow key={item.id} truncate={false}>
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-x-3.5 gap-y-2">
                {pickable ? (
                  <Checkbox
                    aria-label={item.title}
                    checked={isChecked(item)}
                    onCheckedChange={(checked) =>
                      onToggle(item, checked === true)
                    }
                  />
                ) : null}
                <span className="min-w-0 flex-1 wrap-anywhere">
                  {item.title}
                </span>
                <InfoBadge tone={status.tone}>{status.label}</InfoBadge>
              </div>
              {pickable && item.candidates.length > 0 ? (
                <div className="pl-7">
                  <AdminSelect
                    value={String(candidateIndex(item))}
                    onChange={(value) => onCandidate(item, Number(value))}
                    options={item.candidates.map((candidate, index) => ({
                      value: String(index),
                      label: candidate.cannot_complete
                        ? `${formatCandidate(candidate)} · incomplete`
                        : formatCandidate(candidate),
                    }))}
                    placeholder="Candidate"
                    ariaLabel={`Candidate for ${item.title}`}
                    allowClear={false}
                    triggerClassName="min-h-11 w-full max-w-xl"
                  />
                </div>
              ) : null}
              {pickable && shown?.cannot_complete ? (
                <p className="m-0 pl-7 text-xs text-state-warning-text">
                  {INCOMPLETE_CANDIDATE_COPY}
                </p>
              ) : null}
              {!pickable && shown ? (
                <MonoLabel as="p">{formatCandidate(shown)}</MonoLabel>
              ) : null}
              {item.error ? (
                <p className="m-0 text-xs text-state-warning-text">
                  {item.error}
                </p>
              ) : null}
            </div>
          </HairlineRow>
        );
      })}
    </HairlineList>
  );
}
