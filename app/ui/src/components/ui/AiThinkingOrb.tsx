import { useSyncExternalStore, type CSSProperties } from "react";
import { ThinkingOrb, type OrbSize, type OrbState } from "thinking-orbs";
import {
  getUiPreferences,
  subscribeUiPreferences,
} from "@crate/ui/lib/interface-preferences";

/** Admin AI actions; each one's running orb shows what the model is doing. */
export type AiActionKind =
  | "facet-inference"
  | "album-enrichment"
  | "taxonomy-inference"
  | "taxonomy-node-enrichment"
  | "biography-research"
  | "playlist-description"
  | "artwork-analysis";

export const AI_ACTION_ORB_STATE: Record<AiActionKind, OrbState> = {
  "facet-inference": "searching",
  "album-enrichment": "searching",
  "taxonomy-inference": "connecting",
  "taxonomy-node-enrichment": "connecting",
  "biography-research": "composing",
  "playlist-description": "composing",
  "artwork-analysis": "shaping",
};

/**
 * A running AI action stays disabled and aria-busy, but its orb is the
 * progress signal, so the control keeps full opacity instead of the shared
 * disabled dimming. Pass it as the busy control's `style`.
 */
export const AI_BUSY_CONTROL_STYLE: CSSProperties = { opacity: 1 };

const isCrateMotionReduced = () => getUiPreferences().motion === "reduced";

/**
 * The approved running state for Admin AI actions (Diego, 2026-12-03, D1):
 * the action keeps its white Solar glyph at rest and shows this orb while
 * the model works. It is the library's own monochrome ThinkingOrb at its
 * tuned 20 px preset. Admin's V3 identity is dark-only and sets no
 * data-theme/class marker, so the ink is pinned to dark rather than following
 * the OS scheme. The library renders a static frame for OS reduced motion;
 * Crate's own reduced-motion preference freezes it the same way.
 */
export function AiThinkingOrb({
  kind,
  label,
  decorative = false,
  size = 20,
}: {
  kind: AiActionKind;
  /** Accessible name for the running work, e.g. "Inferring facets". */
  label: string;
  /** Hide it from assistive tech when the control's own text names the work. */
  decorative?: boolean;
  size?: OrbSize;
}) {
  const reduced = useSyncExternalStore(
    subscribeUiPreferences,
    isCrateMotionReduced,
    () => false,
  );
  const state = AI_ACTION_ORB_STATE[kind];
  return (
    <ThinkingOrb
      state={state}
      size={size}
      theme="dark"
      paused={reduced}
      aria-label={label}
      aria-hidden={decorative || undefined}
      data-admin-ux="ai-thinking-orb"
      data-ai-orb-state={state}
      className="shrink-0"
    />
  );
}
