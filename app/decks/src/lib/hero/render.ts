import type { DemoTransition } from "../demo";
import type { HeroFrame, HeroWave } from "./frame";

// The hero as Decks looks (GU1 mockups and the app's TransitionPlanView):
// two stacked deck waveforms with the three-band palette, the Smart Mix
// plan as a StackMap-grammar instrument (rulers, dashed window axes, gain
// connections, cue nodes, mono micro-labels) and the crossfader. Colours
// come from decks-tokens.css, itself from res/crate-design/tokens.json.

export interface HeroTheme {
  fg: string;
  fg2: string;
  panel: string;
  muted: string;
  subtle: string;
  faint: string;
  line: string;
  cyanHi: string;
  waveAccent: [string, string, string];
  waveNeutral: [string, string, string];
  mono: string;
}

export function readTheme(): HeroTheme {
  const styles = getComputedStyle(document.documentElement);
  const get = (name: string) => styles.getPropertyValue(name).trim();
  return {
    fg: get("--fg"),
    fg2: get("--fg-2"),
    panel: get("--decks-bg-panel"),
    muted: get("--decks-text-muted"),
    subtle: get("--decks-text-subtle"),
    faint: get("--decks-text-faint"),
    line: get("--line"),
    cyanHi: get("--cyan-hi"),
    waveAccent: [
      get("--decks-wave-low-accent"),
      get("--decks-wave-mid-accent"),
      get("--decks-wave-high-accent"),
    ],
    waveNeutral: [
      get("--decks-wave-low-neutral"),
      get("--decks-wave-mid-neutral"),
      get("--decks-wave-high-neutral"),
    ],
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

const BAND_AMPLITUDES = [0.92, 0.62, 0.4];

function mono(ctx: CanvasRenderingContext2D, theme: HeroTheme, px: number, caps = true): void {
  ctx.font = `${px}px ${theme.mono}`;
  if (caps && "letterSpacing" in ctx) {
    (ctx as CanvasRenderingContext2D & { letterSpacing: string }).letterSpacing =
      `${(px * 0.12).toFixed(2)}px`;
  }
}

function drawWave(
  ctx: CanvasRenderingContext2D,
  wave: HeroWave,
  lane: Lane,
  palette: [string, string, string],
  letter: string,
  gain: number,
  theme: HeroTheme,
) {
  const { x, y, w, h } = lane;
  const middle = Math.floor(y + h / 2) + 0.5;
  const peaks = wave.peaks;

  // The deck's letter, as the app's waveform corner
  mono(ctx, theme, 11);
  ctx.fillStyle = theme.faint;
  ctx.fillText(letter, x, y + 4);

  // Three bands, one path each: the layered palette of the GU1 waveforms
  for (let band = 0; band < 3; ++band) {
    ctx.strokeStyle = palette[band];
    ctx.globalAlpha = 0.45 + 0.55 * gain;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let px = 0; px < w; ++px) {
      const bin = Math.min(peaks.length - 1, Math.floor((px / w) * peaks.length));
      const amplitude = peaks[bin] * BAND_AMPLITUDES[band] * (h / 2 - 4);
      if (amplitude < 0.3) continue;
      ctx.moveTo(x + px + 0.5, middle - amplitude);
      ctx.lineTo(x + px + 0.5, middle + amplitude);
    }
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  // The playhead and its triangles, on the deck's play position
  const px = Math.floor(x + w / 2) + 0.5;
  ctx.strokeStyle = theme.fg;
  ctx.beginPath();
  ctx.moveTo(px, y);
  ctx.lineTo(px, y + h);
  ctx.stroke();
  ctx.fillStyle = theme.fg;
  ctx.beginPath();
  ctx.moveTo(px - 4, y);
  ctx.lineTo(px + 4, y);
  ctx.lineTo(px, y + 5);
  ctx.fill();
  ctx.beginPath();
  ctx.moveTo(px - 4, y + h);
  ctx.lineTo(px + 4, y + h);
  ctx.lineTo(px, y + h - 5);
  ctx.fill();
}

function node(ctx: CanvasRenderingContext2D, x: number, y: number, colour: string, theme: HeroTheme) {
  ctx.fillStyle = theme.panel;
  ctx.strokeStyle = colour;
  ctx.lineWidth = 1.25;
  ctx.beginPath();
  ctx.arc(x, y, 4, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();
  ctx.lineWidth = 1;
}

function drawPlan(
  ctx: CanvasRenderingContext2D,
  demo: DemoTransition,
  frame: HeroFrame,
  theme: HeroTheme,
  lane: Lane,
) {
  const { startS, endS, entryS, bassHandoffS } = demo.plan;
  const span = endS - startS;
  // The transition with its musical context around it, as the assistant's
  const windowStart = Math.max(0, startS - span * 0.45);
  const windowEnd = Math.min(demo.durationS, endS + span * 0.45);
  const x = (tS: number) => lane.x + ((tS - windowStart) / (windowEnd - windowStart)) * lane.w;
  const yOut = lane.y + 26;
  const yIn = lane.y + lane.h - 34;

  // The transition window, dashed axes and its title
  mono(ctx, theme, 10);
  ctx.fillStyle = theme.subtle;
  const title = `TRANSITION · ${demo.mode.toUpperCase()} · ${Math.round(span)} S`;
  ctx.fillText(title, (lane.x + lane.w) / 2 - ctx.measureText(title).width / 2, lane.y);
  ctx.strokeStyle = theme.line;
  ctx.setLineDash([4, 4]);
  for (const at of [startS, endS]) {
    ctx.beginPath();
    ctx.moveTo(Math.floor(x(at)) + 0.5, yOut - 14);
    ctx.lineTo(Math.floor(x(at)) + 0.5, yIn + 14);
    ctx.stroke();
  }
  ctx.setLineDash([]);

  // The rulers: the outgoing deck above, the incoming below, silent
  // (dotted) before its entry
  ctx.strokeStyle = theme.faint;
  ctx.beginPath();
  ctx.moveTo(lane.x, yOut + 0.5);
  ctx.lineTo(lane.x + lane.w, yOut + 0.5);
  ctx.stroke();
  ctx.setLineDash([1, 4]);
  ctx.beginPath();
  ctx.moveTo(lane.x, yIn + 0.5);
  ctx.lineTo(x(entryS), yIn + 0.5);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.beginPath();
  ctx.moveTo(x(entryS), yIn + 0.5);
  ctx.lineTo(lane.x + lane.w, yIn + 0.5);
  ctx.stroke();

  // The gain connections: the outgoing deck gives way, the incoming takes over
  const gainY = (gain: number) => yOut + (1 - gain) * (yIn - yOut);
  for (const [curve, colour, invert] of [
    [demo.curves.gainOut, theme.waveAccent[1], false],
    [demo.curves.gainIn, theme.waveNeutral[2], true],
  ] as const) {
    ctx.strokeStyle = colour;
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < curve.length; ++i) {
      const tS = i / demo.curves.rateHz;
      if (tS < startS || tS > endS) continue;
      const px = x(tS);
      const py = invert ? yOut + curve[i] * (yIn - yOut) : gainY(curve[i]);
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

  // The bass swap: a dashed axis, a node and its name
  if (bassHandoffS !== null) {
    const bx = Math.floor(x(bassHandoffS)) + 0.5;
    const colour = frame.bassHandedOff ? theme.cyanHi : theme.muted;
    ctx.strokeStyle = theme.line;
    ctx.setLineDash([3, 4]);
    ctx.beginPath();
    ctx.moveTo(bx, yOut);
    ctx.lineTo(bx, yIn);
    ctx.stroke();
    ctx.setLineDash([]);
    node(ctx, bx, (yOut + yIn) / 2, colour, theme);
    mono(ctx, theme, 9);
    ctx.fillStyle = colour;
    ctx.fillText("BASS SWAP", bx + 10, (yOut + yIn) / 2 - 8);
  }

  // The cues: the incoming deck's entry below, the outgoing deck's exit above
  mono(ctx, theme, 9);
  node(ctx, x(entryS), yIn, theme.waveNeutral[2], theme);
  ctx.fillStyle = theme.subtle;
  ctx.fillText("ENTRY", x(entryS) + 9, yIn + 16);
  node(ctx, x(endS), yOut, theme.waveAccent[1], theme);
  ctx.fillText("EXIT", x(endS) + 9, yOut - 10);

  // The playhead; the demo's clock sits at the instrument's corner, as a
  // readout (no label chasing the playhead into other labels)
  const playhead = Math.floor(x(Math.min(windowEnd, Math.max(windowStart, frame.tS)))) + 0.5;
  ctx.strokeStyle = theme.fg;
  ctx.beginPath();
  ctx.moveTo(playhead, yOut - 18);
  ctx.lineTo(playhead, yIn + 18);
  ctx.stroke();
  const seconds = Math.floor(frame.tS % 60);
  const clock = `${Math.floor(frame.tS / 60)}:${String(seconds).padStart(2, "0")}.${Math.floor(
    (frame.tS % 1) * 10,
  )}`;
  mono(ctx, theme, 10, false);
  ctx.fillStyle = theme.fg;
  const legend = lane.w >= 640;
  ctx.fillText(
    clock,
    lane.x + lane.w - ctx.measureText(clock).width,
    legend ? lane.y + 4 : lane.y + lane.h - 4,
  );

  // The legend, only where it does not crowd the instrument
  if (legend) {
    mono(ctx, theme, 9);
    let lx = lane.x;
    const ly = lane.y + lane.h - 4;
    const item = (label: string, draw: () => void) => {
      draw();
      ctx.fillStyle = theme.faint;
      ctx.fillText(label, lx + 24, ly + 3);
      lx += ctx.measureText(label).width + 56;
    };
    item("Gain", () => {
      ctx.strokeStyle = theme.muted;
      ctx.beginPath();
      ctx.moveTo(lx, ly);
      ctx.lineTo(lx + 16, ly);
      ctx.stroke();
    });
    item("Bass swap", () => {
      ctx.strokeStyle = theme.muted;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(lx, ly);
      ctx.lineTo(lx + 16, ly);
      ctx.stroke();
      ctx.setLineDash([]);
    });
    item("Transition window", () => {
      ctx.strokeStyle = theme.muted;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(lx, ly - 5);
      ctx.lineTo(lx, ly + 5);
      ctx.stroke();
      ctx.setLineDash([]);
    });
    item("Entry cue", () => {
      node(ctx, lx + 6, ly, theme.muted, theme);
    });
  }
}

function drawCrossfader(ctx: CanvasRenderingContext2D, frame: HeroFrame, theme: HeroTheme, lane: Lane) {
  const middle = Math.floor(lane.y + lane.h / 2) + 0.5;
  mono(ctx, theme, 10);
  ctx.fillStyle = theme.subtle;
  ctx.fillText("A", lane.x - 14, middle + 4);
  ctx.fillText("B", lane.x + lane.w + 8, middle + 4);
  ctx.strokeStyle = theme.faint;
  ctx.beginPath();
  ctx.moveTo(lane.x, middle);
  ctx.lineTo(lane.x + lane.w, middle);
  ctx.stroke();
  for (let i = 0; i <= 10; ++i) {
    const tx = Math.floor(lane.x + (i / 10) * lane.w) + 0.5;
    ctx.beginPath();
    ctx.moveTo(tx, middle - 4);
    ctx.lineTo(tx, middle + 4);
    ctx.stroke();
  }
  const hx = Math.floor(lane.x + frame.xfader * lane.w) + 0.5;
  ctx.strokeStyle = theme.fg;
  ctx.strokeRect(hx - 4, middle - 9, 8, 18);
  ctx.beginPath();
  ctx.moveTo(hx, middle - 9);
  ctx.lineTo(hx, middle + 9);
  ctx.stroke();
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
  const pad = Math.max(20, w * 0.035);
  const width = w - 2 * pad;
  const waveH = Math.max(64, h * 0.18);
  const gap = Math.max(12, h * 0.035);
  const waveA: Lane = { x: pad, y: 10, w: width, h: waveH };
  const waveB: Lane = { x: pad, y: waveA.y + waveH + gap, w: width, h: waveH };
  const plan: Lane = {
    x: pad,
    y: waveB.y + waveH + gap * 1.5,
    w: width,
    h: Math.max(150, h * 0.36),
  };
  const xfader: Lane = {
    x: w / 2 - width * 0.22,
    y: plan.y + plan.h + gap,
    w: width * 0.44,
    h: 24,
  };

  drawWave(ctx, frame.waveOut, waveA, theme.waveAccent, "A", frame.gainOut, theme);
  drawWave(ctx, frame.waveIn, waveB, theme.waveNeutral, "B", frame.gainIn, theme);
  drawPlan(ctx, demo, frame, theme, plan);
  drawCrossfader(ctx, frame, theme, xfader);
}
