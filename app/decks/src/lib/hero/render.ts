import type { DemoTransition } from "../demo";
import type { HeroFrame, HeroWave } from "./frame";

// The hero's look, read once from the Crate web tokens (never hardcoded).
// Two stacked decks with their waveforms and a playhead, the Smart Mix plan
// between them (gain curves, entry point, bass handoff, playhead) and the
// crossfader below. Everything is drawn from the same render that sounds.

export interface HeroTheme {
  bg: string;
  fg: string;
  fg2: string;
  line: string;
  cyan: string;
  cyanHi: string;
  amber: string;
  mono: string;
}

export function readTheme(): HeroTheme {
  const styles = getComputedStyle(document.documentElement);
  const get = (name: string) => styles.getPropertyValue(name).trim();
  return {
    bg: get("--bg"),
    fg: get("--fg"),
    fg2: get("--fg-2"),
    line: get("--line"),
    cyan: get("--cyan"),
    cyanHi: get("--cyan-hi"),
    amber: get("--amber"),
    mono: get("--mono"),
  };
}

export interface HeroSize {
  w: number;
  h: number;
  dpr: number;
}

interface Lane {
  x: number;
  y: number;
  w: number;
  h: number;
}

function drawWave(
  ctx: CanvasRenderingContext2D,
  wave: HeroWave,
  lane: Lane,
  color: string,
  gain: number,
) {
  const { x, y, w, h } = lane;
  const middle = y + h / 2;
  ctx.strokeStyle = color;
  ctx.globalAlpha = 0.25;
  ctx.beginPath();
  ctx.moveTo(x, middle);
  ctx.lineTo(x + w, middle);
  ctx.stroke();
  ctx.globalAlpha = 0.35 + 0.65 * gain;
  ctx.fillStyle = color;
  const peaks = wave.peaks;
  for (let px = 0; px < w; ++px) {
    const bin = Math.min(peaks.length - 1, Math.floor((px / w) * peaks.length));
    const peak = Math.max(0.02, peaks[bin]) * (h / 2 - 2);
    ctx.fillRect(x + px, middle - peak, 1, peak * 2);
  }
  // The playhead sits at the window's centre, on the deck's play position
  ctx.globalAlpha = 1;
  ctx.strokeStyle = color;
  ctx.beginPath();
  ctx.moveTo(x + w / 2, y);
  ctx.lineTo(x + w / 2, y + h);
  ctx.stroke();
}

function drawPlan(
  ctx: CanvasRenderingContext2D,
  demo: DemoTransition,
  frame: HeroFrame,
  theme: HeroTheme,
  lane: Lane,
) {
  const { startS, endS, entryS, bassHandoffS } = demo.plan;
  const span = Math.max(0.001, endS - startS);
  const x = (tS: number) => lane.x + ((tS - startS) / span) * lane.w;
  const y = (gain: number) => lane.y + lane.h - gain * lane.h;

  ctx.strokeStyle = theme.line;
  ctx.strokeRect(lane.x, lane.y, lane.w, lane.h);

  // The gain curves of the whole transition, as the director applied them
  for (const [curve, color] of [
    [demo.curves.gainOut, theme.cyan],
    [demo.curves.gainIn, theme.amber],
  ] as const) {
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < curve.length; ++i) {
      const tS = i / demo.curves.rateHz;
      if (tS < startS || tS > endS) continue;
      const px = x(tS);
      const py = y(curve[i]);
      if (started) {
        ctx.lineTo(px, py);
      } else {
        ctx.moveTo(px, py);
        started = true;
      }
    }
    ctx.stroke();
  }
  ctx.lineWidth = 1;

  // The incoming track's entry point and the bass handoff
  ctx.strokeStyle = theme.fg2;
  ctx.setLineDash([3, 4]);
  for (const marker of [entryS, bassHandoffS]) {
    if (marker === null) continue;
    ctx.beginPath();
    ctx.moveTo(x(marker), lane.y);
    ctx.lineTo(x(marker), lane.y + lane.h);
    ctx.stroke();
  }
  ctx.setLineDash([]);
  if (bassHandoffS !== null) {
    ctx.fillStyle = frame.bassHandedOff ? theme.amber : theme.fg2;
    const cx = x(bassHandoffS);
    const cy = lane.y + lane.h / 2;
    ctx.beginPath();
    ctx.moveTo(cx, cy - 5);
    ctx.lineTo(cx + 5, cy);
    ctx.lineTo(cx, cy + 5);
    ctx.lineTo(cx - 5, cy);
    ctx.fill();
  }

  // The playhead running through the plan
  ctx.strokeStyle = theme.fg;
  const playhead = x(Math.min(endS, Math.max(startS, frame.tS)));
  ctx.beginPath();
  ctx.moveTo(playhead, lane.y - 4);
  ctx.lineTo(playhead, lane.y + lane.h + 4);
  ctx.stroke();
}

function drawCrossfader(
  ctx: CanvasRenderingContext2D,
  frame: HeroFrame,
  theme: HeroTheme,
  lane: Lane,
) {
  const middle = lane.y + lane.h / 2;
  ctx.strokeStyle = theme.line;
  ctx.beginPath();
  ctx.moveTo(lane.x, middle);
  ctx.lineTo(lane.x + lane.w, middle);
  ctx.stroke();
  ctx.fillStyle = theme.fg;
  const x = lane.x + frame.xfader * lane.w;
  ctx.fillRect(x - 2, lane.y + 2, 4, lane.h - 4);
}

export function drawFrame(
  ctx: CanvasRenderingContext2D,
  frame: HeroFrame,
  theme: HeroTheme,
  size: HeroSize,
  demo: DemoTransition,
): void {
  const { w, h, dpr } = size;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const pad = Math.max(12, w * 0.03);
  const width = w - 2 * pad;
  const deckH = h * 0.22;
  const gap = h * 0.045;
  const planY = pad + deckH + gap;
  const planH = h * 0.3;
  const outgoing: Lane = { x: pad, y: pad, w: width, h: deckH };
  const incoming: Lane = { x: pad, y: planY + planH + gap, w: width, h: deckH };
  const plan: Lane = { x: pad, y: planY, w: width, h: planH };

  drawWave(ctx, frame.waveOut, outgoing, theme.cyan, frame.gainOut);
  drawWave(ctx, frame.waveIn, incoming, theme.amber, frame.gainIn);
  drawPlan(ctx, demo, frame, theme, plan);
  drawCrossfader(ctx, frame, theme, {
    x: w / 2 - width * 0.25,
    y: incoming.y + deckH + gap,
    w: width * 0.5,
    h: 20,
  });
}
