import { useState } from "react";
import { Bot, CRATE_ICON_SIZE } from "@crate/ui/icons";
import { FormField } from "@crate/ui/primitives/FormField";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Switch } from "@crate/ui/primitives/Switch";
import { Button } from "@crate/ui/shadcn/button";
import {
  AI_BUSY_CONTROL_STYLE,
  AiThinkingOrb,
} from "../../../app/ui/src/components/ui/AiThinkingOrb";
import {
  AI_ACTION_KIND,
  AI_ACTION_KIND_AHEAD_OF_BACKEND,
  AI_KIND_ORB,
  type AiActionKind,
} from "../../../app/ui/src/lib/ai-actions";

/* Review scene for the AI action orb matrix (Diego, 2026-12-19: switch to the
   @yogesharc/thinking-orbs package for its variety of spheres and effects).
   The rows come straight from the Admin source of truth (lib/ai-actions), and
   the orbs are the real AiThinkingOrb wrapper, so this page cannot drift from
   what Admin ships. Controls reuse the shared Button at the AIButton size. */

const KIND_LABEL: Record<AiActionKind, string> = {
  "facet-inference": "Infer facets",
  "album-enrichment": "Enrich album",
  "taxonomy-inference": "Infer taxonomy",
  "taxonomy-proposal": "Build proposal",
  "taxonomy-node-enrichment": "Enrich genre",
  "biography-research": "Research biography",
  "playlist-description": "Describe playlist",
  "entity-description": "Describe scene or label",
  "entity-refinement": "Refine scene or label",
  "artwork-analysis": "Analyze artwork",
  "show-extraction-image": "Read poster",
  "show-extraction-text": "Read pasted text",
  "translation-draft": "Draft translations",
  "eq-proposal": "Propose EQ curve",
  "path-refinement": "Refine music path",
  "transition-refinement": "Refine transition",
  "error-triage": "Triage errors",
  "error-investigation": "Investigate error",
};

const KINDS = Object.keys(AI_KIND_ORB) as AiActionKind[];

const actionsOf = (kind: AiActionKind) =>
  Object.entries(AI_ACTION_KIND)
    .filter(([, value]) => value === kind)
    .map(([id]) => id);

function IdleButton({ label }: { label: string }) {
  return (
    <Button size="lg" variant="default" data-matrix-control="idle">
      <Bot
        data-admin-ux="ai-bot"
        aria-hidden="true"
        size={CRATE_ICON_SIZE.sm}
        className="size-4 shrink-0 scale-125 text-white"
      />
      {label}
    </Button>
  );
}

function RunningButton({
  kind,
  label,
  paused,
}: {
  kind: AiActionKind;
  label: string;
  paused: boolean;
}) {
  return (
    <Button
      size="lg"
      variant="default"
      disabled
      aria-busy="true"
      style={AI_BUSY_CONTROL_STYLE}
      data-matrix-control="running"
    >
      <AiThinkingOrb kind={kind} label={label} paused={paused} decorative />
      {label}
    </Button>
  );
}

function KindRow({ kind, paused }: { kind: AiActionKind; paused: boolean }) {
  const look = AI_KIND_ORB[kind];
  const label = KIND_LABEL[kind];
  const actions = actionsOf(kind);
  return (
    <tr
      data-matrix-kind={kind}
      className="border-b border-border-quiet align-middle"
    >
      <th scope="row" className="min-w-44 p-3 text-left font-normal">
        <div className="grid gap-1">
          <MonoLabel as="span" tone="accent">
            {kind}
          </MonoLabel>
          <span className="text-sm text-text-primary">
            {look.state} · {look.variant}
          </span>
        </div>
      </th>
      <td className="min-w-56 p-3">
        <ul className="m-0 grid list-none gap-1 p-0 text-sm text-text-muted">
          {actions.map((id) => (
            <li key={id} className="flex flex-wrap items-center gap-2">
              <code>{id}</code>
              {AI_ACTION_KIND_AHEAD_OF_BACKEND.includes(id) ? (
                <InfoBadge tone="neutral">backend pending</InfoBadge>
              ) : null}
            </li>
          ))}
        </ul>
      </td>
      <td className="p-3" data-matrix-cell="idle">
        <IdleButton label={label} />
      </td>
      <td className="p-3" data-matrix-cell="running-20">
        <RunningButton kind={kind} label={label} paused={paused} />
      </td>
      <td className="p-3" data-matrix-cell="running-64">
        <AiThinkingOrb
          kind={kind}
          size={64}
          label={`${label}, running`}
          paused={paused}
        />
      </td>
      <td className="p-3" data-matrix-cell="reduced">
        <AiThinkingOrb
          kind={kind}
          label={`${label}, reduced motion`}
          paused
          decorative
        />
      </td>
    </tr>
  );
}

export function AdminAiActionOrbsReview() {
  const [reduced, setReduced] = useState(false);
  return (
    <main
      className="mx-auto grid min-h-screen max-w-7xl content-start gap-6 p-4 sm:p-6"
      data-crate-motion={reduced ? "reduced" : undefined}
    >
      <header className="grid gap-3 border-b border-border-quiet pb-5">
        <MonoLabel accent="26">ADMIN · AI ACTION · ORB MATRIX</MonoLabel>
        <h1 className="m-0 font-display text-3xl font-semibold text-text-primary">
          Every AI action has its own orb.
        </h1>
        <p className="m-0 max-w-3xl text-sm text-text-muted">
          Each kind of AI work maps to one thinking-orbs state and variant, so
          two different actions never read the same. At rest the control keeps
          its white Solar robot; while the model works the robot is replaced by
          the orb, with no Crate tint. Buttons use 20 px; long waits in dialogs
          use 64 px. The Idle and Retrying states are never used for running
          work. The Waiting comet is used once, for music path refinement.
          Confirm or change any pairing and it is a one-line edit in
          app/ui/src/lib/ai-actions.ts.
        </p>
        <FormField layout="inline" label="Reduce motion in this review">
          <Switch
            checked={reduced}
            onCheckedChange={(checked) => setReduced(checked === true)}
          />
        </FormField>
      </header>

      <div
        className="overflow-x-auto rounded-md border border-border-quiet bg-panel-surface"
        tabIndex={0}
        role="region"
        aria-label="AI action orb matrix"
      >
        <table className="w-full min-w-[1040px] border-collapse text-left">
          <caption className="sr-only">
            Each AI action kind with its orb state and variant, idle and running
            at 20 px, running at 64 px, and the reduced-motion frame.
          </caption>
          <thead>
            <tr className="border-b border-border-quiet">
              {[
                "Kind and look",
                "Actions",
                "Idle · 20 px",
                "Running · 20 px",
                "Running · 64 px",
                "Reduced motion",
              ].map((heading) => (
                <th key={heading} scope="col" className="p-3 text-left">
                  <MonoLabel as="span">{heading}</MonoLabel>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {KINDS.map((kind) => (
              <KindRow key={kind} kind={kind} paused={reduced} />
            ))}
          </tbody>
        </table>
      </div>
    </main>
  );
}
