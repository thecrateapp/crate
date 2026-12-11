// Packages one G4 demo bundle (demo.json + mix.wav, from Decks' render harness)
// for the site: the audio loudness-normalised and encoded as Opus in WebM and
// AAC in M4A (Safari) into --out-media, and the JSON, validated with parseDemo,
// into --out-json with the audio paths under /media/demos/. Only the JSON is
// derived data that may be committed; the audio is uploaded with
// `make decks-media-sync` and never added to git.
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { parseDemo } from "../src/lib/demo.ts";
import { estimateGrid } from "../src/lib/hero/grid.ts";

function usage(detail) {
  console.error(
    `package-demo: ${detail}\n` +
      "usage: package-demo.mjs <bundleDir> --title <t> --credits <c> " +
      "--out-media <dir> [--out-json <dir>]",
  );
  process.exit(2);
}

const args = process.argv.slice(2);
const options = {
  outJson: fileURLToPath(new URL("../src/data/demos/", import.meta.url)),
};
const positional = [];
for (let i = 0; i < args.length; ++i) {
  const flag = args[i];
  const names = {
    "--title": "title",
    "--credits": "credits",
    "--out-json": "outJson",
    "--out-media": "outMedia",
  };
  if (flag in names) {
    if (i + 1 >= args.length) usage(`${flag} needs a value`);
    options[names[flag]] = args[++i];
  } else if (flag.startsWith("--")) {
    usage(`unknown option ${flag}`);
  } else {
    positional.push(flag);
  }
}
if (positional.length !== 1) usage("exactly one bundleDir");
for (const key of ["title", "credits", "outMedia"]) {
  if (!options[key])
    usage(
      `--${key.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)} is required`,
    );
}

const bundleDir = positional[0];
const bundle = JSON.parse(
  readFileSync(path.join(bundleDir, "demo.json"), "utf8"),
);
// The id names the published files, so it must be a plain filename.
if (typeof bundle.id !== "string" || !/^[A-Za-z0-9._-]+$/.test(bundle.id)) {
  console.error(`package-demo: unsafe demo id ${JSON.stringify(bundle.id)}`);
  process.exit(1);
}
const id = bundle.id;

// Names as a listener knows them, without the test set's prefixes
const clean = (name) =>
  String(name ?? "")
    .replace(/^Spike · /, "")
    .replace(/ v1\.0$/, "")
    .replace(/ \(Remastered \d{4}\)$/, "");
const named = (track) => ({ ...track, title: clean(track?.title), artist: clean(track?.artist) });

let demo;
try {
  demo = parseDemo({
    ...bundle,
    outgoing: named(bundle.outgoing),
    incoming: named(bundle.incoming),
    grid: estimateGrid(
      bundle.waveform?.out ?? [],
      bundle.waveform?.rateHz ?? 100,
      bundle.outgoing?.bpm,
      bundle.plan?.startS,
      bundle.plan?.endS,
    ),
    title: options.title,
    credits: options.credits,
    audio: { webm: `/media/demos/${id}.webm`, m4a: `/media/demos/${id}.m4a` },
  });
} catch (error) {
  console.error(`package-demo: ${error.message}`);
  process.exit(1);
}

const mix = path.join(bundleDir, "mix.wav");
mkdirSync(options.outMedia, { recursive: true });
mkdirSync(options.outJson, { recursive: true });
for (const [extension, codec, bitrate] of [
  ["webm", "libopus", "128k"],
  ["m4a", "aac", "160k"],
]) {
  execFileSync(
    "ffmpeg",
    [
      "-hide_banner",
      "-loglevel",
      "error",
      "-y",
      "-i",
      mix,
      "-af",
      "loudnorm=I=-16",
      "-c:a",
      codec,
      "-b:a",
      bitrate,
      path.join(options.outMedia, `${id}.${extension}`),
    ],
    { stdio: "inherit" },
  );
}
writeFileSync(
  path.join(options.outJson, `${id}.json`),
  `${JSON.stringify(demo)}\n`,
);
console.log(
  `packaged ${id}: ${path.join(options.outJson, `${id}.json`)}, ` +
    `${id}.webm and ${id}.m4a in ${options.outMedia}`,
);
