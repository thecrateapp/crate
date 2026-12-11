// Writes a HeroState into the hero's markup. Nothing is painted per frame:
// the waveforms, overviews and plan are painted once and moved by the
// compositor, and the widgets are rewritten only when they change. A hero
// that repainted its canvases every frame stuttered on a 4K screen.
import { DECK_COLOUR, DECK_WAVE, T, faderSvg, icon, knobSvg, monoLabel, phraseSvg, vuSvg } from "../../hero-skin/widgets.js";
import { clamp, sampleAt, type DeckState, type HeroMix, type HeroState } from "./mix.ts";

type Side = "A" | "B";
type Paint = (g: CanvasRenderingContext2D) => void;

/// A whole number of device pixels at the usual scales, so tiles join.
const TILE = 600;
const HEAD = 28;
/// SVG widgets are rewritten at most this often.
const WIDGET_MS = 50;

const ratio = () => Math.min(2, window.devicePixelRatio || 1);

function sized(canvas: HTMLCanvasElement, w: number, h: number): CanvasRenderingContext2D {
  canvas.width = Math.round(w * ratio());
  canvas.height = Math.round(h * ratio());
  const g = canvas.getContext("2d")!;
  g.setTransform(ratio(), 0, 0, ratio(), 0, 0);
  return g;
}

function div(style: Partial<CSSStyleDeclaration>): HTMLDivElement {
  const el = document.createElement("div");
  Object.assign(el.style, style);
  return el;
}

function picture(w: number, h: number, paint: Paint, left = 0): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  paint(sized(canvas, w, h));
  Object.assign(canvas.style, { position: "absolute", left: `${left}px`, top: "0", width: `${w}px`, height: `${h}px` });
  return canvas;
}

const move = (el: HTMLElement, x: number) => {
  el.style.transform = `translate3d(${x}px,0,0)`;
};

function line(g: CanvasRenderingContext2D, x1: number, y1: number, x2: number, y2: number, colour: string, width = 1, dash: number[] = []) {
  g.strokeStyle = colour;
  g.lineWidth = width;
  g.setLineDash(dash);
  g.beginPath();
  g.moveTo(x1, y1);
  g.lineTo(x2, y2);
  g.stroke();
  g.setLineDash([]);
}

function text(g: CanvasRenderingContext2D, value: string, x: number, y: number, colour: string, size = 10, align: CanvasTextAlign = "left") {
  g.fillStyle = colour;
  g.font = `${size}px "JetBrains Mono", monospace`;
  g.letterSpacing = "0.14em";
  g.textAlign = align;
  g.fillText(value, x, y);
  g.letterSpacing = "0px";
}

const maxIn = (values: number[], from: number, to: number) => {
  let max = 0;
  for (let i = Math.max(0, Math.floor(from)); i <= Math.min(values.length - 1, Math.ceil(to) - 1); i++) {
    max = Math.max(max, values[i]);
  }
  return max;
};

/// The two-tone waveform of the skin: peak, body and core layers.
function columns(g: CanvasRenderingContext2D, x0: number, x1: number, mid: number, half: number, palette: string[], peakAt: (x: number) => number, rmsAt: (x: number) => number) {
  const layers: [string, (x: number) => number][] = [
    [palette[0], (x) => Math.pow(peakAt(x), 1.15)],
    [palette[1], (x) => Math.min(peakAt(x), rmsAt(x) * 1.7)],
    [palette[2], (x) => Math.min(peakAt(x), rmsAt(x) * 0.8)],
  ];
  for (const [colour, amplitude] of layers) {
    g.fillStyle = colour;
    for (let x = x0; x < x1; x++) {
      const a = amplitude(x) * half;
      if (a > 0.3) g.fillRect(x, mid - a, 1, 2 * a);
    }
  }
}

export function createStage(root: HTMLElement, mix: HeroMix) {
  const { demo, loop } = mix;
  const { plan, waveform: wave, curves, grid } = demo;
  const find = <E extends Element = HTMLElement>(selector: string, within: Element = root) => within.querySelector<E & HTMLElement>(selector)!;
  const all = (selector: string, within: Element = root) => Array.from(within.querySelectorAll<HTMLElement>(selector));
  const decks = all(".deck");
  const strips = all(".strip");
  const side = (index: number) => ({
    time: all(".deck-number strong", decks[index])[1],
    timeLabel: all(".deck-number .crate-mono-label", decks[index])[1],
    play: all(".transport .tbtn", decks[index])[1],
    lane: find(".next .lane > i", decks[index]),
    tail: find(".next .mono", decks[index]),
    pitch: find(".pitch .fader", decks[index]),
    phraseLabel: find(".phrase .crate-mono-label", decks[index]),
    ruler: find(".phrase-ruler", decks[index]),
    phraseText: find(".phrase .mono", decks[index]),
    gain: all(".knob", strips[index])[0],
    low: all(".knob", strips[index])[3],
    fader: find(".fader", strips[index]),
    vu: find(".vu", strips[index]),
  });
  const sides = { A: side(0), B: side(1) };
  decks.forEach((el, index) => (find(".deck-track", el).dataset.letter = index ? "B" : "A"));
  const waves = all("[data-wave]");
  const overviews = all("[data-overview]");
  const xfader = find(".xfader .fader");
  const mains = all(".master .vu");
  const planHost = find(".plan-stage");

  // Sizes are measured once, and again only when they change
  let boxes = new Map<Element, DOMRect>();
  let memo = new Map<Element, string>();
  let scenes = new Map<Element, { key: string; value: unknown }>();
  const written = new Map<Element, number>();
  const resized = new ResizeObserver(() => forget());
  function forget() {
    boxes = new Map();
    memo = new Map();
    scenes = new Map();
  }
  function box(el: Element) {
    let r = boxes.get(el);
    if (!r) {
      r = el.getBoundingClientRect();
      boxes.set(el, r);
    }
    return r;
  }
  resized.observe(root);

  function patch(el: Element, value: string, write: () => void) {
    if (memo.get(el) === value) return;
    memo.set(el, value);
    write();
  }
  function paced(el: Element, value: string, write: () => void) {
    if (memo.get(el) === value) return;
    const at = performance.now();
    if (at - (written.get(el) ?? -WIDGET_MS) < WIDGET_MS) return;
    written.set(el, at);
    patch(el, value, write);
  }
  /// The elements of a part of the hero, built once for its size.
  function scene<S>(host: Element, size: string, build: () => S): S {
    const wanted = `${size}@${ratio()}`;
    let found = scenes.get(host);
    if (!found || found.key !== wanted) {
      found = { key: wanted, value: build() };
      scenes.set(host, found);
    }
    return found.value as S;
  }

  function knob(el: HTMLElement, label: string, value: number, colour: string) {
    paced(el, value.toFixed(2), () => (el.innerHTML = knobSvg(value, { bipolar: true, colour }) + monoLabel(label)));
  }
  function fader(el: HTMLElement, value: number, horizontal: boolean, colour?: string) {
    const { width, height } = box(el);
    if (!width) return;
    paced(el, `${value.toFixed(3)}:${width}x${height}`, () => (el.innerHTML = faderSvg(Math.round(width), Math.round(height), value, { horizontal, colour })));
  }
  /// A meter is drawn full once; per frame only its dark cover shrinks.
  function meter(el: HTMLElement, level: number, colour?: string) {
    const { width, height } = box(el);
    if (!width) return;
    const w = Math.round(width);
    const h = Math.round(height);
    const parts = scene(el, `${w}x${h}`, () => {
      const lit = div({ position: "absolute", inset: "0" });
      lit.innerHTML = vuSvg(w, h, 1, 0, { colour });
      const cover = div({ position: "absolute", left: "0", top: "4px", width: "100%", height: `${h - 4}px`, background: "#18181d", transformOrigin: "top", willChange: "transform" });
      el.style.position = "relative";
      el.replaceChildren(lit, cover);
      return { cover };
    });
    const dark = clamp((h - 4 - (h - 6) * level) / (h - 4)).toFixed(3);
    patch(parts.cover, dark, () => (parts.cover.style.transform = `scaleY(${dark})`));
  }

  function paintStrip(g: CanvasRenderingContext2D, letter: Side, x0: number, x1: number, h: number, spp: number, start: number) {
    const out = letter === "A";
    const peaks = out ? wave.out : wave.in;
    const rms = out ? wave.outRms : wave.inRms;
    g.translate(-x0, 0);
    for (let n = Math.ceil((start + x0 * spp - grid.downbeatS) / grid.periodS); grid.downbeatS + n * grid.periodS < start + x1 * spp; n++) {
      const x = Math.round((grid.downbeatS + n * grid.periodS - start) / spp) + 0.5;
      line(g, x, 0, x, h, ((n % 4) + 4) % 4 === 0 ? T.waveDownbeat : T.waveBeat);
    }
    const bins = (x: number): [number, number] => [(start + x * spp) * wave.rateHz, (start + (x + 1) * spp) * wave.rateHz];
    columns(g, x0, x1, h / 2, h / 2 - 3, DECK_WAVE[letter], (x) => maxIn(peaks, ...bins(x)), (x) => maxIn(rms, ...bins(x)));
    const colour = DECK_COLOUR[letter];
    const marks: [number | null, string][] = out
      ? [[plan.startS, "MIX START"], [plan.bassHandoffS, "BASS SWAP"], [plan.endS, "EXIT"]]
      : [[plan.entryS, "CUE · INTRO"], [plan.bassHandoffS, "BASS SWAP"]];
    for (const [time, name] of marks) {
      if (time === null) continue;
      const x = Math.round((time - start) / spp) + 0.5;
      line(g, x, 0, x, h, colour);
      g.fillStyle = "rgba(10,10,15,0.78)";
      g.fillRect(x + 1, h - 17, name.length * 6.8 + 10, 16);
      text(g, name, x + 6, h - 6, colour, 9);
    }
  }

  function drawWave(host: HTMLElement, letter: Side, tS: number) {
    const { width, height } = box(host);
    const w = Math.round(width);
    const h = Math.round(height);
    if (!w) return;
    const seconds = w < 700 ? 9 : 17;
    const spp = seconds / w;
    const start = -seconds / 2;
    const parts = scene(host, `${w}x${h}`, () => {
      const length = Math.ceil((demo.durationS + seconds) / spp);
      const reel = div({ position: "absolute", left: "0", top: "0", height: `${h}px`, willChange: "transform" });
      const tiles: HTMLCanvasElement[] = [];
      for (let x0 = 0; x0 < length; x0 += TILE) {
        const x1 = Math.min(length, x0 + TILE);
        const tile = picture(x1 - x0, h, (g) => paintStrip(g, letter, x0, x1, h, spp, start), x0);
        tiles.push(tile);
        reel.append(tile);
      }
      const playhead = picture(10, h, (g) => {
        line(g, 5.5, 0, 5.5, h, T.textPrimary);
        g.fillStyle = T.textPrimary;
        g.beginPath();
        g.moveTo(1.5, 0);
        g.lineTo(9.5, 0);
        g.lineTo(5.5, 5);
        g.moveTo(1.5, h);
        g.lineTo(9.5, h);
        g.lineTo(5.5, h - 5);
        g.fill();
      }, Math.round(w / 2) - 5);
      host.style.position = "relative";
      host.replaceChildren(reel, playhead);
      return { reel, tiles, first: -1 };
    });
    // Before its entry the incoming deck waits on its cue
    const at = letter === "A" ? tS : Math.max(tS, plan.entryS);
    const offset = (at - seconds / 2 - start) / spp;
    const first = Math.floor(offset / TILE);
    if (first !== parts.first) {
      parts.first = first;
      const last = Math.floor((offset + w) / TILE) + 1;
      parts.tiles.forEach((tile, n) => (tile.style.display = n >= first && n <= last ? "block" : "none"));
    }
    move(parts.reel, -offset);
  }

  function drawOverview(host: HTMLElement, letter: Side, tS: number) {
    const { width, height } = box(host);
    const w = Math.round(width);
    const h = Math.round(height);
    if (!w || !h) return;
    const out = letter === "A";
    const s0 = out ? 0 : plan.entryS;
    const length = (out ? plan.endS : demo.durationS) - s0;
    const x = (s: number) => clamp((s - s0) / length) * (w - 1);
    const parts = scene(host, `${w}x${h}`, () => {
      const peaks = out ? wave.out : wave.in;
      const rms = out ? wave.outRms : wave.inRms;
      const bins = (px: number): [number, number] => [(s0 + (px / w) * length) * wave.rateHz, (s0 + ((px + 1) / w) * length) * wave.rateHz];
      const body = picture(w, h, (g) => columns(g, 0, w, h / 2, h / 2 - 8, DECK_WAVE[letter], (px) => maxIn(peaks, ...bins(px)), (px) => maxIn(rms, ...bins(px))));
      const played = div({ position: "absolute", left: "0", top: "0", width: `${w}px`, height: `${h - 3}px`, background: "rgba(10,10,15,0.55)", transformOrigin: "left", willChange: "transform" });
      const span = picture(w, h, (g) => line(g, x(plan.startS), h - 1.5, x(plan.endS), h - 1.5, DECK_COLOUR[letter], 1.5, [1, 5]));
      const playhead = div({ position: "absolute", left: "0", top: "0", width: "1px", height: `${h}px`, background: T.textPrimary, willChange: "transform" });
      host.replaceChildren(body, played, span, playhead);
      return { played, playhead };
    });
    parts.played.style.transform = `scaleX(${x(tS) / w})`;
    move(parts.playhead, x(tS));
  }

  /// The Smart Mix plan with the grammar of the skin's plan view, drawn from
  /// the curves Decks applied: still layers, of which the lit one is
  /// uncovered up to the playhead.
  function buildPlan(w: number, h: number) {
    const narrow = w < 700;
    const left = narrow ? 46 : 128;
    const right = narrow ? 6 : 24;
    const x = (s: number) => left + ((s - loop.fromS) / (loop.toS - loop.fromS)) * (w - left - right);
    const yA = narrow ? 44 : 38;
    const yB = h - (narrow ? 30 : 36);
    const laneH = (yB - yA - 28) / 3;
    const laneY = (k: number) => yA + 14 + k * laneH;
    const lanes: [string, [number[], Side | null, number[]][]][] = [
      ["GAIN", [[curves.gainOut, "A", [9, 4]], [curves.gainIn, "B", [9, 4]]]],
      [narrow ? "LOW" : "LOW EQ", [[curves.lowOut, "A", [3, 4]], [curves.lowIn, "B", [3, 4]]]],
      [narrow ? "XFADE" : "CROSSFADER", [[curves.xfader, null, []]]],
    ];
    const strokes = (g: CanvasRenderingContext2D, alpha: number) =>
      lanes.forEach(([, series], k) => {
        const top = laneY(k) + 5;
        const bottom = laneY(k) + laneH - 5;
        for (const [values, letter, dash] of series) {
          // each deck's curve only while its deck sounds
          const a = letter === "B" ? Math.max(loop.fromS, plan.entryS + 0.2) : loop.fromS;
          const b = letter === "A" ? Math.min(loop.toS, plan.endS - 0.1) : loop.toS;
          g.globalAlpha = alpha;
          g.strokeStyle = letter ? DECK_COLOUR[letter] : T.accentHi;
          g.lineWidth = 1.5;
          g.setLineDash(dash);
          g.beginPath();
          for (let s = a, first = true; ; s = Math.min(b, s + 1 / curves.rateHz), first = false) {
            const py = bottom - sampleAt(values, curves.rateHz, s) * (bottom - top);
            if (first) g.moveTo(x(s), py);
            else g.lineTo(x(s), py);
            if (s >= b) break;
          }
          g.stroke();
          g.setLineDash([]);
          g.globalAlpha = 1;
        }
      });
    const under = picture(w, h, (g) => {
      for (const s of [plan.startS, plan.endS]) line(g, x(s), 14, x(s), h - 12, T.textFaint, 1, [1, 7]);
      const bars = Math.abs(mix.bars - Math.round(mix.bars)) < 0.15 ? ` · ${Math.round(mix.bars)} BARS` : "";
      text(g, `TRANSITION · ${Math.round(plan.endS - plan.startS)} S${bars}`, (x(plan.startS) + x(plan.endS)) / 2, 11, T.accentHi, 10, "center");
      const rulers: [number, Side, string, number][] = [[yA, "A", demo.outgoing.artist, 0], [yB, "B", demo.incoming.artist, plan.entryS]];
      for (const [y, letter, artist, from] of rulers) {
        const up = letter === "A" ? -1 : 1;
        if (from > loop.fromS) line(g, left, y, x(from), y, T.border, 1, [1, 5]);
        line(g, Math.max(left, x(from)), y, w - right, y, T.border);
        for (let n = Math.ceil((Math.max(loop.fromS, from) - grid.downbeatS) / grid.periodS); grid.downbeatS + n * grid.periodS < loop.toS; n++) {
          const bx = Math.round(x(grid.downbeatS + n * grid.periodS)) + 0.5;
          const bar = ((n % 4) + 4) % 4 === 0;
          const phrase = ((n % 16) + 16) % 16 === 0;
          line(g, bx, y, bx, y + up * (phrase ? 10 : bar ? 7 : 3), phrase ? T.textMuted : bar ? T.textFaint : T.border);
        }
        const name = artist.length > 13 ? `${artist.slice(0, 12)}…` : artist;
        text(g, narrow ? letter : `${letter} · ${name}`.toUpperCase(), 0, y - 3, DECK_COLOUR[letter], 10.5);
        text(g, letter === "A" ? (narrow ? "OUT" : "OUTGOING") : narrow ? "IN" : "INCOMING", 0, y + 11, T.textSubtle, 9);
      }
      lanes.forEach(([name], k) => {
        text(g, name, 0, laneY(k) + laneH / 2 + 3, T.textMuted, 9.5);
        line(g, left, laneY(k) + laneH - 0.5, w - right, laneY(k) + laneH - 0.5, T.borderSubtle);
      });
      strokes(g, 0.34);
    });
    const lit = picture(w, h, (g) => strokes(g, 1));
    const over = picture(w, h, (g) => {
      const arrow = (px: number, y1: number, y2: number, dash: number[]) => {
        line(g, px, y1, px, y2, T.accentHi, 1.25, dash);
        line(g, px - 3.5, y2 - 6, px, y2, T.accentHi, 1.25);
        line(g, px + 3.5, y2 - 6, px, y2, T.accentHi, 1.25);
      };
      arrow(x(plan.entryS), yA + 7, yB - 8, []);
      if (plan.bassHandoffS !== null) {
        arrow(x(plan.bassHandoffS), yA + 7, yB - 8, [3, 4]);
        g.fillStyle = T.bgApp;
        g.fillRect(x(plan.bassHandoffS) + 4, laneY(0) - 3, narrow ? 70 : 76, 13);
        text(g, "BASS SWAP", x(plan.bassHandoffS) + 7, laneY(0) + 7, T.accentHi, 9.5);
      }
      const node = (s: number, y: number, name: string, active: boolean, below: boolean) => {
        g.beginPath();
        g.arc(x(s), y, active ? 5.5 : 4.5, 0, Math.PI * 2);
        g.fillStyle = active ? T.accent : T.bgApp;
        g.fill();
        g.strokeStyle = T.accentHi;
        g.lineWidth = active ? 1.75 : 1.25;
        g.stroke();
        text(g, name, x(s), below ? y + 24 : y - 17, T.textPrimary, 9.5, "center");
      };
      node(plan.startS, yA, "MIX START", false, false);
      node(plan.endS, yA, "A OUT", false, false);
      node(plan.entryS, yB, narrow ? "ENTRY" : "ENTRY · INTRO CUE", true, true);
    });
    const clip = div({ position: "absolute", inset: "0", overflow: "hidden", willChange: "transform" });
    lit.style.willChange = "transform";
    clip.append(lit);
    const centre = Math.floor(HEAD / 2) + 0.5;
    const playhead = div({ position: "absolute", left: "0", top: "0", width: `${HEAD}px`, height: `${h}px`, willChange: "transform" });
    const pulse = div({ position: "absolute", left: `${centre - 12}px`, top: `${yA - 12}px`, width: "24px", height: "24px", boxSizing: "border-box", border: `1.5px solid ${T.accentHi}`, borderRadius: "50%", willChange: "transform, opacity" });
    playhead.append(
      picture(HEAD, h, (g) => {
        line(g, centre, yA - 12, centre, yB + 12, "rgba(241,245,249,0.6)");
        g.beginPath();
        g.arc(centre, yA, 3, 0, Math.PI * 2);
        g.fillStyle = T.textPrimary;
        g.fill();
      }),
      pulse,
    );
    planHost.style.position = "relative";
    planHost.replaceChildren(under, clip, over, playhead);
    return { x, clip, lit, playhead, pulse };
  }

  function drawPlan(state: HeroState) {
    const { width, height } = box(planHost);
    const w = Math.round(width);
    const h = Math.round(height);
    if (!w || !h) return;
    const parts = scene(planHost, `${w}x${h}`, () => buildPlan(w, h));
    const at = parts.x(clamp(state.tS, loop.fromS, loop.toS));
    const hidden = Math.round((w - at) * ratio()) / ratio();
    move(parts.clip, -hidden);
    move(parts.lit, hidden);
    move(parts.playhead, at - HEAD / 2);
    parts.pulse.style.transform = `scale(${(5 + state.pulse * 7) / 12})`;
    parts.pulse.style.opacity = String(0.7 * (1 - state.pulse));
  }

  function drawSide(letter: Side, deck: DeckState, pitch: number) {
    const parts = sides[letter];
    const colour = DECK_COLOUR[letter];
    knob(parts.gain, "Gain", deck.gainKnob, colour);
    knob(parts.low, "Low", deck.lowKnob, colour);
    fader(parts.fader, 1, false, colour);
    fader(parts.pitch, pitch, false);
    meter(parts.vu, deck.meter, colour);
    patch(parts.play, String(deck.playing), () => {
      parts.play.toggleAttribute("data-on", deck.playing);
      parts.play.innerHTML = icon(deck.playing ? "pause-bold" : "play-bold");
    });
    patch(parts.time, deck.deck.big, () => (parts.time.textContent = deck.deck.big));
    patch(parts.timeLabel, deck.deck.label, () => (parts.timeLabel.textContent = deck.deck.label));
    const lane = deck.deck.lane.toFixed(3);
    patch(parts.lane, lane, () => (parts.lane.style.transform = `scaleX(${lane})`));
    patch(parts.tail, deck.deck.tail, () => (parts.tail.textContent = deck.deck.tail));
    const { width, height } = box(parts.ruler);
    if (!width) return;
    const { beat, bar, beatInBar } = deck.phrase;
    patch(parts.ruler, `${beat}:${width}`, () => {
      parts.ruler.innerHTML = phraseSvg(Math.round(width), Math.round(height), beat, colour);
      parts.phraseLabel.innerHTML = `<span>Beat</span> <span class="ml-sep">·</span><span>${bar}.${beatInBar}</span>`;
      parts.phraseText.textContent = `Bar ${bar} of 16`;
    });
  }

  return {
    draw(state: HeroState) {
      drawSide("A", state.a, 0.5);
      drawSide("B", state.b, clamp(0.5 - mix.pitchPct / 16));
      fader(xfader, state.xfader, true);
      meter(mains[0], state.main * 0.97);
      meter(mains[1], state.main);
      drawWave(waves[0], "A", state.tS);
      drawWave(waves[1], "B", state.tS);
      drawOverview(overviews[0], "A", state.tS);
      drawOverview(overviews[1], "B", state.tS);
      drawPlan(state);
    },
    destroy() {
      resized.disconnect();
    },
  };
}
