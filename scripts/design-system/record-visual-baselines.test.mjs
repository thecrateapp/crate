import assert from "node:assert/strict";
import test from "node:test";

import { CAPTURE_IMAGE } from "./visual-capture-runtime.mjs";
import {
  assertLocalRecordingHost,
  buildDockerArgs,
  buildManifest,
  suiteCommands,
} from "./record-visual-baselines.mjs";

test("builds the same manifest shape as CI plus a local source marker", () => {
  assert.deepEqual(buildManifest("abc123"), {
    commit: "abc123",
    image: CAPTURE_IMAGE,
    platform: "linux",
    arch: "x64",
    source: "local",
  });
});

test("runs the suites exactly as the CI update job does", () => {
  const listen = "npm run test:listen-visual -- --update-snapshots --workers=2";
  const admin = "npm run test:admin-e2e -- --update-snapshots --workers=2";
  assert.deepEqual(suiteCommands("listen"), [listen]);
  assert.deepEqual(suiteCommands("admin"), [admin]);
  assert.deepEqual(suiteCommands("all"), [listen, admin]);
  assert.throws(() => suiteCommands("nope"), /SUITE/);
});

test("accepts a Linux x86_64 host", () => {
  assert.doesNotThrow(() =>
    assertLocalRecordingHost({ platform: "linux", arch: "x64" }),
  );
});

test("refuses hosts that are not Linux x86_64", () => {
  for (const host of [
    { platform: "linux", arch: "arm64" },
    { platform: "darwin", arch: "x64" },
    { platform: "win32", arch: "x64" },
  ]) {
    assert.throws(() => assertLocalRecordingHost(host), /Linux x86_64/);
  }
});

test("docker run uses the pinned image, CI env, host uid and a node_modules volume", () => {
  const args = buildDockerArgs({
    repo: "/repo",
    uid: 1000,
    gid: 1000,
    commands: ["npm run test:admin-e2e -- --update-snapshots --workers=2"],
  });
  assert.deepEqual(args.slice(0, 3), ["run", "--rm", "--ipc=host"]);
  assert.ok(args.includes(CAPTURE_IMAGE));
  assert.ok(args.includes("CI=true"));
  assert.ok(args.includes(`CRATE_PLAYWRIGHT_IMAGE=${CAPTURE_IMAGE}`));
  assert.ok(args.includes("/repo:/work"));
  assert.ok(args.includes("crate-playwright-node-modules:/work/node_modules"));
  const script = args.at(-1);
  assert.match(script, /npm ci/);
  assert.match(script, /test:admin-e2e/);
  assert.match(script, /chown -R 1000:1000/);
});
