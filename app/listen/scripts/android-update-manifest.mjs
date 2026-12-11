import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";

import { parseAndroidReleaseVersion } from "./android-release-version.mjs";

export function buildAndroidUpdateManifest({
  tag,
  repository,
  apkName,
  apkBytes,
}) {
  const { versionName, versionCode } = parseAndroidReleaseVersion(tag);
  return {
    versionCode,
    versionName,
    url: `https://github.com/${repository}/releases/download/${tag}/${apkName}`,
    sha256: createHash("sha256").update(apkBytes).digest("hex"),
    size: apkBytes.length,
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const [tag, repository, apkPath, output] = process.argv.slice(2);
  if (!tag || !repository || !apkPath || !output) {
    throw new Error(
      "Usage: android-update-manifest.mjs <tag> <owner/repo> <apk> <output>",
    );
  }
  const manifest = buildAndroidUpdateManifest({
    tag,
    repository,
    apkName: apkPath.split("/").pop(),
    apkBytes: readFileSync(apkPath),
  });
  writeFileSync(output, `${JSON.stringify(manifest, null, 2)}\n`);
  process.stdout.write(
    `${output}: ${manifest.versionName} (${manifest.versionCode})\n`,
  );
}
