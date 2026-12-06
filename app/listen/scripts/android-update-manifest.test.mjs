import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";

import { parseAndroidReleaseVersion } from "./android-release-version.mjs";
import { buildAndroidUpdateManifest } from "./android-update-manifest.mjs";

const REPOSITORY = "thecrateapp/crate";
const apkBytes = Buffer.from("not really an apk, but stable bytes");

test("describes the release APK by version code, URL, hash and size", () => {
  const manifest = buildAndroidUpdateManifest({
    tag: "v3.9.0",
    repository: REPOSITORY,
    apkName: "crate-v3.9.0.apk",
    apkBytes,
  });

  assert.deepEqual(manifest, {
    versionCode: 300_900_099,
    versionName: "3.9.0",
    url: "https://github.com/thecrateapp/crate/releases/download/v3.9.0/crate-v3.9.0.apk",
    sha256: createHash("sha256").update(apkBytes).digest("hex"),
    size: apkBytes.length,
  });
});

test("uses the same version code the Gradle build gets from the tag", () => {
  const manifest = buildAndroidUpdateManifest({
    tag: "v3.9.1",
    repository: REPOSITORY,
    apkName: "crate-v3.9.1.apk",
    apkBytes,
  });

  assert.equal(
    manifest.versionCode,
    parseAndroidReleaseVersion("v3.9.1").versionCode,
  );
});

test("a newer tag always has a higher version code than an older one", () => {
  const code = (tag) =>
    buildAndroidUpdateManifest({
      tag,
      repository: REPOSITORY,
      apkName: "a.apk",
      apkBytes,
    }).versionCode;

  assert.ok(code("v3.9.0") > code("v3.8.2"));
  assert.ok(code("v3.9.1") > code("v3.9.0"));
  assert.ok(code("v3.9.0") > code("v3.9.0-rc.1"));
  assert.ok(code("v3.9.0-rc.1") > code("v3.9.0-beta.1"));
});

test("rejects a tag that is not a release version", () => {
  assert.throws(
    () =>
      buildAndroidUpdateManifest({
        tag: "nightly",
        repository: REPOSITORY,
        apkName: "a.apk",
        apkBytes,
      }),
    /Invalid Android release tag/,
  );
});
