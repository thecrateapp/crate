// One Smart Mix transition for the hero, as the site serves it: the
// decks-demo/1 bundle exported by Decks' G4 render harness (demo.json), plus
// the title, credits and audio paths that scripts/package-demo.mjs adds.
// Everything the hero draws and plays comes from the same render.

import type { DemoGrid } from "./hero/grid.ts";

export interface DemoTrack {
  title: string;
  artist: string;
  bpm: number;
  camelot: string;
}

export interface DemoPlan {
  startS: number;
  endS: number;
  entryS: number;
  bassHandoffS: number | null;
}

export interface DemoCurves {
  rateHz: number;
  gainOut: number[];
  gainIn: number[];
  lowOut: number[];
  lowIn: number[];
  xfader: number[];
}

export interface DemoWaveform {
  rateHz: number;
  out: number[];
  in: number[];
  /// Each deck's energy per bin, on the same scale as its peaks.
  outRms: number[];
  inRms: number[];
}

/// What was measured on the render, added by scripts/add-demo-facts.mjs.
export interface DemoFacts {
  curve: "equal-power" | "dj-blend";
  /// The share of the compared beats where both decks stay together.
  lockedShare: number;
  beatClashS: number;
  voiceOnVoiceS: number;
  /// Loudness after the mix against before it, and the deepest drop in it.
  levelStepLu: number;
  dipLu: number;
}

export interface DemoTransition {
  schema: "decks-demo/1";
  id: string;
  mode: string;
  durationS: number;
  outgoing: DemoTrack;
  incoming: DemoTrack;
  plan: DemoPlan;
  curves: DemoCurves;
  waveform: DemoWaveform;
  grid: DemoGrid;
  title: string;
  credits: string;
  audio: { webm: string; m4a: string };
  facts?: DemoFacts;
}

function fail(field: string, detail: string): never {
  throw new Error(`demo: ${field} ${detail}`);
}

function object(value: unknown, field: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    fail(field, "must be an object");
  }
  return value as Record<string, unknown>;
}

function string(value: unknown, field: string): string {
  if (typeof value !== "string") {
    fail(field, "must be a string");
  }
  return value;
}

function nonEmptyString(value: unknown, field: string): string {
  if (typeof value !== "string" || value.length === 0) {
    fail(field, "must be a non-empty string");
  }
  return value;
}

function finiteNumber(value: unknown, field: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    fail(field, "must be a finite number");
  }
  return value;
}

function unitValue(value: unknown, field: string): number {
  const n = finiteNumber(value, field);
  if (n < 0 || n > 1) {
    fail(field, `must be within 0..1, got ${n}`);
  }
  return n;
}

function parseTrack(value: unknown, field: string): DemoTrack {
  const track = object(value, field);
  const bpm = finiteNumber(track.bpm, `${field}.bpm`);
  if (bpm < 0) {
    fail(`${field}.bpm`, `must not be negative, got ${bpm}`);
  }
  return {
    title: string(track.title, `${field}.title`),
    artist: string(track.artist, `${field}.artist`),
    bpm,
    camelot: string(track.camelot, `${field}.camelot`),
  };
}

function parseCurve(
  value: unknown,
  field: string,
  expectedLength: number,
): number[] {
  if (!Array.isArray(value)) {
    fail(field, "must be an array");
  }
  if (Math.abs(value.length - expectedLength) > 1) {
    fail(field, `has ${value.length} values, expected ${expectedLength} ± 1`);
  }
  return value.map((each, index) => unitValue(each, `${field}[${index}]`));
}

function parseEnergy(value: unknown, field: string, peaks: number[]): number[] {
  const energy = parsePeaks(value, field);
  if (energy.length !== peaks.length) {
    fail(field, `has ${energy.length} values, expected ${peaks.length}`);
  }
  return energy;
}

function parseGrid(value: unknown): DemoGrid {
  const grid = object(value, "grid");
  const periodS = finiteNumber(grid.periodS, "grid.periodS");
  if (periodS <= 0) {
    fail("grid.periodS", `must be positive, got ${periodS}`);
  }
  return { periodS, downbeatS: finiteNumber(grid.downbeatS, "grid.downbeatS") };
}

function parsePeaks(value: unknown, field: string): number[] {
  if (!Array.isArray(value)) {
    fail(field, "must be an array");
  }
  return value.map((each, index) => unitValue(each, `${field}[${index}]`));
}

function parseFacts(value: unknown): DemoFacts {
  const facts = object(value, "facts");
  const curve = facts.curve;
  if (curve !== "equal-power" && curve !== "dj-blend") {
    fail("facts.curve", `must be "equal-power" or "dj-blend", got ${JSON.stringify(curve)}`);
  }
  return {
    curve,
    lockedShare: unitValue(facts.lockedShare, "facts.lockedShare"),
    beatClashS: finiteNumber(facts.beatClashS, "facts.beatClashS"),
    voiceOnVoiceS: finiteNumber(facts.voiceOnVoiceS, "facts.voiceOnVoiceS"),
    levelStepLu: finiteNumber(facts.levelStepLu, "facts.levelStepLu"),
    dipLu: finiteNumber(facts.dipLu, "facts.dipLu"),
  };
}

export function parseDemo(json: unknown): DemoTransition {
  const root = object(json, "demo");
  const schema = string(root.schema, "schema");
  if (schema !== "decks-demo/1") {
    fail("schema", `must be "decks-demo/1", got ${JSON.stringify(schema)}`);
  }
  const durationS = finiteNumber(root.durationS, "durationS");
  if (durationS <= 0) {
    fail("durationS", `must be positive, got ${durationS}`);
  }

  const plan = object(root.plan, "plan");
  const bassHandoffS = plan.bassHandoffS;

  const curves = object(root.curves, "curves");
  const curveRateHz = finiteNumber(curves.rateHz, "curves.rateHz");
  if (curveRateHz !== 30) {
    fail("curves.rateHz", `must be 30, got ${curveRateHz}`);
  }
  const curveLength = Math.round(durationS * curveRateHz);

  const waveform = object(root.waveform, "waveform");
  const waveformRateHz = finiteNumber(waveform.rateHz, "waveform.rateHz");
  if (waveformRateHz !== 100) {
    fail("waveform.rateHz", `must be 100, got ${waveformRateHz}`);
  }

  const peaksOut = parsePeaks(waveform.out, "waveform.out");
  const peaksIn = parsePeaks(waveform.in, "waveform.in");

  const audio = object(root.audio, "audio");
  return {
    schema: "decks-demo/1",
    id: nonEmptyString(root.id, "id"),
    mode: nonEmptyString(root.mode, "mode"),
    durationS,
    outgoing: parseTrack(root.outgoing, "outgoing"),
    incoming: parseTrack(root.incoming, "incoming"),
    plan: {
      startS: finiteNumber(plan.startS, "plan.startS"),
      endS: finiteNumber(plan.endS, "plan.endS"),
      entryS: finiteNumber(plan.entryS, "plan.entryS"),
      bassHandoffS:
        bassHandoffS === null
          ? null
          : finiteNumber(bassHandoffS, "plan.bassHandoffS"),
    },
    curves: {
      rateHz: curveRateHz,
      gainOut: parseCurve(curves.gainOut, "curves.gainOut", curveLength),
      gainIn: parseCurve(curves.gainIn, "curves.gainIn", curveLength),
      lowOut: parseCurve(curves.lowOut, "curves.lowOut", curveLength),
      lowIn: parseCurve(curves.lowIn, "curves.lowIn", curveLength),
      xfader: parseCurve(curves.xfader, "curves.xfader", curveLength),
    },
    waveform: {
      rateHz: waveformRateHz,
      out: peaksOut,
      in: peaksIn,
      outRms: parseEnergy(waveform.outRms, "waveform.outRms", peaksOut),
      inRms: parseEnergy(waveform.inRms, "waveform.inRms", peaksIn),
    },
    grid: parseGrid(root.grid),
    title: nonEmptyString(root.title, "title"),
    credits: nonEmptyString(root.credits, "credits"),
    audio: {
      webm: nonEmptyString(audio.webm, "audio.webm"),
      m4a: nonEmptyString(audio.m4a, "audio.m4a"),
    },
    ...(root.facts === undefined ? {} : { facts: parseFacts(root.facts) }),
  };
}
