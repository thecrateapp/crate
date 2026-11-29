const ALLOWED_FIXED_SERVER_ORIGINS = new Set([
  "https://api.dev.lespedants.org",
  "https://api.lespedants.org",
]);
const DEFAULT_OAUTH_SCHEME = "cratemusic";
const OAUTH_SCHEME_PATTERN = /^[a-z][a-z0-9+.-]*$/;

function resolveFixedServerUrl(value: string | undefined): string {
  const raw = value?.trim();
  if (!raw) return "";

  const parsed = new URL(raw);
  if (
    !ALLOWED_FIXED_SERVER_ORIGINS.has(parsed.origin) ||
    parsed.username ||
    parsed.password
  ) {
    throw new Error(
      "VITE_CRATE_FIXED_SERVER_URL must use an approved Crate API origin",
    );
  }
  return parsed.origin;
}

function resolveOAuthScheme(value: string | undefined): string {
  const scheme = value?.trim().toLowerCase() || DEFAULT_OAUTH_SCHEME;
  if (!OAUTH_SCHEME_PATTERN.test(scheme)) {
    throw new Error("VITE_CRATE_OAUTH_SCHEME is not a valid URL scheme");
  }
  return scheme;
}

export const FIXED_SERVER_URL = resolveFixedServerUrl(
  import.meta.env.VITE_CRATE_FIXED_SERVER_URL,
);
// The Android debug build (application id app.cratemusic.crate.debug, see
// android/app/build.gradle) registers only this scheme for the OAuth callback.
export const DEBUG_OAUTH_SCHEME = "cratemusic-dbg";
const DEBUG_APP_ID_SUFFIX = ".debug";

export function getNativeOAuthScheme(): string {
  return resolveOAuthScheme(import.meta.env.VITE_CRATE_OAUTH_SCHEME);
}

// The scheme the installed app receives OAuth callbacks on. A debug install
// always uses the debug scheme, whatever VITE_CRATE_OAUTH_SCHEME the synced
// web bundle was built with: a release-mode bundle in a debug APK would
// otherwise send the Google sign-in back to the release app.
export function nativeOAuthSchemeForApp(
  appId: string | null | undefined,
): string {
  if (appId?.trim().endsWith(DEBUG_APP_ID_SUFFIX)) return DEBUG_OAUTH_SCHEME;
  return getNativeOAuthScheme();
}

export function nativeOAuthCallbackUrl(scheme: string): string {
  return `${scheme}://oauth/callback`;
}
