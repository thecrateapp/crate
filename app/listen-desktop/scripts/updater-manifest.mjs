import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

// One update bundle per Tauri platform key. Tauri rejects the whole manifest
// when a listed platform is incomplete, so every platform here must be signed.
export const UPDATER_PLATFORMS = [
  {
    platform: "darwin-aarch64",
    asset: (version) => `Crate-macos-arm64-${version}.app.tar.gz`,
  },
  {
    platform: "darwin-x86_64",
    asset: (version) => `Crate-macos-intel-${version}.app.tar.gz`,
  },
  {
    platform: "linux-x86_64",
    asset: (version) => `crate-linux-${version}.AppImage`,
  },
  {
    platform: "windows-x86_64",
    asset: (version) => `crate-windows-${version}.exe`,
  },
];

export function buildUpdaterManifest({
  version,
  tag,
  repository,
  signatures,
  publishedAt,
}) {
  const platforms = {};
  for (const { platform, asset } of UPDATER_PLATFORMS) {
    const name = asset(version);
    const signature = signatures[name]?.trim();
    if (!signature) {
      throw new Error(`Missing updater signature for ${name} (${platform})`);
    }
    platforms[platform] = {
      signature,
      url: `https://github.com/${repository}/releases/download/${tag}/${name}`,
    };
  }
  return { version, pub_date: publishedAt, platforms };
}

export function readSignatures(directory, version) {
  const signatures = {};
  for (const { asset } of UPDATER_PLATFORMS) {
    const name = asset(version);
    try {
      signatures[name] = readFileSync(
        path.join(directory, `${name}.sig`),
        "utf8",
      );
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
  }
  return signatures;
}

function runCli() {
  const scriptPath = fileURLToPath(import.meta.url);
  if (
    pathToFileURL(path.resolve(process.argv[1] ?? "")).href !==
    pathToFileURL(scriptPath).href
  ) {
    return;
  }

  const [directory, version, tag, repository, output] = process.argv.slice(2);
  if (!directory || !version || !tag || !repository || !output) {
    throw new Error(
      "Usage: updater-manifest.mjs <signature-dir> <version> <tag> <owner/repo> <output>",
    );
  }
  const manifest = buildUpdaterManifest({
    version,
    tag,
    repository,
    signatures: readSignatures(directory, version),
    publishedAt: new Date().toISOString(),
  });
  writeFileSync(output, `${JSON.stringify(manifest, null, 2)}\n`);
  process.stdout.write(
    `${output}: ${Object.keys(manifest.platforms).join(", ")}\n`,
  );
}

runCli();
