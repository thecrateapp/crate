// Adds to each committed demo what Decks' listening metrics measured on its
// render: node scripts/add-demo-facts.mjs <metrics.json> <pairs.json>
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { parseDemo } from "../src/lib/demo.ts";

const [metricsPath, pairsPath] = process.argv.slice(2);
if (!metricsPath || !pairsPath) {
  console.error("usage: add-demo-facts.mjs <metrics.json> <pairs.json>");
  process.exit(2);
}
const metrics = JSON.parse(readFileSync(metricsPath, "utf8"));
const { pairs } = JSON.parse(readFileSync(pairsPath, "utf8"));
const demos = fileURLToPath(new URL("../src/data/demos/", import.meta.url));

for (const file of readdirSync(demos).filter((name) => name.endsWith(".json"))) {
  const demo = JSON.parse(readFileSync(demos + file, "utf8"));
  const pair = pairs.find((p) => `${p.outgoing}-${p.incoming}` === demo.id);
  const measured = pair && metrics[pair.id]?.["decks-v3"];
  if (!measured || measured.error) throw new Error(`${demo.id}: no measures for it`);
  demo.facts = {
    curve: pair.plans["smart-mix-v3"].curve,
    lockedShare: measured.lockedShare,
    beatClashS: measured.beatClashMs / 1000,
    voiceOnVoiceS: measured.voiceOnVoiceMs / 1000,
    levelStepLu: measured.levelStepLu,
    dipLu: measured.dipLu,
  };
  parseDemo(demo);
  writeFileSync(demos + file, JSON.stringify(demo));
  console.log(demo.title, demo.facts);
}
