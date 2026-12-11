import { useId } from "react";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Switch } from "@crate/ui/primitives/Switch";
import { Button } from "@crate/ui/shadcn/button";
import {
  DIMENSION_LABEL,
  type ArtistFacetOrigin,
  type FacetReviewGroup,
  type FacetReviewRow,
} from "./artistFacetReview";

const ORIGIN_LABEL: Record<ArtistFacetOrigin, string> = {
  catalog: "Catalog",
  ai: "AI",
  manual: "Manual",
};

function sourceLabel(source: string): string {
  return source.split("_").join(" ");
}

function originLabel(row: FacetReviewRow): string {
  return row.kind === "curated" ? "Curated" : ORIGIN_LABEL[row.origin];
}

interface RowNote {
  text: string;
  tone: "warning" | "muted";
}

/**
 * Short lines about what saving does to this value, if anything. A value
 * the artist has that the catalog offers at medium or high confidence is,
 * when turned off, both removed and rejected: both lines show.
 */
function rowNotes(row: FacetReviewRow): RowNote[] {
  const notes: RowNote[] = [];
  if (row.onArtist && !row.kept)
    notes.push({ text: "Will be removed from this artist.", tone: "warning" });
  if (row.origin === "catalog" && !row.low && !row.kept)
    notes.push({
      text: "Will be rejected: the catalog will not offer it again.",
      tone: "warning",
    });
  if (row.blocked)
    notes.push({ text: "Creating this entity requires permission to manage scenes and labels.", tone: "warning" });
  if (notes.length) return notes;
  if (row.low && !row.onArtist)
    return [
      row.kept
        ? { text: "Will become a visible facet.", tone: "muted" }
        : {
            text: "Stays in the catalog, shown only if the policy accepts low confidence.",
            tone: "muted",
          },
    ];
  if (row.unsupported)
    return [
      {
        text: row.reason ?? "Unsupported proposal.",
        tone: "warning",
      },
    ];
  return [];
}

function FacetRow({
  row,
  showDimension,
  disabled,
  onKeep,
  onRemove,
}: {
  row: FacetReviewRow;
  showDimension: boolean;
  disabled: boolean;
  onKeep: (row: FacetReviewRow, keep: boolean) => void;
  onRemove: (row: FacetReviewRow) => void;
}) {
  const noteId = useId();
  const notes = rowNotes(row);
  const meta = [
    row.confidence && !row.low ? `${row.confidence} confidence` : null,
    row.sources.length ? row.sources.map(sourceLabel).join(" · ") : null,
  ].filter((item): item is string => !!item);
  return (
    <li
      aria-label={`${row.type} ${row.value}`}
      data-kept={row.kept || undefined}
      className="flex items-start justify-between gap-4 py-3"
    >
      <div className="min-w-0 flex-1 space-y-1.5">
        <p
          className={
            row.kept
              ? "m-0 break-words text-sm font-medium text-text-primary"
              : "m-0 break-words text-sm font-medium text-text-secondary"
          }
        >
          {row.value}
        </p>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {showDimension ? (
            <MonoLabel as="span" tone="accent">
              {DIMENSION_LABEL[row.type]}
            </MonoLabel>
          ) : null}
          <InfoBadge>{originLabel(row)}</InfoBadge>
          {row.low ? (
            <InfoBadge tone="warning">Low confidence</InfoBadge>
          ) : null}
          {row.newEntity && <InfoBadge>{row.type === "scene" ? "New scene" : "New label"}</InfoBadge>}
          {row.unsupported ? (
            <InfoBadge tone="warning">Unsupported</InfoBadge>
          ) : null}
          {meta.length ? (
            <span className="text-xs text-text-muted">
              {meta.join(" · ")}
            </span>
          ) : null}
        </div>
        {row.newEntity && (
          <dl className="space-y-0.5 text-xs text-text-muted">
            <div className="flex flex-wrap gap-1">
              <dt className="sr-only">Attributes</dt>
              <dd>{[
                row.newEntity.kind, row.newEntity.place, row.newEntity.country, row.newEntity.genre,
                [row.newEntity.first_year, row.newEntity.last_year].filter(Boolean).join("–"),
              ].filter(Boolean).join(" · ")}</dd>
            </div>
            {Boolean(row.newEntity.aliases?.length) && <div>
              <dt className="inline font-medium">Aliases </dt><dd className="inline">{row.newEntity.aliases?.join(", ")}</dd>
            </div>}
            {row.newEntity.evidence && <div><dt className="sr-only">Evidence</dt><dd>{row.newEntity.evidence}</dd></div>}
          </dl>
        )}
        {row.rationale ? (
          <p className="m-0 text-xs text-text-muted">
            {row.rationale}
          </p>
        ) : null}
        {notes.length ? (
          <div id={noteId} className="space-y-0.5">
            {notes.map((note) => (
              <p
                key={note.text}
                className={
                  note.tone === "warning"
                    ? "m-0 text-xs text-state-warning-text"
                    : "m-0 text-xs text-text-muted"
                }
              >
                {note.text}
              </p>
            ))}
          </div>
        ) : null}
      </div>
      {row.kind === "added" ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={`Remove ${row.type} ${row.value}`}
          disabled={disabled}
          onClick={() => onRemove(row)}
          className="shrink-0"
        >
          Remove
        </Button>
      ) : (
        <div className="mt-0.5 shrink-0">
          <Switch
            aria-label={`Keep ${row.type} ${row.value}`}
            aria-describedby={notes.length ? noteId : undefined}
            checked={row.kept}
            disabled={disabled || row.unsupported || row.blocked}
            onCheckedChange={(checked) => onKeep(row, checked)}
          />
        </div>
      )}
    </li>
  );
}

function FacetGroup({
  group,
  disabled,
  onKeep,
  onRemove,
}: {
  group: FacetReviewGroup;
  disabled: boolean;
  onKeep: (row: FacetReviewRow, keep: boolean) => void;
  onRemove: (row: FacetReviewRow) => void;
}) {
  const headingId = useId();
  const on = group.rows.filter((row) => row.kept).length;
  return (
    <section aria-labelledby={headingId} className="space-y-1">
      <div className="flex items-baseline justify-between gap-3">
        <MonoLabel as="h3" tone="accent" id={headingId}>
          {group.title}
        </MonoLabel>
        <span className="text-xs tabular-nums text-text-muted">
          {on} of {group.rows.length} on
        </span>
      </div>
      <ul role="list" className="m-0 list-none divide-y divide-border-quiet p-0">
        {group.rows.map((row) => (
          <FacetRow
            key={row.key}
            row={row}
            showDimension={group.id === "curated"}
            disabled={disabled}
            onKeep={onKeep}
            onRemove={onRemove}
          />
        ))}
      </ul>
    </section>
  );
}

/** The reviewed values, grouped: what the artist has, then each dimension. */
export function ArtistFacetReviewList({
  groups,
  disabled,
  onKeep,
  onRemove,
}: {
  groups: FacetReviewGroup[];
  disabled: boolean;
  onKeep: (row: FacetReviewRow, keep: boolean) => void;
  onRemove: (row: FacetReviewRow) => void;
}) {
  if (!groups.length)
    return (
      <p className="m-0 text-sm text-text-muted">
        No facets had enough support for a proposal.
      </p>
    );
  return (
    <div className="space-y-5">
      {groups.map((group) => (
        <FacetGroup
          key={group.id}
          group={group}
          disabled={disabled}
          onKeep={onKeep}
          onRemove={onRemove}
        />
      ))}
    </div>
  );
}
