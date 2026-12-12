import { fileURLToPath } from "node:url";

import { loadEnv } from "vite";

const IOS_NATIVE_PLAYER_FLAG = "VITE_IOS_NATIVE_PLAYER";

/**
 * The environment a Capacitor build sees: the shell's variables over the
 * values Vite reads from the `.env*` files of the capacitor mode. Only the
 * flags checked from files are read from them.
 */
export function releaseMobileEnv(
  env,
  root = fileURLToPath(new URL("..", import.meta.url)),
) {
  const fileEnv = loadEnv("capacitor", root, IOS_NATIVE_PLAYER_FLAG);
  return { ...fileEnv, ...env };
}

export function validateReleaseMobileConfig(env) {
  if (env.CRATE_ALLOW_MIXED_CONTENT === "true") {
    throw new Error("Release mobile builds cannot enable mixed content");
  }
  if (env.VITE_ALLOW_INSECURE_LOOPBACK === "true") {
    throw new Error("Release mobile builds cannot allow insecure loopback");
  }
  if (env[IOS_NATIVE_PLAYER_FLAG] === "true") {
    throw new Error(
      "Release mobile builds cannot enable the iOS native player before it replaces the web engine",
    );
  }
  if (env.VITE_API_URL) {
    const url = new URL(env.VITE_API_URL);
    if (url.protocol !== "https:") {
      throw new Error("Release mobile server URLs must use HTTPS");
    }
  }
  if (
    env.CRATE_REQUIRE_CUSTOM_CAST_RECEIVER === "true" &&
    env.VITE_CAST_CUSTOM_RECEIVER_ENABLED === "true"
  ) {
    const nativeAppId = env.CRATE_CAST_RECEIVER_APP_ID?.trim();
    const webAppId = env.VITE_CAST_RECEIVER_APP_ID?.trim();
    const registeredAppId = /^[A-Za-z0-9]{8}$/;
    if (
      !nativeAppId ||
      !webAppId ||
      nativeAppId === "CC1AD845" ||
      webAppId === "CC1AD845" ||
      !registeredAppId.test(nativeAppId) ||
      !registeredAppId.test(webAppId)
    ) {
      throw new Error(
        "Tagged mobile releases require a registered Cast receiver application ID",
      );
    }
    if (nativeAppId !== webAppId) {
      throw new Error(
        "Native and web Cast receiver application IDs must match",
      );
    }
  }
}

if (
  process.argv[1] &&
  fileURLToPath(import.meta.url) ===
    fileURLToPath(new URL(process.argv[1], "file:"))
) {
  validateReleaseMobileConfig(releaseMobileEnv(process.env));
}
