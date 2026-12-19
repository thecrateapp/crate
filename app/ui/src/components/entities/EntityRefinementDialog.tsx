import { useId, useState, type ReactNode } from "react";
import { Checkbox } from "@crate/ui/primitives/Checkbox";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@crate/ui/shadcn/dialog";
import { AiThinkingOrb } from "@/components/ui/AiThinkingOrb";
import {
  isEmptyRefinement,
  type EntityKind,
  type EntityRefinementApproval,
  type EntityRefinementApprovalResult,
  type EntityRefinementResult,
  type RefinableField,
  type RefinementChange,
  type RefinementConfidence,
  type RefinementDerivedFinding,
  type RefinementDerivedVia,
  type RefinementFieldValue,
} from "@/lib/entities-api";

export type EntityRefinementSelection = Omit<
  EntityRefinementApproval,
  "task_id"
>;

const EMPTY_SELECTION: EntityRefinementSelection = {
  remove_artist_ids: [],
  add_artist_ids: [],
  metadata_fields: [],
  aliases: [],
};

const NOTICE_CLASS =
  "rounded-md border border-state-warning/25 bg-state-warning/5 p-3 text-sm text-state-warning-text";

export const REFINABLE_FIELD_LABEL: Record<RefinableField, string> = {
  kind: "Kind",
  place: "Place",
  country: "Country",
  first_year: "First year",
  last_year: "Last year",
  genre_slug: "Genre",
  broader: "Broader scene",
  anchors: "Anchor labels",
};

const VIA_TEXT: Record<RefinementDerivedVia, string> = {
  tag: "tags",
  catalog: "the catalog",
};

function viaText(via: RefinementDerivedVia[]): string {
  return via.map((item) => VIA_TEXT[item]).join(" and ");
}

function valueText(value: RefinementFieldValue): string {
  if (value === null || value === undefined || value === "") return "not set";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "none";
  return String(value);
}

function changeText(change: RefinementChange): string {
  if (change.field === "anchors")
    return `${valueText(change.current)}, adds ${valueText(change.proposed)}`;
  return `${valueText(change.current)} → ${valueText(change.proposed)}`;
}

function toggle<T>(items: T[], item: T, on: boolean): T[] {
  const rest = items.filter((value) => value !== item);
  return on ? [...rest, item] : rest;
}

function selectedCount(selection: EntityRefinementSelection): number {
  return (
    selection.remove_artist_ids.length +
    selection.add_artist_ids.length +
    selection.metadata_fields.length +
    selection.aliases.length
  );
}

/** `remove:41`, `add:77`, `field:country`, `alias:Text` in words. */
function itemText(item: string, names: Map<number, string>): string {
  const split = item.indexOf(":");
  const type = split < 0 ? item : item.slice(0, split);
  const value = split < 0 ? "" : item.slice(split + 1);
  const name = names.get(Number(value)) ?? `artist ${value}`;
  switch (type) {
    case "remove":
      return `Remove ${name}`;
    case "add":
      return `Add ${name}`;
    case "field":
      return REFINABLE_FIELD_LABEL[value as RefinableField] ?? value;
    case "alias":
      return `Alias ${value}`;
    default:
      return item;
  }
}

function ConfidenceBadge({ confidence }: { confidence: RefinementConfidence }) {
  return (
    <InfoBadge tone={confidence === "low" ? "warning" : "neutral"}>
      {confidence} confidence
    </InfoBadge>
  );
}

function Section({
  title,
  count,
  children,
  note,
}: {
  title: string;
  count: string;
  children: ReactNode;
  note?: ReactNode;
}) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="space-y-1">
      <div className="flex items-baseline justify-between gap-3">
        <MonoLabel as="h3" tone="accent" id={headingId}>
          {title}
        </MonoLabel>
        <span className="text-xs tabular-nums text-text-muted">{count}</span>
      </div>
      {note}
      <ul
        role="list"
        className="m-0 list-none divide-y divide-border-quiet p-0"
      >
        {children}
      </ul>
    </section>
  );
}

/** One reviewable item: an off-by-default checkbox, its title, badges and reason. */
function ReviewRow({
  label,
  title,
  checked,
  disabled,
  onCheckedChange,
  badges,
  lines,
}: {
  label: string;
  title: ReactNode;
  checked: boolean;
  disabled: boolean;
  onCheckedChange: (checked: boolean) => void;
  badges?: ReactNode;
  lines: { text: string; tone?: "muted" | "warning" }[];
}) {
  const id = useId();
  const noteId = useId();
  return (
    <li aria-label={label} className="flex items-start gap-3 py-3">
      <div className="mt-0.5 shrink-0">
        <Checkbox
          id={id}
          aria-label={label}
          aria-describedby={lines.length ? noteId : undefined}
          checked={checked}
          disabled={disabled}
          onCheckedChange={(value) => onCheckedChange(value === true)}
        />
      </div>
      <div className="min-w-0 flex-1 space-y-1.5">
        <label
          htmlFor={id}
          className={
            checked
              ? "m-0 block break-words text-sm font-medium text-text-primary"
              : "m-0 block break-words text-sm font-medium text-text-secondary"
          }
        >
          {title}
        </label>
        {badges ? (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {badges}
          </div>
        ) : null}
        <div id={noteId} className="space-y-0.5">
          {lines.map((line) => (
            <p
              key={line.text}
              className={
                line.tone === "warning"
                  ? "m-0 text-xs text-state-warning-text"
                  : "m-0 text-xs text-text-muted"
              }
            >
              {line.text}
            </p>
          ))}
        </div>
      </div>
    </li>
  );
}

/** Findings only: these artists come from tags or the catalog, not a stored row. */
function DerivedSection({ derived }: { derived: RefinementDerivedFinding[] }) {
  if (!derived.length) return null;
  return (
    <Section
      title="Listed through tags or the catalog"
      count={String(derived.length)}
      note={
        <p className="m-0 text-xs text-text-muted">
          These artists may not belong, but they come from tags or the catalog,
          not from a stored membership, so they cannot be removed here.
        </p>
      }
    >
      {derived.map((item) => (
        <li
          key={item.artist_id}
          aria-label={`Derived ${item.name}`}
          className="space-y-1.5 py-3"
        >
          <p className="m-0 break-words text-sm font-medium text-text-secondary">
            {item.name}
          </p>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <InfoBadge>{`Via ${viaText(item.via)}`}</InfoBadge>
            <ConfidenceBadge confidence={item.confidence} />
          </div>
          <p className="m-0 text-xs text-text-muted">{item.reason}</p>
        </li>
      ))}
    </Section>
  );
}

function ProposalReview({
  proposal,
  selection,
  onChange,
  disabled,
  canAssign,
  canCurate,
}: {
  proposal: EntityRefinementResult;
  selection: EntityRefinementSelection;
  onChange: (selection: EntityRefinementSelection) => void;
  disabled: boolean;
  canAssign: boolean;
  canCurate: boolean;
}) {
  const { remove, add, derived } = proposal.members;
  const { changes, aliases } = proposal.metadata;
  const membersOff = disabled || !canAssign;
  const curationOff = disabled || !canCurate;
  return (
    <div className="space-y-5">
      {remove.length ? (
        <Section
          title="Members to remove"
          count={`${selection.remove_artist_ids.length} of ${remove.length} selected`}
          note={
            !canAssign ? (
              <p className="m-0 text-xs text-state-warning-text">
                Changing members requires permission to edit library metadata.
              </p>
            ) : null
          }
        >
          {remove.map((item) => (
            <ReviewRow
              key={item.artist_id}
              label={`Remove ${item.name}`}
              title={item.name}
              checked={selection.remove_artist_ids.includes(item.artist_id)}
              disabled={membersOff}
              onCheckedChange={(on) =>
                onChange({
                  ...selection,
                  remove_artist_ids: toggle(
                    selection.remove_artist_ids,
                    item.artist_id,
                    on,
                  ),
                })
              }
              badges={
                <>
                  <InfoBadge>
                    {item.source === "seed" ? "Seed" : "AI"}
                  </InfoBadge>
                  <ConfidenceBadge confidence={item.confidence} />
                </>
              }
              lines={[
                { text: item.reason },
                ...(item.also_derived.length
                  ? [
                      {
                        text: `Stays listed through ${viaText(
                          item.also_derived,
                        )}.`,
                        tone: "warning" as const,
                      },
                    ]
                  : []),
              ]}
            />
          ))}
        </Section>
      ) : null}
      {add.length ? (
        <Section
          title="Members to add"
          count={`${selection.add_artist_ids.length} of ${add.length} selected`}
        >
          {add.map((item) => (
            <ReviewRow
              key={item.artist_id}
              label={`Add ${item.name}`}
              title={item.name}
              checked={selection.add_artist_ids.includes(item.artist_id)}
              disabled={membersOff}
              onCheckedChange={(on) =>
                onChange({
                  ...selection,
                  add_artist_ids: toggle(
                    selection.add_artist_ids,
                    item.artist_id,
                    on,
                  ),
                })
              }
              badges={<ConfidenceBadge confidence={item.confidence} />}
              lines={[{ text: item.reason }]}
            />
          ))}
        </Section>
      ) : null}
      <DerivedSection derived={derived} />
      {changes.length || aliases.length ? (
        <Section
          title="Metadata"
          count={`${
            selection.metadata_fields.length + selection.aliases.length
          } of ${changes.length + aliases.length} selected`}
          note={
            !canCurate ? (
              <p className="m-0 text-xs text-state-warning-text">
                Applying metadata and aliases requires permission to manage
                scenes and labels.
              </p>
            ) : null
          }
        >
          {changes.map((change) => (
            <ReviewRow
              key={change.field}
              label={`Change ${REFINABLE_FIELD_LABEL[change.field]}`}
              title={REFINABLE_FIELD_LABEL[change.field]}
              checked={selection.metadata_fields.includes(change.field)}
              disabled={curationOff}
              onCheckedChange={(on) =>
                onChange({
                  ...selection,
                  metadata_fields: toggle(
                    selection.metadata_fields,
                    change.field,
                    on,
                  ),
                })
              }
              lines={[{ text: changeText(change) }, { text: change.reason }]}
            />
          ))}
          {aliases.map((item) => (
            <ReviewRow
              key={item.alias}
              label={`Add alias ${item.alias}`}
              title={item.alias}
              checked={selection.aliases.includes(item.alias)}
              disabled={curationOff}
              onCheckedChange={(on) =>
                onChange({
                  ...selection,
                  aliases: toggle(selection.aliases, item.alias, on),
                })
              }
              badges={<InfoBadge>Alias</InfoBadge>}
              lines={[{ text: item.reason }]}
            />
          ))}
        </Section>
      ) : null}
    </div>
  );
}

function AppliedSummary({
  applied,
  proposal,
}: {
  applied: EntityRefinementApprovalResult;
  proposal: EntityRefinementResult | null;
}) {
  const names = new Map<number, string>();
  for (const item of [
    ...(proposal?.members.remove ?? []),
    ...(proposal?.members.add ?? []),
  ])
    names.set(item.artist_id, item.name);
  const artists = (ids: number[]) =>
    ids.map((id) => names.get(id) ?? `artist ${id}`).join(", ");
  const rows: [string, string][] = [
    ["Removed", artists(applied.removed)],
    ["Added", artists(applied.added)],
    [
      "Metadata applied",
      applied.metadata_applied
        .map((field) => REFINABLE_FIELD_LABEL[field as RefinableField] ?? field)
        .join(", "),
    ],
    ["Aliases added", applied.aliases_added.join(", ")],
  ];
  const changed = rows.filter(([, value]) => value);
  return (
    <div className="space-y-4" data-testid="entity-refinement-applied">
      {changed.length ? (
        <dl className="m-0 space-y-2 text-sm">
          {changed.map(([label, value]) => (
            <div key={label} className="space-y-0.5">
              <dt>
                <MonoLabel as="span">{label}</MonoLabel>
              </dt>
              <dd className="m-0 break-words text-text-primary">{value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="m-0 text-sm text-text-secondary">Nothing was changed.</p>
      )}
      {applied.still_listed.length ? (
        <p className="m-0 text-xs text-state-warning-text">
          {`Still listed through tags or the catalog: ${artists(
            applied.still_listed,
          )}.`}
        </p>
      ) : null}
      {applied.skipped.length ? (
        <section className="space-y-1" aria-label="Skipped">
          <MonoLabel as="h3" tone="accent">
            Skipped
          </MonoLabel>
          <ul role="list" className="m-0 list-none space-y-1 p-0 text-sm">
            {applied.skipped.map((item) => (
              <li key={item.item} className="text-text-secondary">
                <span className="text-text-primary">
                  {itemText(item.item, names)}
                </span>
                {`: ${item.why}`}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

export function EntityRefinementDialog({
  open,
  onOpenChange,
  kind,
  entityName,
  proposal,
  waiting = false,
  error = null,
  approveError = null,
  applying = false,
  applied = null,
  canAssign = true,
  canCurate = false,
  onApply,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  kind: EntityKind;
  entityName: string;
  proposal: EntityRefinementResult | null;
  /** The refine task is queued or running. */
  waiting?: boolean;
  /** The refinement failed; shown in place of the proposal. */
  error?: string | null;
  /** The approval failed; shown above the proposal. */
  approveError?: string | null;
  applying?: boolean;
  /** The approval's summary; once set the dialog only reports it. */
  applied?: EntityRefinementApprovalResult | null;
  /** `library.metadata.write`: members. */
  canAssign?: boolean;
  /** `curation.genres.write`: metadata and aliases. */
  canCurate?: boolean;
  /** Called only from the Apply button, with the checked items. */
  onApply: (selection: EntityRefinementSelection) => void;
}) {
  const [selection, setSelection] = useState(EMPTY_SELECTION);
  const [selectionFor, setSelectionFor] = useState(proposal);
  // A new proposal starts with nothing selected.
  if (selectionFor !== proposal) {
    setSelectionFor(proposal);
    setSelection(EMPTY_SELECTION);
  }
  const reviewing = !waiting && !error && !applied && proposal !== null;
  const empty = reviewing && isEmptyRefinement(proposal);
  const count = selectedCount(selection);
  const dropped = proposal?.dropped ?? [];
  const names = new Map<number, string>(
    [
      ...(proposal?.members.remove ?? []),
      ...(proposal?.members.add ?? []),
      ...(proposal?.members.derived ?? []),
    ].map((item) => [item.artist_id, item.name]),
  );
  const context = proposal?.context;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!applying) onOpenChange(next);
      }}
    >
      <DialogContent size="md" className="flex flex-col overflow-hidden">
        <DialogHeader>
          <DialogTitle className="font-display">
            {`Refine ${entityName}`}
          </DialogTitle>
          <DialogDescription>
            {applied
              ? "The selected changes were applied."
              : `Review what the model suggests for this ${kind}. Nothing changes until you apply the items you select.`}
          </DialogDescription>
        </DialogHeader>
        <div className="-ml-1 -mr-3 max-h-[calc(min(88dvh,860px)-14rem)] min-h-0 flex-1 overflow-y-auto pb-1 pl-1 pr-3">
          {waiting ? (
            <div
              data-testid="entity-refinement-waiting"
              aria-live="polite"
              className="grid justify-items-center gap-3 py-6 text-center"
            >
              <AiThinkingOrb
                kind="entity-refinement"
                size={64}
                label={`Refining ${entityName}`}
              />
              <p className="m-0 text-sm text-text-secondary">
                Asking the model. This can take up to 3 minutes.
              </p>
              <p className="m-0 text-xs text-text-muted">
                You can close this dialog; keep this {kind} open and Crate will
                let you know when the proposal is ready.
              </p>
            </div>
          ) : null}
          {error && !waiting ? (
            <div role="alert" className={NOTICE_CLASS}>
              {error}
            </div>
          ) : null}
          {applied && !waiting ? (
            <AppliedSummary applied={applied} proposal={proposal} />
          ) : null}
          {reviewing ? (
            <div className="space-y-5" data-testid="entity-refinement-proposal">
              {approveError ? (
                <div role="alert" className={NOTICE_CLASS}>
                  {approveError}
                </div>
              ) : null}
              <div className="space-y-1">
                {proposal.summary ? (
                  <p className="m-0 text-sm text-text-secondary">
                    {proposal.summary}
                  </p>
                ) : null}
                {context ? (
                  <p className="m-0 text-xs text-text-muted">
                    {`${context.members} of ${context.member_total} members considered · ${context.candidates} candidates shown`}
                    {proposal.model ? ` · ${proposal.model}` : ""}
                  </p>
                ) : null}
                {context?.truncated ? (
                  <p className="m-0 text-xs text-state-warning-text">
                    The record was cut to fit the model, so some members or
                    candidates were left out.
                  </p>
                ) : null}
              </div>
              {empty ? (
                <>
                  <p
                    className="m-0 text-sm text-text-secondary"
                    data-testid="entity-refinement-empty"
                  >
                    {`Nothing to change: the model found no members to remove or add and no metadata to update for this ${kind}.`}
                  </p>
                  <DerivedSection derived={proposal.members.derived} />
                </>
              ) : (
                <ProposalReview
                  proposal={proposal}
                  selection={selection}
                  onChange={setSelection}
                  disabled={applying}
                  canAssign={canAssign}
                  canCurate={canCurate}
                />
              )}
              {dropped.length ? (
                <details className="group">
                  <summary className="flex min-h-11 cursor-pointer list-none items-center text-sm text-text-secondary [&::-webkit-details-marker]:hidden">
                    {dropped.length === 1
                      ? "1 suggestion was discarded"
                      : `${dropped.length} suggestions were discarded`}
                  </summary>
                  <ul
                    role="list"
                    className="m-0 list-none space-y-1 p-0 text-xs text-text-muted"
                  >
                    {dropped.map((item) => (
                      <li key={`${item.item}:${item.why}`}>
                        <span className="text-text-secondary">
                          {itemText(item.item, names)}
                        </span>
                        {`: ${item.why}`}
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
            </div>
          ) : null}
        </div>
        <DialogFooter className="sm:items-center">
          {reviewing && !empty ? (
            <div
              role="status"
              aria-live="polite"
              className="order-last flex items-center sm:order-first sm:mr-auto"
            >
              <InfoBadge variant="counter">{`${count} selected`}</InfoBadge>
            </div>
          ) : null}
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={applying}
          >
            Close
          </Button>
          {reviewing && !empty ? (
            <Button
              onClick={() => onApply(selection)}
              disabled={applying || count === 0}
              loading={applying}
            >
              Apply selected
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
