// The feature pages. Every claim comes from Decks' README and release notes; the
// live mix on the decks arrives with the release after 1.0.0-beta, with which the
// site goes live.

export interface Feature {
  slug: "smart-mix" | "library" | "stems" | "everything-else";
  title: string;
  card: string;
  cardShot: string;
  lede: string;
  blocks: { heading: string; text: string }[];
  shots: string[];
  manual: string;
}

const MANUAL = "https://docs.cratemusic.app/decks";

/// The features whose page is written on its own, in pages/.
export const OWN_PAGES: string[] = ["smart-mix", "library", "stems"];

export const FEATURES: Feature[] = [
  {
    slug: "smart-mix",
    title: "Smart Mix in the decks",
    card: "Crate plans the transition; Decks plays it on its own engine.",
    cardShot: "smart-mix",
    lede: "Crate's planner decides how one track becomes the next, and Decks' engine plays that plan.",
    blocks: [
      {
        heading: "Crate plans, Decks plays",
        text: "The planner chooses the entry point, the gain curves, the beatmatch, the bass handoff and key-aware options. Decks plays the plan on its own engine and checks its limits locally.",
      },
      {
        heading: "As Auto DJ, or beside your hands",
        text: "Run it as the Crate Smart Mix mode of Auto DJ, or open the assistant and follow the same plans while you mix by hand.",
      },
      {
        heading: "The plan on screen",
        text: "The Smart Mix view draws the transition lane by lane: tempo, gain, low EQ, crossfader and beatmatch, with the entry, the bass swap and the exit.",
      },
      {
        heading: "The mix on the decks",
        text: "Each deck says what comes next and counts down, the waveforms carry the mix marks, and a phrase rule keeps your place in blocks of 16 bars.",
      },
      {
        heading: "Measured, not guessed",
        text: "Transitions rendered on the real engine are compared with Crate's Android player on beat phase, voice overlap and loudness.",
      },
    ],
    shots: ["smart-mix", "plan"],
    manual: `${MANUAL}/mixing`,
  },
  {
    slug: "library",
    title: "Your whole library",
    card: "Your Crate server in the sidebar, DJ search and compatible tracks.",
    cardShot: "library",
    lede: "Your Crate server in Decks' sidebar, next to the music on your computer.",
    blocks: [
      {
        heading: "The Crate library",
        text: "A section with the library, playlists, crates, genres, moods, recent and likes, synced to your computer and kept current by the server. Playlists can be edited from Decks.",
      },
      {
        heading: "DJ search",
        text: "Search the whole library with queries such as bpm:120-128 key:8A energy:0.6-0.8, in tables with Camelot key, energy, profile quality and cache state.",
      },
      {
        heading: "Load anything",
        text: "Double click, drag, use the keyboard or a controller: Decks downloads the track into a local cache and loads it, with Crate's intro and outro cues. Beat grids come from Decks' own analysis.",
      },
      {
        heading: "Offline sets",
        text: "The cache has a size limit that never evicts what is loaded or queued, offline sets, and prefetching of the next Auto DJ tracks. Progressive playback, which plays a track while it downloads, is off by default.",
      },
      {
        heading: "What to play next",
        text: "Compatible tracks around a Camelot wheel, Radio as an Auto DJ source, and Music Paths from one track to another.",
      },
      {
        heading: "Back to Crate",
        text: "What you play, like, rate and correct goes back to your server, also after working offline. History, synced cues and corrections need Crate 3.5.0.",
      },
    ],
    shots: ["library", "compatibles"],
    manual: `${MANUAL}/library`,
  },
  {
    slug: "stems",
    title: "Stems",
    card: "Drums, bass, other and vocals, separated on your computer.",
    cardShot: "stems",
    lede: "Decks separates your tracks into drums, bass, other and vocals on your own computer.",
    blocks: [
      {
        heading: "Separated on your computer",
        text: "The htdemucs model runs through ONNX Runtime, included in the packages. It is downloaded and verified on first use, and separation waits until no deck plays unless you allow it at the lowest priority.",
      },
      {
        heading: "CPU or GPU",
        text: "CoreML on macOS, DirectML on Windows after a question, CUDA on Linux with the system's CUDA 13 and cuDNN 9. On macOS, separation needs macOS 14 on Apple silicon or 13.4 on Intel.",
      },
      {
        heading: "In the decks",
        text: "A deck with separated stems plays them, bit for bit the original while none is touched, with a volume, a mute and a level for each.",
      },
      {
        heading: "Shared with your server",
        text: "Stem files can be shared with your Crate server, so a track separated once is not separated again.",
      },
      {
        heading: "In Smart Mix",
        text: "Decks refines Crate's plans with the vocal and bass overlap it measures in both tracks' stems. Stem actions during transitions exist but are off by default.",
      },
    ],
    shots: ["stems"],
    manual: `${MANUAL}/user-manual`,
  },
  {
    slug: "everything-else",
    title: "The rest of a DJ app",
    card: "Controllers, effects, recording, Auto DJ and offline sets.",
    cardShot: "compatibles",
    lede: "Decks is built on Mixxx, so the rest of a DJ app is there from the start.",
    blocks: [
      {
        heading: "Controllers",
        text: "Decks ships 164 controller mappings, for MIDI, HID and USB bulk devices. Check yours in the controller list.",
      },
      {
        heading: "Decks, mixer and effects",
        text: "Two or four decks, equalizers, effects, loops, hot cues, samplers and Auto DJ.",
      },
      {
        heading: "Sound and vinyl",
        text: "Main and headphone outputs on your sound card, and vinyl control with timecode records.",
      },
      {
        heading: "Recording and broadcasting",
        text: "Record your mix, or broadcast it to a streaming server.",
      },
      {
        heading: "Laptops with two GPUs",
        text: "A preference to draw on the discrete GPU, a system check, and an optional helper for the power limit on Linux.",
      },
      {
        heading: "Its own home",
        text: "Decks keeps its own settings, library and log, so it never touches a Mixxx installation.",
      },
    ],
    shots: [],
    manual: `${MANUAL}/user-manual`,
  },
];
