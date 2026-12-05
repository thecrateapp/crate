// Cuts the engineering pages' code excerpts from the pinned commit of Decks:
//   node scripts/extract-excerpts.mjs <crate-decks checkout>
// Run it again after moving src/data/pin.json; it fails if an anchor is gone.
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { cutExcerpt } from "../src/lib/excerpts.ts";

const [checkout] = process.argv.slice(2);
if (!checkout) {
  console.error("usage: extract-excerpts.mjs <crate-decks checkout>");
  process.exit(2);
}
const data = (name) => fileURLToPath(new URL(`../src/data/${name}`, import.meta.url));
const { commit } = JSON.parse(readFileSync(data("pin.json"), "utf8"));
const sources = JSON.parse(readFileSync(data("excerpt-sources.json"), "utf8"));

const excerpts = Object.fromEntries(
  sources.map(({ id, path, from, until }) => {
    const source = execFileSync("git", ["-C", checkout, "show", `${commit}:${path}`], { encoding: "utf8", maxBuffer: 32 << 20 });
    return [id, { path, ...cutExcerpt(source, from, until) }];
  }),
);
writeFileSync(data("excerpts.json"), `${JSON.stringify({ commit, excerpts }, null, 1)}\n`);
for (const [id, e] of Object.entries(excerpts)) console.log(`${id}: ${e.path}#L${e.start}-L${e.end}`);
