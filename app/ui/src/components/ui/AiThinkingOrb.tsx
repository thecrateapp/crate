import { useSyncExternalStore, type CSSProperties } from "react";
import { Orb } from "@yogesharc/thinking-orbs";
import {
  getUiPreferences,
  subscribeUiPreferences,
} from "@crate/ui/lib/interface-preferences";
import { aiActionKind, aiOrbLook, type AiActionKind } from "@/lib/ai-actions";
import { cn } from "@crate/ui/lib/cn";

export { type AiActionKind } from "@/lib/ai-actions";

/**
 * A running AI action stays disabled and aria-busy, but its orb is the
 * progress signal, so the control keeps full opacity instead of the shared
 * disabled dimming. Pass it as the busy control's `style`.
 */
export const AI_BUSY_CONTROL_STYLE: CSSProperties = { opacity: 1 };

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

const isCrateMotionReduced = () => getUiPreferences().motion === "reduced";

function subscribeOsMotion(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(REDUCED_MOTION_QUERY);
  query.addEventListener?.("change", onChange);
  return () => query.removeEventListener?.("change", onChange);
}

const isOsMotionReduced = () =>
  typeof window.matchMedia === "function" &&
  window.matchMedia(REDUCED_MOTION_QUERY).matches;

/**
 * True when either Crate's `motion` preference or the OS asks for less
 * motion. The library only reads the OS query once, when an orb mounts, so
 * the wrapper follows both live and pauses the orb on its first frame.
 */
export function useAiOrbMotionReduced(): boolean {
  const crate = useSyncExternalStore(
    subscribeUiPreferences,
    isCrateMotionReduced,
    () => false,
  );
  const os = useSyncExternalStore(
    subscribeOsMotion,
    isOsMotionReduced,
    () => false,
  );
  return crate || os;
}

/**
 * The approved running state for Admin AI actions (Diego, 2026-12-03, D1;
 * package switched to @yogesharc/thinking-orbs on 2026-12-19): the action
 * keeps its white Solar glyph at rest and shows this orb while the model
 * works. The look comes from the action kind (see `@/lib/ai-actions`). The
 * orb draws in `currentColor`; Admin's V3 identity is dark-only, so it
 * defaults to white like the glyph it replaces and takes no Crate tint.
 * Crate's own reduced-motion preference and the OS preference both freeze it
 * on one frame.
 */
export function AiThinkingOrb({
  kind,
  actionId,
  label,
  decorative = false,
  size = 20,
  paused,
  className,
}: {
  /** The orb kind; wins over `actionId` when one action runs a different verb. */
  kind?: AiActionKind;
  /** A registered AI action id; its kind comes from `@/lib/ai-actions`. */
  actionId?: string;
  /** Accessible name for the running work, e.g. "Inferring facets". */
  label: string;
  /** Hide it from assistive tech when the control's own text names the work. */
  decorative?: boolean;
  /** Pixels; 20 for controls, 64 for long waits in dialogs. */
  size?: number;
  /** Force the frozen frame; reduced-motion preferences always freeze it. */
  paused?: boolean;
  className?: string;
}) {
  const reduced = useAiOrbMotionReduced();
  const resolved = kind ?? (actionId ? aiActionKind(actionId) : undefined);
  if (!resolved) return null;
  const look = aiOrbLook(resolved);
  return (
    <span
      data-admin-ux="ai-thinking-orb"
      data-ai-orb-kind={resolved}
      data-ai-orb-state={look.state}
      data-ai-orb-variant={look.variant}
      data-ai-orb-motion={paused || reduced ? "static" : "live"}
      style={{ "--ai-orb-size": `${size}px` } as CSSProperties}
      className={cn("inline-flex shrink-0 text-white", className)}
    >
      <Orb
        {...look}
        size={size}
        // Buttons size every descendant svg that has no size-* class (18 px),
        // which would shrink the orb; the class keeps it at its own size.
        className="size-(--ai-orb-size) shrink-0"
        paused={paused || reduced}
        // Without a label the library marks the svg aria-hidden itself.
        label={decorative ? undefined : label}
      />
    </span>
  );
}
