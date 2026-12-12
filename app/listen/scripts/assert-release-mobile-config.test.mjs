import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import {
  releaseMobileEnv,
  validateReleaseMobileConfig,
} from "./assert-release-mobile-config.mjs";

test("accepts the secure release defaults", () => {
  assert.doesNotThrow(() =>
    validateReleaseMobileConfig({
      CRATE_ALLOW_MIXED_CONTENT: "false",
    }),
  );
});

test("rejects mixed content in a release build", () => {
  assert.throws(
    () =>
      validateReleaseMobileConfig({
        CRATE_ALLOW_MIXED_CONTENT: "true",
      }),
    /mixed content/i,
  );
});

test("rejects release server URLs that use HTTP", () => {
  assert.throws(
    () =>
      validateReleaseMobileConfig({
        VITE_API_URL: "http://localhost:8585",
      }),
    /HTTPS/i,
  );
});

test("validates matching registered Cast IDs when tagged builds enable custom Cast", () => {
  assert.throws(
    () =>
      validateReleaseMobileConfig({
        CRATE_REQUIRE_CUSTOM_CAST_RECEIVER: "true",
        VITE_CAST_CUSTOM_RECEIVER_ENABLED: "true",
      }),
    /registered Cast receiver/i,
  );
  assert.throws(
    () =>
      validateReleaseMobileConfig({
        CRATE_REQUIRE_CUSTOM_CAST_RECEIVER: "true",
        CRATE_CAST_RECEIVER_APP_ID: "CC1AD845",
        VITE_CAST_RECEIVER_APP_ID: "CC1AD845",
        VITE_CAST_CUSTOM_RECEIVER_ENABLED: "true",
      }),
    /registered Cast receiver/i,
  );
  assert.throws(
    () =>
      validateReleaseMobileConfig({
        CRATE_REQUIRE_CUSTOM_CAST_RECEIVER: "true",
        CRATE_CAST_RECEIVER_APP_ID: "ABCD1234",
        VITE_CAST_RECEIVER_APP_ID: "WXYZ5678",
        VITE_CAST_CUSTOM_RECEIVER_ENABLED: "true",
      }),
    /must match/i,
  );
  assert.doesNotThrow(() =>
    validateReleaseMobileConfig({
      CRATE_REQUIRE_CUSTOM_CAST_RECEIVER: "true",
      CRATE_CAST_RECEIVER_APP_ID: "ABCD1234",
      VITE_CAST_RECEIVER_APP_ID: "ABCD1234",
      VITE_CAST_CUSTOM_RECEIVER_ENABLED: "false",
    }),
  );

  assert.doesNotThrow(() =>
    validateReleaseMobileConfig({
      CRATE_REQUIRE_CUSTOM_CAST_RECEIVER: "true",
      CRATE_CAST_RECEIVER_APP_ID: "ABCD1234",
      VITE_CAST_RECEIVER_APP_ID: "ABCD1234",
      VITE_CAST_CUSTOM_RECEIVER_ENABLED: "true",
    }),
  );
});

test("allows tagged releases to use Google's default receiver when custom Cast is off", () => {
  assert.doesNotThrow(() =>
    validateReleaseMobileConfig({
      CRATE_REQUIRE_CUSTOM_CAST_RECEIVER: "true",
      CRATE_CAST_RECEIVER_APP_ID: "CC1AD845",
      VITE_CAST_RECEIVER_APP_ID: "CC1AD845",
      VITE_CAST_CUSTOM_RECEIVER_ENABLED: "false",
    }),
  );
});

test("rejects the iOS native player flag in a release build", () => {
  assert.throws(
    () => validateReleaseMobileConfig({ VITE_IOS_NATIVE_PLAYER: "true" }),
    /iOS native player/i,
  );
  assert.doesNotThrow(() =>
    validateReleaseMobileConfig({ VITE_IOS_NATIVE_PLAYER: "false" }),
  );
});

test("reads the iOS native player flag from the capacitor env files", () => {
  const root = mkdtempSync(join(tmpdir(), "crate-release-env-"));
  try {
    writeFileSync(
      join(root, ".env.capacitor"),
      "VITE_IOS_NATIVE_PLAYER=true\nVITE_API_URL=http://localhost:8585\n",
    );

    const env = releaseMobileEnv({}, root);

    assert.equal(env.VITE_IOS_NATIVE_PLAYER, "true");
    assert.equal(env.VITE_API_URL, undefined);
    assert.throws(() => validateReleaseMobileConfig(env), /iOS native player/i);
    assert.equal(
      releaseMobileEnv({ VITE_IOS_NATIVE_PLAYER: "false" }, root)
        .VITE_IOS_NATIVE_PLAYER,
      "false",
    );
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
