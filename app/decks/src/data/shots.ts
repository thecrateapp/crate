import type { ShowcaseShot } from "@crate-web/components/showcase/types";

// Real captures of Decks (crate-decks, CrateSkinScreenshots.Site) with two
// real tracks, the plan a Crate server answered for them and its compatible
// tracks. They are cut by scripts/package-shots.mjs and served from the media
// mount, never from git or the image. Bump VERSION when they are recut: the
// media location is cached for 30 days.
const VERSION = "2026-12-04";
const url = (file: string) => `/media/shots/${file}.webp?v=${VERSION}`;

const shot = (id: string, title: string, caption: string, alt: string): ShowcaseShot => ({
  title,
  caption,
  alt,
  src: url(id),
  srcSmall: url(`${id}-1280`),
  width: 2560,
  height: 1440,
  portrait: url(`${id}-portrait`),
  portraitSmall: url(`${id}-portrait-1080`),
  portraitWidth: 1620,
  portraitHeight: 2025,
});

export const SHOTS: ShowcaseShot[] = [
  shot(
    "smart-mix",
    "Smart Mix in the decks",
    "Crate planned a 32 s beatmatched blend from Caribou to Front 242. Each deck counts down to the entry.",
    "Decks with two tracks loaded and the Smart Mix plan for the transition under them",
  ),
  shot(
    "plan",
    "The plan, lane by lane",
    "Tempo, gain, low EQ, crossfader and beatmatch of the same transition, with its entry, bass swap and exit.",
    "The Smart Mix view with the lanes of a planned transition",
  ),
  shot(
    "library",
    "Your Crate library",
    "A Crate server's library next to the decks, with BPM, Camelot key and energy on every track.",
    "Decks with a Crate library listed under two playing decks",
  ),
  shot(
    "compatibles",
    "Compatibles",
    "What Crate suggests after the track on deck A, around a Camelot wheel.",
    "The Compatibles view with a Camelot wheel and a ranked list of tracks",
  ),
  shot(
    "stems",
    "Stems",
    "Drums, bass, other and vocals on each deck, separated on your own computer.",
    "Two decks with a volume and mute control for each of four stems",
  ),
];

export function shotById(id: string): ShowcaseShot {
  const found = SHOTS.find((shot) => shot.src.includes(`/${id}.webp`));
  if (!found) throw new Error(`no capture ${id}`);
  return found;
}
