// The hero's markup: the approved main window with the Smart Mix plan where
// the library is, filled for one transition. Rendered at build time for the
// first demo and again in the page when the visitor picks another.
import {
  DECKS,
  TRACKS,
  dashSample,
  deck,
  icon,
  mixer,
  monoLabel,
  toolbar,
  waveformBand,
} from "../../hero-skin/widgets.js";
import type { HeroMix } from "./mix.ts";

export interface DemoChoice {
  id: string;
  title: string;
  outgoingArtist: string;
  incomingArtist: string;
}

const escapes: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
};
const escape = (text: string) => text.replace(/[&<>"]/g, (c) => escapes[c]);

function fill(mix: HeroMix) {
  const { demo } = mix;
  const { outgoing, incoming } = demo;
  const track = (t: typeof outgoing, bpm: number, role: string) => ({
    t: escape(t.title),
    a: escape(t.artist),
    bpm: bpm.toFixed(2),
    key: escape(t.camelot),
    time: "",
    g: role,
    p: "full",
    c: 1,
  });
  Object.assign(TRACKS[0], track(outgoing, outgoing.bpm, "Outgoing"));
  Object.assign(TRACKS[1], track(incoming, mix.matchedBpm, "Incoming"));
  const sign = mix.pitchPct >= 0 ? "+" : "−";
  Object.assign(DECKS.A, {
    track: 0,
    seed: 3,
    playing: true,
    master: true,
    time: "−0:00",
    hot: [],
    pitch: undefined,
    loop: "4",
    sync: true,
    next: ["Smart Mix", "Next → B", escape(demo.mode)],
    nextIn: "",
    nextAt: 0,
  });
  Object.assign(DECKS.B, {
    track: 1,
    seed: 8,
    playing: false,
    master: false,
    time: "0:00",
    hot: [],
    loop: "8",
    sync: true,
    bpmShown: mix.matchedBpm.toFixed(2),
    pitch: sign + Math.abs(mix.pitchPct).toFixed(2),
    next: ["Smart Mix", "Incoming from A", "tempo matched"],
    nextIn: "",
    nextAt: 0,
  });
}

const key = (dash: string | null, label: string) =>
  `<span class="key">${dashSample(dash)}${label}</span>`;

export function heroMarkup(mix: HeroMix, choices: DemoChoice[]): string {
  fill(mix);
  const { demo } = mix;
  const bar = toolbar({ decks: 2, autodj: true })
    .replace("Crate Decks", "Decks")
    .replace("dev.crate.local", "your server")
    .replace("admin/logo.svg", "/icons/favicon.svg");
  const buttons = choices
    .map(
      (c) =>
        `<button type="button" class="hero-demo" data-demo="${escape(
          c.id,
        )}" aria-pressed="${c.id === demo.id}" aria-label="${escape(
          c.title,
        )}">${escape(c.outgoingArtist)} → ${escape(c.incomingArtist)}</button>`,
    )
    .join("");
  return `<div class="app">
    ${bar}
    ${waveformBand(["A", "B"])}
    <div class="decks">${deck("A", "left", { stems: false })}${mixer([
      "A",
      "B",
    ])}${deck("B", "right", { stems: false })}</div>
    <section class="mix">
      <div class="mix-head">
        ${icon("magic-wand")}
        ${monoLabel("Smart Mix", { tone: "accent", size: "eyebrow" })}
        ${monoLabel("", {
          meta: [
            escape(demo.mode),
            `<span class="hero-title">${escape(demo.outgoing.title)} → ${escape(
              demo.incoming.title,
            )}</span>`,
          ],
        })}
        <span class="grow"></span>
        <div class="pick" role="group" aria-label="Choose a transition">${buttons}</div>
        <button type="button" class="crate-button hero-listen" disabled>${icon(
          "play-bold",
        )}<span>Listen to the transition</span></button>
        <p class="hero-note" hidden></p>
      </div>
      <div class="plan-stage"></div>
      <div class="mix-foot">
        ${key("9 4", "Gain")}${key("3 4", "Low EQ · bass swap")}${key(
          null,
          "Crossfader",
        )}${key("1 7", "Transition window")}
        <span class="grow"></span><span class="hero-credits">Music: ${escape(
          demo.credits,
        )}</span><span class="hero-engine">Rendered by Decks' engine: what you see is what you hear</span>
      </div>
    </section>
  </div>`;
}
