import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import {
  buildUpdaterManifest,
  readSignatures,
  UPDATER_PLATFORMS,
} from "./updater-manifest.mjs";

const VERSION = "3.9.0";
const TAG = "v3.9.0";
const REPOSITORY = "thecrateapp/crate";

function allSignatures() {
  return Object.fromEntries(
    UPDATER_PLATFORMS.map(({ asset }) => [
      asset(VERSION),
      `sig-${asset(VERSION)}\n`,
    ]),
  );
}

test("lists every desktop platform with its bundle URL and signature", () => {
  const manifest = buildUpdaterManifest({
    version: VERSION,
    tag: TAG,
    repository: REPOSITORY,
    signatures: allSignatures(),
    publishedAt: "2026-12-06T12:00:00.000Z",
  });

  assert.equal(manifest.version, VERSION);
  assert.equal(manifest.pub_date, "2026-12-06T12:00:00.000Z");
  assert.deepEqual(Object.keys(manifest.platforms).sort(), [
    "darwin-aarch64",
    "darwin-x86_64",
    "linux-x86_64",
    "windows-x86_64",
  ]);
  assert.deepEqual(manifest.platforms["darwin-aarch64"], {
    signature: "sig-Crate-macos-arm64-3.9.0.app.tar.gz",
    url: "https://github.com/thecrateapp/crate/releases/download/v3.9.0/Crate-macos-arm64-3.9.0.app.tar.gz",
  });
  assert.equal(
    manifest.platforms["windows-x86_64"].url,
    "https://github.com/thecrateapp/crate/releases/download/v3.9.0/crate-windows-3.9.0.exe",
  );
  assert.equal(
    manifest.platforms["linux-x86_64"].url,
    "https://github.com/thecrateapp/crate/releases/download/v3.9.0/crate-linux-3.9.0.AppImage",
  );
});

test("keeps the signature text, trimmed, never a path", () => {
  const manifest = buildUpdaterManifest({
    version: VERSION,
    tag: TAG,
    repository: REPOSITORY,
    signatures: {
      ...allSignatures(),
      "crate-linux-3.9.0.AppImage": "  abc==\n",
    },
    publishedAt: "2026-12-06T12:00:00.000Z",
  });

  assert.equal(manifest.platforms["linux-x86_64"].signature, "abc==");
});

test("fails when a platform has no signature, because Tauri would reject the file", () => {
  const signatures = allSignatures();
  delete signatures["Crate-macos-intel-3.9.0.app.tar.gz"];

  assert.throws(
    () =>
      buildUpdaterManifest({
        version: VERSION,
        tag: TAG,
        repository: REPOSITORY,
        signatures,
        publishedAt: "2026-12-06T12:00:00.000Z",
      }),
    /Crate-macos-intel-3\.9\.0\.app\.tar\.gz \(darwin-x86_64\)/,
  );
});

test("fails on an empty signature file", () => {
  assert.throws(
    () =>
      buildUpdaterManifest({
        version: VERSION,
        tag: TAG,
        repository: REPOSITORY,
        signatures: { ...allSignatures(), "crate-windows-3.9.0.exe": "  \n" },
        publishedAt: "2026-12-06T12:00:00.000Z",
      }),
    /windows-x86_64/,
  );
});

test("supports prerelease versions in asset names and URLs", () => {
  const version = "3.9.0-beta.1";
  const signatures = Object.fromEntries(
    UPDATER_PLATFORMS.map(({ asset }) => [asset(version), "sig"]),
  );

  const manifest = buildUpdaterManifest({
    version,
    tag: `v${version}`,
    repository: REPOSITORY,
    signatures,
    publishedAt: "2026-12-06T12:00:00.000Z",
  });

  assert.match(
    manifest.platforms["linux-x86_64"].url,
    /\/v3\.9\.0-beta\.1\/crate-linux-3\.9\.0-beta\.1\.AppImage$/,
  );
});

test("reads the .sig files that sit next to the release assets", () => {
  const directory = mkdtempSync(path.join(tmpdir(), "updater-sigs-"));
  try {
    writeFileSync(
      path.join(directory, "crate-linux-3.9.0.AppImage.sig"),
      "linux-signature\n",
    );
    writeFileSync(
      path.join(directory, "crate-linux.AppImage.sig"),
      "stable-copy-must-be-ignored\n",
    );

    const signatures = readSignatures(directory, VERSION);

    assert.deepEqual(signatures, {
      "crate-linux-3.9.0.AppImage": "linux-signature\n",
    });
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});
