import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from "react";
import {
  MODE_FRAMES,
  resolvePreset,
  type OrbFrame,
  type OrbSize,
  type OrbState,
} from "thinking-orbs/engine";

/* Review-only prototype of a future Admin `AIOrb`. It drives the
   thinking-orbs geometry engine with its own painter so depth maps to Crate
   cyan instead of the library's grayscale ink: near dots read as an ice
   cyan, far dots as `--accent-action` at low alpha. Colours come from the
   tokens at runtime, so the orb follows the substrate it is painted on. */

export type CrateOrbState = Extract<
  OrbState,
  "searching" | "connecting" | "composing" | "shaping" | "breathing"
>;

const LABELS: Record<CrateOrbState, string> = {
  searching: "Searching",
  connecting: "Connecting",
  composing: "Composing",
  shaping: "Shaping",
  breathing: "Thinking",
};

/** Library's representative instant for static frames (reduced motion, paused). */
const STATIC_T = 0.6;

type Rgb = readonly [number, number, number];
interface Palette {
  near: Rgb;
  far: Rgb;
  key: string;
}

/* One requestAnimationFrame for every orb on the page. */
const subscribers = new Set<(seconds: number) => void>();
let rafId = 0;
function tick(now: number) {
  for (const draw of subscribers) draw(now / 1000);
  rafId = subscribers.size ? requestAnimationFrame(tick) : 0;
}
function subscribeClock(draw: (seconds: number) => void) {
  subscribers.add(draw);
  if (!rafId) rafId = requestAnimationFrame(tick);
  return () => {
    subscribers.delete(draw);
    if (!subscribers.size && rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  };
}

let parser: CanvasRenderingContext2D | null = null;
function parseColor(value: string, fallback: Rgb): Rgb {
  parser ??= document.createElement("canvas").getContext("2d");
  if (!parser || !value.trim()) return fallback;
  parser.fillStyle = "#000000";
  parser.fillStyle = value.trim();
  const normalized = String(parser.fillStyle);
  if (normalized.startsWith("#") && normalized.length === 7)
    return [1, 3, 5].map((i) =>
      parseInt(normalized.slice(i, i + 2), 16),
    ) as unknown as Rgb;
  const match = normalized.match(/[\d.]+/g);
  return match && match.length >= 3
    ? [Number(match[0]), Number(match[1]), Number(match[2])]
    : fallback;
}

const mix = (a: Rgb, b: Rgb, f: number): Rgb => [
  Math.round(a[0] + (b[0] - a[0]) * f),
  Math.round(a[1] + (b[1] - a[1]) * f),
  Math.round(a[2] + (b[2] - a[2]) * f),
];
const luminance = ([r, g, b]: Rgb) =>
  (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;

function readPalette(element: Element): Palette {
  const style = getComputedStyle(element);
  const token = (name: string) => style.getPropertyValue(name);
  const accent = parseColor(token("--accent-action"), [6, 182, 212]);
  const accentHi = parseColor(token("--accent-action-hi"), [103, 232, 249]);
  const text = parseColor(token("--text-primary"), [241, 245, 249]);
  const canvas = parseColor(token("--surface-canvas"), [10, 10, 15]);
  const darkSubstrate = luminance(canvas) < 0.5;
  // Dark: near dots climb toward ice cyan. Light: near dots deepen toward ink.
  const near = darkSubstrate
    ? mix(accentHi, text, 0.45)
    : mix(accent, text, 0.35);
  const far = accent;
  return { near, far, key: `${near.join()}|${far.join()}` };
}

function paintCrate(
  ctx: CanvasRenderingContext2D,
  frame: OrbFrame,
  palette: Palette,
) {
  // `white` is paper ink (0 = nearest, strongest); depth = 1 - white. A
  // square-root curve lifts the mid-depth dots so small orbs stay legible
  // on the dark substrate while far dots keep a low cyan alpha.
  for (const line of frame.lines) {
    const depth = Math.sqrt(1 - Math.min(1, Math.max(0, line.white)));
    const [r, g, b] = mix(palette.far, palette.near, depth);
    ctx.strokeStyle = `rgba(${r},${g},${b},${(line.a ?? 1) * (0.3 + 0.6 * depth)})`;
    ctx.lineWidth = line.w;
    ctx.beginPath();
    ctx.moveTo(line.x1, line.y1);
    ctx.lineTo(line.x2, line.y2);
    ctx.stroke();
  }
  for (const dot of frame.dots) {
    const depth = Math.sqrt(1 - Math.min(1, Math.max(0, dot.white)));
    const [r, g, b] = mix(palette.far, palette.near, depth);
    ctx.fillStyle = `rgba(${r},${g},${b},${(dot.a ?? 1) * (0.35 + 0.65 * depth)})`;
    ctx.beginPath();
    ctx.arc(dot.x, dot.y, dot.r, 0, Math.PI * 2);
    ctx.fill();
  }
}

function isReduced(element: Element | null) {
  return (
    matchMedia("(prefers-reduced-motion: reduce)").matches ||
    Boolean(element?.closest('[data-crate-motion="reduced"]'))
  );
}

/** System preference, Crate preference on <html>, or any reduced ancestor. */
function useOrbReducedMotion(ref: RefObject<HTMLCanvasElement | null>) {
  const [reduced, setReduced] = useState(false);
  useLayoutEffect(() => {
    const update = () => setReduced(isReduced(ref.current));
    update();
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    media.addEventListener("change", update);
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, {
      attributes: true,
      subtree: true,
      attributeFilter: ["data-crate-motion"],
    });
    return () => {
      media.removeEventListener("change", update);
      observer.disconnect();
    };
  }, [ref]);
  return reduced;
}

/** Token colours, re-read when the root theme attributes or OS scheme change. */
function useOrbPalette(ref: RefObject<HTMLCanvasElement | null>) {
  const [palette, setPalette] = useState<Palette | null>(null);
  useLayoutEffect(() => {
    const update = () => {
      if (!ref.current) return;
      const next = readPalette(ref.current);
      setPalette((current) => (current?.key === next.key ? current : next));
    };
    update();
    const media = matchMedia("(prefers-color-scheme: dark)");
    media.addEventListener("change", update);
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "style", "data-theme"],
    });
    return () => {
      media.removeEventListener("change", update);
      observer.disconnect();
    };
  }, [ref]);
  return palette;
}

export function CrateOrb({
  state,
  size = 20,
  paused = false,
  cssSize,
  label,
  className,
}: {
  state: CrateOrbState;
  size?: OrbSize;
  /** Render one static representative frame instead of animating. */
  paused?: boolean;
  /** Display size in CSS px; the preset still draws at `size` (e.g. 16 = scaled 20). */
  cssSize?: number;
  label?: string;
  className?: string;
}) {
  const ref = useRef<HTMLCanvasElement | null>(null);
  const reduced = useOrbReducedMotion(ref);
  const palette = useOrbPalette(ref);
  const still = paused || reduced;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !palette) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(size * dpr);
    canvas.height = Math.round(size * dpr);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const { mode, speed, opts } = resolvePreset(state, size);
    const frameAt = MODE_FRAMES[mode];
    const draw = (t: number) => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, size, size);
      paintCrate(ctx, frameAt(size, t, opts), palette);
    };

    if (still) {
      draw(STATIC_T);
      return;
    }

    let visible = true;
    let hidden = document.visibilityState === "hidden";
    let unsubscribe: (() => void) | null = null;
    const sync = () => {
      const run = visible && !hidden;
      if (run && !unsubscribe)
        unsubscribe = subscribeClock((seconds) => draw(seconds * speed));
      else if (!run && unsubscribe) {
        unsubscribe();
        unsubscribe = null;
      }
    };
    draw((performance.now() / 1000) * speed);
    const io = new IntersectionObserver(([entry]) => {
      visible = entry?.isIntersecting ?? true;
      sync();
    });
    io.observe(canvas);
    const onVisibility = () => {
      hidden = document.visibilityState === "hidden";
      sync();
    };
    document.addEventListener("visibilitychange", onVisibility);
    sync();
    return () => {
      unsubscribe?.();
      io.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [state, size, still, palette]);

  const display = cssSize ?? size;
  return (
    <canvas
      ref={ref}
      role="img"
      aria-label={label ?? LABELS[state]}
      data-orb-state={state}
      data-orb-motion={still ? "static" : "live"}
      className={className}
      style={{ width: display, height: display, display: "block" }}
    />
  );
}
