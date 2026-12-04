import { describe, expect, it } from "vitest";

import { parseDemo } from "./demo";

// One packaged transition, as scripts/package-demo.mjs writes it: the G4
// bundle's demo.json plus the title, credits and audio paths of the site.
function fixture(): Record<string, unknown> {
  return {
    schema: "decks-demo/1",
    id: "outgoing-uid-incoming-uid",
    mode: "beatmatch",
    durationS: 2,
    outgoing: { title: "Spike A", artist: "Artist A", bpm: 124, camelot: "8A" },
    incoming: { title: "Spike B", artist: "Artist B", bpm: 124, camelot: "9A" },
    plan: { startS: 0.5, endS: 1.5, entryS: 0.5, bassHandoffS: 1 },
    curves: {
      rateHz: 30,
      gainOut: new Array(60).fill(0.5),
      gainIn: new Array(60).fill(0.5),
      lowOut: new Array(60).fill(1),
      lowIn: new Array(60).fill(1),
      xfader: new Array(60).fill(0.5),
    },
    waveform: {
      rateHz: 100,
      out: new Array(200).fill(0.4),
      in: new Array(200).fill(0.4),
      outRms: new Array(200).fill(0.2),
      inRms: new Array(200).fill(0.2),
    },
    grid: { periodS: 60 / 124, downbeatS: 0.5 },
    title: "Spike A into Spike B",
    credits: "Artist A / Artist B",
    audio: {
      webm: "/media/demos/outgoing-uid-incoming-uid.webm",
      m4a: "/media/demos/outgoing-uid-incoming-uid.m4a",
    },
  };
}

describe("parseDemo", () => {
  it("parses a valid demo", () => {
    const demo = parseDemo(fixture());
    expect(demo.schema).toBe("decks-demo/1");
    expect(demo.id).toBe("outgoing-uid-incoming-uid");
    expect(demo.mode).toBe("beatmatch");
    expect(demo.durationS).toBe(2);
    expect(demo.outgoing.title).toBe("Spike A");
    expect(demo.incoming.camelot).toBe("9A");
    expect(demo.plan.bassHandoffS).toBe(1);
    expect(demo.curves.gainOut).toHaveLength(60);
    expect(demo.waveform.in).toHaveLength(200);
    expect(demo.title).toBe("Spike A into Spike B");
    expect(demo.credits).toBe("Artist A / Artist B");
    expect(demo.audio.webm).toBe("/media/demos/outgoing-uid-incoming-uid.webm");
    expect(demo.audio.m4a).toBe("/media/demos/outgoing-uid-incoming-uid.m4a");
  });

  it("keeps each deck's energy and the beat grid", () => {
    const demo = parseDemo(fixture());
    expect(demo.waveform.outRms).toHaveLength(200);
    expect(demo.waveform.inRms[0]).toBe(0.2);
    expect(demo.grid.downbeatS).toBe(0.5);
  });

  it("rejects energy that does not cover the waveform, and a grid without a beat", () => {
    const short = fixture();
    (short.waveform as Record<string, unknown>).inRms = [0.2];
    expect(() => parseDemo(short)).toThrow(/waveform\.inRms/);
    const flat = fixture();
    flat.grid = { periodS: 0, downbeatS: 0 };
    expect(() => parseDemo(flat)).toThrow(/grid\.periodS/);
  });

  it("accepts a transition without a bass handoff", () => {
    const json = fixture();
    json.plan = { startS: 0.5, endS: 1.5, entryS: 0.5, bassHandoffS: null };
    expect(parseDemo(json).plan.bassHandoffS).toBeNull();
  });

  it("accepts the curve length tolerance of one sample", () => {
    const json = fixture();
    const curves = json.curves as Record<string, unknown>;
    curves.gainOut = new Array(59).fill(0.5);
    curves.gainIn = new Array(61).fill(0.5);
    const demo = parseDemo(json);
    expect(demo.curves.gainOut).toHaveLength(59);
    expect(demo.curves.gainIn).toHaveLength(61);
  });

  it("throws on a wrong schema, naming it", () => {
    const json = fixture();
    json.schema = "decks-demo/2";
    expect(() => parseDemo(json)).toThrow(/schema/);
  });

  it("throws on a short curve, naming the field", () => {
    const json = fixture();
    (json.curves as Record<string, unknown>).lowOut = new Array(30).fill(1);
    expect(() => parseDemo(json)).toThrow(/lowOut/);
  });

  it("throws on a curve that is one sample too long", () => {
    const json = fixture();
    (json.curves as Record<string, unknown>).gainOut = new Array(62).fill(0.5);
    expect(() => parseDemo(json)).toThrow(/gainOut/);
  });

  it("throws on a gain outside 0..1, naming the field", () => {
    const json = fixture();
    const curves = json.curves as Record<string, unknown>;
    const gainIn = new Array(60).fill(0.5);
    gainIn[10] = 1.2;
    curves.gainIn = gainIn;
    expect(() => parseDemo(json)).toThrow(/gainIn/);

    gainIn[10] = -0.1;
    expect(() => parseDemo(json)).toThrow(/gainIn/);
  });

  it("throws on a waveform peak outside 0..1, naming the field", () => {
    const json = fixture();
    const waveform = json.waveform as Record<string, unknown>;
    const out = new Array(200).fill(0.4);
    out[42] = 2;
    waveform.out = out;
    expect(() => parseDemo(json)).toThrow(/waveform\.out/);
  });

  it("throws on a value that is not a finite number", () => {
    const json = fixture();
    const curves = json.curves as Record<string, unknown>;
    const xfader = new Array(60).fill(0.5);
    xfader[0] = Number.NaN;
    curves.xfader = xfader;
    expect(() => parseDemo(json)).toThrow(/xfader/);
  });

  it("throws when the packaging fields are missing", () => {
    const json = fixture();
    delete json.title;
    expect(() => parseDemo(json)).toThrow(/title/);

    const withoutAudio = fixture();
    delete withoutAudio.audio;
    expect(() => parseDemo(withoutAudio)).toThrow(/audio/);
  });

  it("throws on a missing track field, naming the track", () => {
    const json = fixture();
    json.outgoing = { title: "Spike A", artist: "Artist A", bpm: 124 };
    expect(() => parseDemo(json)).toThrow(/outgoing\.camelot/);
  });
});

describe("demo facts", () => {
  const facts = { curve: "dj-blend", lockedShare: 0.98, beatClashS: 0, voiceOnVoiceS: 0.48, levelStepLu: -2.4, dipLu: 11 };

  it("keeps the measured facts, and asks for none", () => {
    expect(parseDemo({ ...fixture(), facts }).facts).toEqual(facts);
    expect(parseDemo(fixture()).facts).toBeUndefined();
  });

  it("names a fact out of range", () => {
    expect(() => parseDemo({ ...fixture(), facts: { ...facts, lockedShare: 1.2 } })).toThrow(/facts\.lockedShare/);
    expect(() => parseDemo({ ...fixture(), facts: { ...facts, curve: "other" } })).toThrow(/facts\.curve/);
    expect(() => parseDemo({ ...fixture(), facts: { ...facts, dipLu: undefined } })).toThrow(/facts\.dipLu/);
  });
});
