// The engineering pages, as the home indexes them. Each is written in pages/.

export interface Feature {
  slug: "smart-mix" | "library" | "stems" | "living-with-a-fork";
  title: string;
  line: string;
}

export const FEATURES: Feature[] = [
  {
    slug: "smart-mix",
    title: "Smart Mix, from plan to speakers",
    line: "What the server plans, how Decks checks it and plays it on its engine, and what was measured.",
  },
  {
    slug: "library",
    title: "A library that lives on a server",
    line: "The local mirror, the audio cache, playing while a track downloads, and how long a load takes.",
  },
  {
    slug: "stems",
    title: "Four stems, and the same track",
    line: "Separation on your computer, the stem file, and refining a transition with what each stem does.",
  },
  {
    slug: "living-with-a-fork",
    title: "Living with a fork",
    line: "What is ours, what is patched, and how fixes and features come over from Mixxx.",
  },
];
