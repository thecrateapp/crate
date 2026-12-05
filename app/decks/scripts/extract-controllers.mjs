// Lists the controller mappings a Decks release ships, from its source:
//   node scripts/extract-controllers.mjs <crate-decks checkout> <tag>
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const [checkout, tag] = process.argv.slice(2);
if (!checkout || !tag) {
  console.error("usage: extract-controllers.mjs <crate-decks checkout> <tag>");
  process.exit(2);
}
const git = (...args) => execFileSync("git", ["-C", checkout, ...args], { encoding: "utf8", maxBuffer: 32 << 20 });

const TYPES = { midi: "MIDI", hid: "HID", bulk: "USB bulk" };
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };
const decode = (text) =>
  text.replace(/&(amp|lt|gt|quot|apos|#(\d+));/g, (_, name, code) => (code ? String.fromCodePoint(+code) : ENTITIES[name]));

const mappings = git("ls-tree", "-z", "--name-only", tag, "res/controllers/")
  .split("\0")
  .map((path) => ({ path, match: /\.(midi|hid|bulk)\.xml$/.exec(path) }))
  .filter(({ match }) => match)
  .map(({ path, match }) => {
    const info = /<info>([\s\S]*?)<\/info>/.exec(git("show", `${tag}:${path}`))?.[1] ?? "";
    const field = (name) => decode(new RegExp(`<${name}>([\\s\\S]*?)</${name}>`).exec(info)?.[1] ?? "").trim();
    const file = path.slice("res/controllers/".length);
    return { name: field("name") || file.replace(match[0], ""), author: field("author"), type: TYPES[match[1]], file };
  })
  .sort((a, b) => a.name.localeCompare(b.name, "en", { sensitivity: "base" }) || a.file.localeCompare(b.file));

const out = fileURLToPath(new URL("../src/data/controllers.json", import.meta.url));
writeFileSync(out, `${JSON.stringify({ tag, mappings }, null, 1)}\n`);
console.log(`${mappings.length} mappings of ${tag} -> ${out}`);
