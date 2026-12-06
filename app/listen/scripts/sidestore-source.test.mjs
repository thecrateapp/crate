import assert from "node:assert/strict";
import test from "node:test";

import { buildSideStoreSource } from "./sidestore-source.mjs";

const infoPlist = {
  CFBundleIdentifier: "org.lespedants.crate.listen",
  CFBundleShortVersionString: "3.9.0",
  CFBundleVersion: "42",
  CFBundleDisplayName: "Crate",
  MinimumOSVersion: "16.0",
  NSLocalNetworkUsageDescription: "Crate uses the local network.",
  NSBonjourServices: ["_googlecast._tcp"],
};

function build(overrides = {}) {
  return buildSideStoreSource({
    tag: "v3.9.0",
    repository: "thecrateapp/crate",
    ipaName: "crate-v3.9.0.ipa",
    ipaBytes: 12_345_678,
    infoPlist,
    date: "2026-12-07T10:00:00Z",
    ...overrides,
  });
}

test("takes identity, versions and size from the built app", () => {
  const [app] = build().apps;

  assert.equal(app.bundleIdentifier, "org.lespedants.crate.listen");
  assert.equal(app.version, "3.9.0");
  assert.equal(app.size, 12_345_678);
  assert.deepEqual(app.versions, [
    {
      version: "3.9.0",
      buildVersion: "42",
      date: "2026-12-07T10:00:00.000Z",
      downloadURL:
        "https://github.com/thecrateapp/crate/releases/download/v3.9.0/crate-v3.9.0.ipa",
      size: 12_345_678,
      minOSVersion: "16.0",
    },
  ]);
});

test("points at the versioned asset, never latest/download", () => {
  const [app] = build().apps;
  assert.match(app.downloadURL, /\/releases\/download\/v3\.9\.0\//);
  assert.doesNotMatch(app.downloadURL, /latest/);
});

test("lists only usage descriptions as privacy permissions and no entitlements", () => {
  const [app] = build().apps;
  assert.deepEqual(app.appPermissions, {
    entitlements: [],
    privacy: {
      NSLocalNetworkUsageDescription: "Crate uses the local network.",
    },
  });
});

test("omits minOSVersion when the app does not declare one", () => {
  const { MinimumOSVersion, ...withoutMinimum } = infoPlist;
  void MinimumOSVersion;
  const [app] = build({ infoPlist: withoutMinimum }).apps;
  assert.equal("minOSVersion" in app.versions[0], false);
});

test("refuses an app without a bundle id or version", () => {
  assert.throws(
    () => build({ infoPlist: { ...infoPlist, CFBundleIdentifier: "" } }),
    /CFBundleIdentifier/,
  );
  assert.throws(
    () => build({ infoPlist: { ...infoPlist, CFBundleVersion: undefined } }),
    /CFBundleVersion/,
  );
});
