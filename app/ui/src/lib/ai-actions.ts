import type { OrbLook } from "@yogesharc/thinking-orbs";

/**
 * The single source of truth for how an Admin AI action looks while it runs.
 * An action id (the backend registry in app/crate/ai/actions.py) maps to an
 * AiActionKind, and a kind maps to one orb look: a thinking-orbs state plus a
 * variant. Adding an action is one line in AI_ACTION_KIND; adding a kind is one
 * line in AI_KIND_ORB, and a test keeps every look distinct so two kinds never
 * read the same at 20 px.
 *
 * The library defines `idle` (nothing happening), `waiting` (a usage limit
 * resetting) and `retrying` (after an error) as non-work states, so no kind
 * uses them.
 */
export type AiActionKind =
  | "facet-inference"
  | "album-enrichment"
  | "taxonomy-inference"
  | "taxonomy-proposal"
  | "taxonomy-node-enrichment"
  | "biography-research"
  | "playlist-description"
  | "entity-description"
  | "entity-refinement"
  | "artwork-analysis"
  | "show-extraction-image"
  | "show-extraction-text"
  | "translation-draft"
  | "eq-proposal"
  | "path-refinement"
  | "transition-refinement"
  | "error-triage"
  | "error-investigation";

/** Every kind with the verb its orb performs; the comment is the reason. */
export const AI_KIND_ORB = {
  // A beam sweeping the catalogue for the artist's facets.
  "facet-inference": { state: "searching", variant: "lighthouse" },
  // A lens hopping between metadata sources.
  "album-enrichment": { state: "searching", variant: "default" },
  // Two sparks relating a tag to the taxonomy.
  "taxonomy-inference": { state: "reasoning", variant: "twins" },
  // Many nodes proposed at once, as a background job.
  "taxonomy-proposal": { state: "background", variant: "spiral" },
  // Context packed into one node description.
  "taxonomy-node-enrichment": { state: "compacting", variant: "default" },
  // One spark wandering across the evidence.
  "biography-research": { state: "reasoning", variant: "default" },
  // Writing, with light running round a ring.
  "playlist-description": { state: "working", variant: "default" },
  // Writing a scene or label description from its members.
  "entity-description": { state: "working", variant: "gyro" },
  // Tightening an existing draft against the evidence.
  "entity-refinement": { state: "compacting", variant: "squeeze" },
  // A close look at the picture.
  "artwork-analysis": { state: "using", variant: "zoom" },
  // A snapshot of the poster or screenshot.
  "show-extraction-image": { state: "using", variant: "snap" },
  // Pasted text read out.
  "show-extraction-text": { state: "using", variant: "type" },
  // Flicking through interface strings.
  "translation-draft": { state: "using", variant: "scroll" },
  // A tap on the curve.
  "eq-proposal": { state: "using", variant: "tap" },
  // A cursor working through the computed path's alternatives.
  "path-refinement": { state: "using", variant: "default" },
  // Candidate transitions fused into the best one.
  "transition-refinement": { state: "compacting", variant: "fuse" },
  // A queue of issues worked off in the background.
  "error-triage": { state: "background", variant: "default" },
  // Reading one event closely, like a recording.
  "error-investigation": { state: "using", variant: "record" },
} as const satisfies Record<AiActionKind, OrbLook>;

/**
 * What every AI control shows at rest, in place of a glyph (Diego, 2026-12-19):
 * the library's idle state with its blinking variant. One look for all kinds,
 * so a control reads as AI before it runs and the running orb takes its place.
 */
export const AI_IDLE_ORB = {
  state: "idle",
  variant: "blink",
} as const satisfies OrbLook;

/**
 * Registered AI action ids and the orb kind each shows by default. A site
 * that runs one action for two different verbs passes its own `kind`.
 */
export const AI_ACTION_KIND: Record<string, AiActionKind> = {
  "shows.extract.vision": "show-extraction-image",
  "shows.extract.text": "show-extraction-text",
  "shows.extract.ocr_text": "show-extraction-image",
  "artwork.hero.analyze": "artwork-analysis",
  "artists.bio.research": "biography-research",
  "artists.facets.infer": "facet-inference",
  "scenes.description.generate": "entity-description",
  "labels.description.generate": "entity-description",
  "genres.description.generate": "taxonomy-node-enrichment",
  "genres.taxonomy.propose": "taxonomy-proposal",
  "genres.eq.propose": "eq-proposal",
  "playlists.description.generate": "playlist-description",
  "music_paths.refine": "path-refinement",
  "i18n.listen.draft": "translation-draft",
  "ops.error.triage": "error-triage",
  "ops.error.investigate": "error-investigation",
  "smart_mix.transition.refine": "transition-refinement",
  // Scene and label refinement: registered in app/crate/ai/actions.py since
  // 280a8cc70. A control for them lands with the refinement review UI.
  "scenes.refine": "entity-refinement",
  "labels.refine": "entity-refinement",
};

/**
 * Ids that may be mapped here before the backend registers them. Empty while
 * every mapped id is in app/crate/ai/actions.py; list a new id here first if
 * Admin lands ahead of its backend, and the registry test will allow it.
 */
export const AI_ACTION_KIND_AHEAD_OF_BACKEND: readonly string[] = [];

export function aiActionKind(actionId: string): AiActionKind | undefined {
  return AI_ACTION_KIND[actionId];
}

export function aiOrbLook(kind: AiActionKind): OrbLook {
  return AI_KIND_ORB[kind];
}
