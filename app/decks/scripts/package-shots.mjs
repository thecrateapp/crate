// Cuts the site's pictures from Decks' captures (3840 x 2160 PNG, from
// CrateSkinScreenshots.Site run with QT_SCALE_FACTOR=2): a wide WebP at 2560
// and 1280, and a 4:5 portrait at 1620 and 1080 for phones. Pictures never
// enter git: write them to public/media/shots and upload with
// `make decks-media-sync`.
//
//   node scripts/package-shots.mjs <plain captures> <captures with stems> [out]
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const [plain, stems, out = fileURLToPath(new URL("../public/media/shots", import.meta.url))] =
  process.argv.slice(2);
if (!plain || !stems) {
  console.error("usage: package-shots.mjs <plain captures> <captures with stems> [out]");
  process.exit(2);
}

// id, capture, left edge of the 1728 px wide portrait crop
const shots = [
  ["smart-mix", join(plain, "site-smartmix.png"), 480],
  ["plan", join(plain, "site-plan.png"), 640],
  ["library", join(plain, "site-library.png"), 480],
  ["compatibles", join(plain, "site-compatibles.png"), 480],
  ["stems", join(stems, "site-library.png"), 0],
];

mkdirSync(out, { recursive: true });
for (const [id, source, left] of shots) {
  if (!existsSync(source)) throw new Error(`missing capture ${source}`);
  const portrait = `crop=1728:2160:${left}:0`;
  for (const [name, filter] of [
    [id, "scale=2560:1440"],
    [`${id}-1280`, "scale=1280:720"],
    [`${id}-portrait`, `${portrait},scale=1620:2025`],
    [`${id}-portrait-1080`, `${portrait},scale=1080:1350`],
  ]) {
    execFileSync("ffmpeg", [
      "-y", "-loglevel", "error", "-i", source,
      "-vf", `${filter}:flags=lanczos`,
      "-c:v", "libwebp", "-quality", "86", "-compression_level", "6",
      join(out, `${name}.webp`),
    ]);
  }
}
console.log(`${shots.length * 4} pictures in ${out}`);
