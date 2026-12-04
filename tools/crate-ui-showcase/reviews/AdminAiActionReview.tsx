import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ThinkingOrb } from "thinking-orbs";
import {
  Bot,
  CRATE_ICON_SIZE,
  Minus,
  Pencil,
  RefreshCw,
  TagHorizontal,
  Trash2,
} from "@crate/ui/icons";
import { ActionButton, ActionGroup } from "@crate/ui/primitives/ActionGroup";
import { FormField } from "@crate/ui/primitives/FormField";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Switch } from "@crate/ui/primitives/Switch";
import { Button } from "@crate/ui/shadcn/button";
import { CrateOrb, type CrateOrbState } from "./AdminAiActionCrateOrb";
import "./admin-ai-action-review.css";

/* Review scene for Admin AI action treatments. Diego approved D1 on
   2026-12-03 with the library's original monochrome ThinkingOrb; A, B, C and
   D2 stay as the reviewed history. Controls are the actual shared Button /
   ActionButton at the sizes the Admin AI sites use; A–C live in scoped review
   CSS and D2 keeps the page-local cyan CrateOrb prototype. */

type Candidate = "a" | "b" | "c" | "d1" | "d2";
type ReviewState =
  "idle" | "hover" | "inferring" | "disabled" | "idle-16" | "inferring-16";

const CANDIDATES: { id: Candidate; title: string; summary: string }[] = [
  {
    id: "a",
    title: "Spectrum rim",
    summary:
      "A 1 px cyan, mint and ice conic ring on the button's own edge: slow drift at rest, bright on hover or focus, fast sweep while inferring.",
  },
  {
    id: "b",
    title: "Glyph backplate",
    summary:
      "A static cyan-to-mint plate with an inset hairline inside the button; a single sheen sweeps across it only while inferring.",
  },
  {
    id: "c",
    title: "Edge spectrum strip",
    summary:
      "A 2 px multicolour strip on the button's lower edge: short and still at rest, full width on hover or focus, flowing while inferring.",
  },
  {
    id: "d1",
    title: "Glyph + orb",
    summary:
      "The white Solar glyph at rest, with no extra signal. While inferring, the glyph is replaced by the library's original 20 px ThinkingOrb (monochrome ink) whose motion is the action's verb.",
  },
  {
    id: "d2",
    title: "Orb as the AI glyph",
    summary:
      "The orb replaces the robot entirely: a still representative frame of the action's verb at rest, slightly brighter on hover or focus, animated while inferring.",
  },
];

const BASE_STATES: { id: ReviewState; label: string }[] = [
  { id: "idle", label: "Idle" },
  { id: "hover", label: "Hover / focus" },
  { id: "inferring", label: "Inferring" },
  { id: "disabled", label: "Disabled" },
];

/* Each AI action's orb state is its verb. */
const VERBS: {
  state: CrateOrbState;
  label: string;
  actions: string;
}[] = [
  {
    state: "searching",
    label: "Searching",
    actions: "Infer facets · album enrichment",
  },
  {
    state: "connecting",
    label: "Connecting",
    actions: "Taxonomy inference · taxonomy-node enrichment",
  },
  {
    state: "composing",
    label: "Composing",
    actions: "Biography research · playlist description",
  },
  { state: "shaping", label: "Shaping", actions: "Artwork analysis" },
];

const TAG = { name: "dreamgaze", artists: 41, albums: 63 };

const APPROVED: Candidate = "d1";

/** The page's Reduce motion switch; the library orb already honours the OS. */
const ReviewReducedMotion = createContext(false);

/** D1 as approved: the library ThinkingOrb with its own ink, pinned to dark like Admin. */
function LibraryOrb({
  state,
  size = 20,
  label,
}: {
  state: CrateOrbState;
  size?: 20 | 64;
  label?: string;
}) {
  const reduced = useContext(ReviewReducedMotion);
  return (
    <ThinkingOrb
      state={state}
      size={size}
      theme="dark"
      paused={reduced}
      aria-label={label}
      data-orb-state={state}
      data-orb-motion={reduced ? "static" : "live"}
    />
  );
}

const isOrbCandidate = (candidate: Candidate) =>
  candidate === "d1" || candidate === "d2";
const isInferring = (state: ReviewState) =>
  state === "inferring" || state === "inferring-16";

function AiFx({
  candidate,
  state,
  children,
}: {
  candidate: Candidate;
  state: ReviewState;
  children: ReactNode;
}) {
  return (
    <span
      className="ai-fx"
      data-candidate={candidate}
      data-force={state === "hover" ? "hover" : undefined}
    >
      {children}
    </span>
  );
}

/** The control's glyph slot: the Solar glyph for A–C, the orb for D1/D2. */
function AiGlyph({
  candidate,
  state,
  verb,
  children,
}: {
  candidate: Candidate;
  state: ReviewState;
  verb: CrateOrbState;
  children: ReactNode;
}) {
  const cssSize = state.endsWith("-16") ? 16 : undefined;
  if (candidate === "d1" && isInferring(state))
    return <LibraryOrb state={verb} />;
  if (candidate === "d2")
    return (
      <CrateOrb
        state={verb}
        size={20}
        cssSize={cssSize}
        paused={!isInferring(state)}
      />
    );
  return <>{children}</>;
}

function aiProps(state: ReviewState) {
  return {
    disabled: isInferring(state) || state === "disabled",
    "aria-busy": isInferring(state) || undefined,
  } as const;
}

function ArtistHeaderActions({
  candidate,
  facets,
  research,
  onFacets,
  onResearch,
}: {
  candidate: Candidate;
  facets: ReviewState;
  research: ReviewState;
  onFacets?: () => void;
  onResearch?: () => void;
}) {
  return (
    <ActionGroup label="Artist actions">
      <AiFx candidate={candidate} state={facets}>
        <ActionButton
          label={isInferring(facets) ? "Inferring facets" : "Infer facets"}
          tooltip={
            isInferring(facets)
              ? "Inferring artist facets"
              : "Infer artist facets with AI"
          }
          onClick={onFacets}
          {...aiProps(facets)}
        >
          <AiGlyph candidate={candidate} state={facets} verb="searching">
            <TagHorizontal aria-hidden="true" className="text-white" />
          </AiGlyph>
        </ActionButton>
      </AiFx>
      <AiFx candidate={candidate} state={research}>
        <ActionButton
          label={
            isInferring(research) ? "Researching biography" : "Research with AI"
          }
          tooltip="Research biography with AI"
          onClick={onResearch}
          {...aiProps(research)}
        >
          <AiGlyph candidate={candidate} state={research} verb="composing">
            <Bot aria-hidden="true" className="text-white" />
          </AiGlyph>
        </ActionButton>
      </AiFx>
      <ActionButton label="Edit artist" tooltip="Edit">
        <Pencil aria-hidden="true" />
      </ActionButton>
      <ActionButton label="Rescan artist" tooltip="Rescan">
        <RefreshCw aria-hidden="true" />
      </ActionButton>
    </ActionGroup>
  );
}

function ArtistHeader(props: Parameters<typeof ArtistHeaderActions>[0]) {
  return (
    <div className="flex min-w-0 flex-wrap items-start justify-between gap-3">
      <div className="grid min-w-0 gap-1">
        <h4 className="m-0 truncate font-display text-xl font-semibold text-text-primary">
          Caspian Drift
        </h4>
        <MonoLabel>12 albums · 148 tracks</MonoLabel>
      </div>
      <ArtistHeaderActions {...props} />
    </div>
  );
}

function GenreTagRow({
  candidate,
  facet,
  taxonomy,
  onFacet,
  onTaxonomy,
}: {
  candidate: Candidate;
  facet: ReviewState;
  taxonomy: ReviewState;
  onFacet?: () => void;
  onTaxonomy?: () => void;
}) {
  const rowBusy = isInferring(facet) || isInferring(taxonomy);
  return (
    <article className="relative flex min-h-[92px] min-w-0 flex-col justify-between gap-2 border-b border-border-quiet py-2.5 pl-3 before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:bg-state-warning before:content-['']">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <h4 className="m-0 truncate text-sm font-semibold text-text-primary">
            {TAG.name}
          </h4>
          <InfoBadge tone="warning">unmapped</InfoBadge>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <ActionGroup label={`Actions for ${TAG.name}`}>
            <AiFx candidate={candidate} state={facet}>
              <ActionButton
                label={
                  isInferring(facet)
                    ? `Inferring facet for ${TAG.name}`
                    : `Infer facet for ${TAG.name}`
                }
                tooltip="Infer facet with AI"
                onClick={onFacet}
                {...aiProps(facet)}
              >
                <AiGlyph candidate={candidate} state={facet} verb="searching">
                  <TagHorizontal
                    aria-hidden="true"
                    className="size-4 text-white"
                  />
                </AiGlyph>
              </ActionButton>
            </AiFx>
            <AiFx candidate={candidate} state={taxonomy}>
              <ActionButton
                label={
                  isInferring(taxonomy)
                    ? `Inferring taxonomy for ${TAG.name}`
                    : `Infer taxonomy for ${TAG.name}`
                }
                tooltip="Infer taxonomy"
                onClick={onTaxonomy}
                {...aiProps(taxonomy)}
              >
                <AiGlyph
                  candidate={candidate}
                  state={taxonomy}
                  verb="connecting"
                >
                  <Bot aria-hidden="true" className="size-4 text-white" />
                </AiGlyph>
              </ActionButton>
            </AiFx>
            <ActionButton
              label={`Ignore ${TAG.name}`}
              tooltip="Ignore for taxonomy mapping"
              disabled={rowBusy}
            >
              <Minus aria-hidden="true" />
            </ActionButton>
            <ActionButton
              label={`Delete ${TAG.name}`}
              tooltip="Delete"
              disabled={rowBusy}
            >
              <Trash2 aria-hidden="true" className="text-state-danger-text" />
            </ActionButton>
          </ActionGroup>
        </div>
      </div>
      <MonoLabel as="p" className="mb-0 truncate">
        {TAG.artists} artists · {TAG.albums} albums
      </MonoLabel>
    </article>
  );
}

function TextActions({
  candidate,
  state,
  onGenerate,
}: {
  candidate: Candidate;
  state: ReviewState;
  onGenerate?: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <AiFx candidate={candidate} state={state}>
        <Button
          size="lg"
          variant="default"
          onClick={onGenerate}
          {...aiProps(state)}
        >
          <AiGlyph candidate={candidate} state={state} verb="composing">
            <Bot
              aria-hidden="true"
              size={CRATE_ICON_SIZE.sm}
              className="size-4 shrink-0 scale-125 text-white"
            />
          </AiGlyph>
          {isInferring(state) ? "Generating" : "Generate description"}
        </Button>
      </AiFx>
      <Button size="lg" variant="default">
        Save playlist
      </Button>
    </div>
  );
}

function StateMatrix({ candidate }: { candidate: Candidate }) {
  const orb = isOrbCandidate(candidate);
  // 20 px orbs are larger than the 16 px row and text glyph slots; show a
  // CSS-scaled 16 px version of the same 20 px preset beside them.
  const compactStates: { id: ReviewState; label: string }[] = orb
    ? [
        ...BASE_STATES,
        // D1 ships at 20 px everywhere; the scaled cells remain for D2 history.
        ...(candidate === "d2"
          ? [
              { id: "idle-16" as const, label: "Idle · 16 px scaled" },
              {
                id: "inferring-16" as const,
                label: "Inferring · 16 px scaled",
              },
            ]
          : []),
      ]
    : BASE_STATES;
  const contexts: {
    id: string;
    label: string;
    columns: string;
    states: { id: ReviewState; label: string }[];
    render: (state: ReviewState) => ReactNode;
  }[] = [
    {
      id: "header",
      label: orb
        ? "Artist header · icon-lg · facets searching, biography composing"
        : "Artist header · icon-lg",
      columns: "sm:grid-cols-2 xl:grid-cols-4",
      states: BASE_STATES,
      render: (state) => (
        <ArtistHeaderActions
          candidate={candidate}
          facets={state}
          research={state}
        />
      ),
    },
    {
      id: "row",
      label: orb
        ? "Genre tag row · dense · facet searching, taxonomy connecting"
        : "Genre tag row · dense",
      columns: "lg:grid-cols-2",
      states: compactStates,
      render: (state) => (
        <GenreTagRow candidate={candidate} facet={state} taxonomy={state} />
      ),
    },
    {
      id: "text",
      label: orb
        ? "AIButton · text lg · playlist description composing"
        : "AIButton · text lg",
      columns: "lg:grid-cols-2",
      states: compactStates,
      render: (state) => <TextActions candidate={candidate} state={state} />,
    },
  ];
  return (
    <div className="grid gap-5">
      {contexts.map((context) => (
        <FormField key={context.id} kind="group" label={context.label}>
          <div
            role="group"
            data-review-context={context.id}
            className={`grid grid-cols-1 gap-3 ${context.columns}`}
          >
            {context.states.map((state) => (
              <div
                key={state.id}
                data-review-state={state.id}
                className="grid min-w-0 content-start gap-2 rounded-md border border-border-quiet bg-panel-surface p-3"
              >
                <MonoLabel as="span">{state.label}</MonoLabel>
                {context.render(state.id)}
              </div>
            ))}
          </div>
        </FormField>
      ))}
    </div>
  );
}

function VerbLegend({ candidate }: { candidate: Candidate }) {
  return (
    <FormField kind="group" label="Verbs · 20 px preset">
      <div
        role="group"
        data-review-context="verbs"
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
      >
        {VERBS.map((verb) => (
          <div
            key={verb.state}
            className="flex min-w-0 items-center gap-3 rounded-md border border-border-quiet bg-panel-surface p-3"
          >
            <span className="grid size-11 shrink-0 place-items-center">
              {candidate === "d1" ? (
                <LibraryOrb state={verb.state} />
              ) : (
                <CrateOrb state={verb.state} size={20} />
              )}
            </span>
            <div className="grid min-w-0 gap-1">
              <MonoLabel as="span" tone="accent">
                {verb.label}
              </MonoLabel>
              <p className="m-0 text-sm text-text-muted">{verb.actions}</p>
            </div>
          </div>
        ))}
      </div>
    </FormField>
  );
}

/** Inline mock of the Infer facets review dialog while it waits on the model. */
function InferFacetsWaitingMock({ candidate }: { candidate: Candidate }) {
  return (
    <FormField kind="group" label="Infer facets dialog · waiting · 64 px">
      <div
        role="group"
        data-review-context="dialog"
        className="grid max-w-md gap-4 rounded-lg border border-border-subtle bg-card p-5"
      >
        <div className="grid gap-1">
          <MonoLabel as="span" tone="accent">
            Infer facets
          </MonoLabel>
          <h4 className="m-0 font-display text-xl font-semibold text-text-primary">
            Caspian Drift
          </h4>
        </div>
        <div className="grid justify-items-center gap-3 py-4">
          {candidate === "d1" ? (
            <LibraryOrb
              state="searching"
              size={64}
              label="Inferring facets for Caspian Drift"
            />
          ) : (
            <CrateOrb
              state="searching"
              size={64}
              label="Inferring facets for Caspian Drift"
            />
          )}
          <p className="m-0 text-center text-sm text-text-muted">
            Waiting for the model. This can take up to 3 minutes.
          </p>
          <MonoLabel as="span">Up to 180 s</MonoLabel>
        </div>
        <div className="flex justify-end">
          <Button size="lg" variant="outline">
            Close
          </Button>
        </div>
      </div>
    </FormField>
  );
}

/** Clicking an AI action simulates a 3 s inference; no backend, no toggle. */
function useSimulatedInference() {
  const [busy, setBusy] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const start = (id: string) => {
    window.clearTimeout(timer.current);
    setBusy(id);
    timer.current = window.setTimeout(() => setBusy(null), 3200);
  };
  const state = (id: string): ReviewState =>
    busy === id ? "inferring" : "idle";
  return { start, state };
}

function LiveContext({ candidate }: { candidate: Candidate }) {
  const sim = useSimulatedInference();
  return (
    <FormField kind="group" label="In context · click an AI action">
      <div
        role="group"
        className="grid gap-4 rounded-md border border-border-quiet bg-panel-surface p-4"
      >
        <ArtistHeader
          candidate={candidate}
          facets={sim.state("facets")}
          research={sim.state("research")}
          onFacets={() => sim.start("facets")}
          onResearch={() => sim.start("research")}
        />
        <div className="grid grid-cols-1 gap-x-5 md:grid-cols-2">
          <GenreTagRow
            candidate={candidate}
            facet={sim.state("facet")}
            taxonomy={sim.state("taxonomy")}
            onFacet={() => sim.start("facet")}
            onTaxonomy={() => sim.start("taxonomy")}
          />
          <GenreTagRow candidate={candidate} facet="idle" taxonomy="idle" />
        </div>
        <TextActions
          candidate={candidate}
          state={sim.state("generate")}
          onGenerate={() => sim.start("generate")}
        />
      </div>
    </FormField>
  );
}

export function AdminAiActionReview() {
  const [reduced, setReduced] = useState(false);
  return (
    <ReviewReducedMotion.Provider value={reduced}>
      <main
        className="ai-review mx-auto grid min-h-screen max-w-7xl content-start gap-8 p-4 sm:p-6"
        data-crate-motion={reduced ? "reduced" : undefined}
      >
        <header className="grid gap-3 border-b border-border-quiet pb-5">
          <MonoLabel accent="26">ADMIN · AI ACTION · CANDIDATES</MonoLabel>
          <h1 className="m-0 font-display text-3xl font-semibold text-text-primary">
            AI actions carry their own signal.
          </h1>
          <p className="m-0 max-w-3xl text-sm text-text-muted">
            Diego approved D1 on 2026-12-03: the white Solar glyph at rest, and
            the library&apos;s original ThinkingOrb while the model works, with
            no Crate tint. It now ships in Admin at 20 px in every AI action and
            at 64 px in the Infer facets wait. A, B, C and D2 remain below as
            the reviewed history. Each context places an ordinary action beside
            the AI one.
          </p>
          <FormField layout="inline" label="Reduce motion in this review">
            <Switch
              checked={reduced}
              onCheckedChange={(checked) => setReduced(checked === true)}
            />
          </FormField>
        </header>

        {CANDIDATES.map((candidate) => (
          <section
            key={candidate.id}
            aria-labelledby={`ai-candidate-${candidate.id}`}
            data-candidate-section={candidate.id}
            className="grid gap-5 border-b border-border-quiet pb-8"
          >
            <div className="grid gap-1">
              <div className="flex flex-wrap items-center gap-2">
                <MonoLabel accent="26">
                  {`CANDIDATE ${candidate.id.toUpperCase()}`}
                </MonoLabel>
                {candidate.id === APPROVED ? (
                  <InfoBadge tone="success" data-approved-candidate>
                    Approved · 2026-12-03
                  </InfoBadge>
                ) : (
                  <InfoBadge tone="neutral">Not chosen</InfoBadge>
                )}
              </div>
              <h2
                id={`ai-candidate-${candidate.id}`}
                className="m-0 font-display text-2xl font-semibold text-text-primary"
              >
                {candidate.id.toUpperCase()} · {candidate.title}
              </h2>
              <p className="m-0 max-w-3xl text-sm text-text-muted">
                {candidate.summary}
              </p>
              {candidate.id === "d1" ? (
                <p className="m-0 max-w-3xl text-sm text-text-muted">
                  The library ships tuned 20 px and 64 px presets only. The
                  approved version uses 20 px everywhere, including the 16 px
                  glyph slots of dense rows and the text AIButton: a CSS-scaled
                  16 px orb lost its dot structure in the earlier comparison.
                </p>
              ) : null}
              {candidate.id === "d2" ? (
                <p className="m-0 max-w-3xl text-sm text-text-muted">
                  The engine ships tuned 20 px and 64 px presets only. Cells
                  marked 16 px show the 20 px preset scaled down with CSS.
                </p>
              ) : null}
            </div>
            {isOrbCandidate(candidate.id) ? (
              <VerbLegend candidate={candidate.id} />
            ) : null}
            <StateMatrix candidate={candidate.id} />
            <LiveContext candidate={candidate.id} />
            {isOrbCandidate(candidate.id) ? (
              <InferFacetsWaitingMock candidate={candidate.id} />
            ) : null}
          </section>
        ))}
      </main>
    </ReviewReducedMotion.Provider>
  );
}
