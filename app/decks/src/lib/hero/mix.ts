import type { DemoTransition } from "../demo.ts";
import type { HeroLoop } from "./player.ts";

// What every part of the hero shows at a time of a demo, as plain numbers and
// texts: the stage only writes it into the page.

export interface HeroMix {
  demo: DemoTransition;
  loop: HeroLoop;
  /// The incoming deck's tempo while it follows the outgoing one (half or
  /// double time keeps its own octave), and the pitch that takes.
  matchedBpm: number;
  pitchPct: number;
  /// The transition's length in the outgoing deck's bars.
  bars: number;
  /// Each deck's gain at rest, which its knob shows at noon.
  restOut: number;
  restIn: number;
}

export interface DeckState {
  playing: boolean;
  gainKnob: number;
  lowKnob: number;
  meter: number;
  deck: { big: string; label: string; lane: number; tail: string };
  phrase: { beat: number; bar: number; beatInBar: number };
}

export interface HeroState {
  tS: number;
  a: DeckState;
  b: DeckState;
  xfader: number;
  main: number;
  /// Where in the current beat, from 0 to 1.
  pulse: number;
}

const LEAD_S = 7;
const TAIL_S = 9;
const PHRASE_BEATS = 64;

export const clamp = (value: number, low = 0, high = 1) => Math.min(high, Math.max(low, value));

export const clock = (seconds: number) => {
  const whole = Math.floor(Math.abs(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
};

export function sampleAt(values: readonly number[], rateHz: number, tS: number): number {
  const position = Math.min(Math.max(0, tS * rateHz), values.length - 1);
  const i = Math.floor(position);
  const a = values[i] ?? 0;
  return a + ((values[i + 1] ?? a) - a) * (position - i);
}

/// A meter's height for an energy: -36 dB empty to -2 dB full.
const meterOf = (energy: number) =>
  energy > 0.001 ? clamp((20 * Math.log10(energy) + 36) / 34) : 0;

/// A gain knob: noon at the deck's resting gain, 24 dB over its sweep.
const knobOf = (gain: number, rest: number) =>
  gain < 0.02 ? 0.5 : clamp(0.5 + (20 * Math.log10(gain / rest)) / 24);

export function prepareMix(demo: DemoTransition): HeroMix {
  const { plan, outgoing, incoming, curves, grid } = demo;
  const ratio = incoming.bpm / outgoing.bpm;
  const octave = ratio > 1.5 ? 2 : ratio < 0.67 ? 0.5 : 1;
  const matchedBpm = outgoing.bpm * octave;
  return {
    demo,
    loop: {
      fromS: Math.max(0, plan.startS - LEAD_S),
      toS: Math.min(demo.durationS, plan.endS + TAIL_S),
      mixStartS: plan.startS,
    },
    matchedBpm,
    pitchPct: (matchedBpm / incoming.bpm - 1) * 100,
    bars: (plan.endS - plan.startS) / grid.periodS / 4,
    restOut: curves.gainOut[0] || 1,
    restIn: curves.gainIn[curves.gainIn.length - 1] || 1,
  };
}

export function stateAt(mix: HeroMix, tS: number): HeroState {
  const { demo, loop } = mix;
  const { plan, curves, waveform, grid } = demo;
  const curve = (values: number[]) => sampleAt(values, curves.rateHz, tS);
  const aPlays = tS < plan.endS + 0.05;
  const bPlays = tS >= plan.entryS;
  const meter = (plays: boolean, energy: number[]) =>
    plays ? meterOf(sampleAt(energy, waveform.rateHz, tS) * 1.6) : 0;
  const meterA = meter(aPlays, waveform.outRms);
  const meterB = meter(bPlays, waveform.inRms);
  const xfader = curve(curves.xfader);

  const phraseAt = (fromS: number, counting: boolean) => {
    const beats = counting ? Math.floor((tS - fromS) / grid.periodS + 0.02) : 0;
    const beat = ((beats % PHRASE_BEATS) + PHRASE_BEATS) % PHRASE_BEATS;
    return { beat, bar: Math.floor(beat / 4) + 1, beatInBar: (beat % 4) + 1 };
  };

  const countUp = (seconds: number) => clock(seconds + 0.99);
  const mixS = plan.endS - plan.startS;
  const deckA =
    tS < plan.startS
      ? {
          big: `−${countUp(plan.startS - tS)}`,
          label: "To mix",
          lane: clamp((tS - loop.fromS) / (plan.startS - loop.fromS)),
          tail: countUp(plan.startS - tS),
        }
      : tS < plan.endS
        ? {
            big: countUp(plan.endS - tS),
            label: "Mix left",
            lane: (tS - plan.startS) / mixS,
            tail: countUp(plan.endS - tS),
          }
        : { big: "0:00", label: "Mixed out", lane: 1, tail: "done" };
  const deckB =
    tS < plan.entryS
      ? { big: "0:00", label: "Cued", lane: 0, tail: "waiting" }
      : tS < plan.endS
        ? {
            big: clock(tS - plan.entryS),
            label: "Entering",
            lane: (tS - plan.entryS) / (plan.endS - plan.entryS),
            tail: "mixing",
          }
        : { big: clock(tS - plan.entryS), label: "Playing", lane: 1, tail: "now leading" };

  return {
    tS,
    a: {
      playing: aPlays,
      gainKnob: aPlays ? knobOf(curve(curves.gainOut), mix.restOut) : 0.5,
      lowKnob: curve(curves.lowOut) * 0.5,
      meter: meterA,
      deck: deckA,
      phrase: phraseAt(grid.downbeatS, true),
    },
    b: {
      playing: bPlays,
      gainKnob: bPlays ? knobOf(curve(curves.gainIn), mix.restIn) : 0.5,
      lowKnob: curve(curves.lowIn) * 0.5,
      meter: meterB,
      deck: deckB,
      phrase: phraseAt(plan.entryS, bPlays),
    },
    xfader,
    main: Math.max(meterA * Math.min(1, (1 - xfader) * 1.6), meterB * Math.min(1, xfader * 1.6)),
    pulse: (((tS / grid.periodS) % 1) + 1) % 1,
  };
}
