// The transitions the site plays, picked by ear from Decks' renders, in the
// order they are offered. A demo added to demos/ is not shown until listed.
import { parseDemo, type DemoTransition } from "../lib/demo";

const ORDER = [
  "28a006aa-21f2-50e2-a6d1-1fa16c480d02-6fb180bc-313b-5e78-9bc5-5599be5764ec",
  "9f93fb20-9f0d-59fe-87d9-7f628521c1ec-ef590241-faf9-5b9e-80f9-53dff0f7c7d5",
  "02d7186a-71c4-5cf6-a2ee-9255c16390bf-e74114e7-041d-5497-9d92-3f718e5e9da1",
];

const modules = import.meta.glob("./demos/*.json", { eager: true, import: "default" });

export const DEMOS: DemoTransition[] = ORDER.map((id) => {
  const json = modules[`./demos/${id}.json`];
  if (!json) throw new Error(`no demo ${id}`);
  return parseDemo(json);
});
