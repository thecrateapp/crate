// One Smart Mix transition for the hero, as the site serves it: the
// decks-demo/1 bundle exported by Decks' G4 render harness (demo.json), plus
// the title, credits and audio paths that scripts/package-demo.mjs adds.
// Everything the hero draws and plays comes from the same render.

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
  title: string;
  credits: string;
  audio: { webm: string; m4a: string };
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

function parsePeaks(value: unknown, field: string): number[] {
  if (!Array.isArray(value)) {
    fail(field, "must be an array");
  }
  return value.map((each, index) => unitValue(each, `${field}[${index}]`));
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
      out: parsePeaks(waveform.out, "waveform.out"),
      in: parsePeaks(waveform.in, "waveform.in"),
    },
    title: nonEmptyString(root.title, "title"),
    credits: nonEmptyString(root.credits, "credits"),
    audio: {
      webm: nonEmptyString(audio.webm, "audio.webm"),
      m4a: nonEmptyString(audio.m4a, "audio.m4a"),
    },
  };
}
