import type { TFunction } from "i18next";

import { ApiError } from "../../../shared/web/api";

/**
 * Errors the UI can explain. Their `message` stays an English diagnostic for
 * logs; the UI shows the translation of `code`.
 */
export type UserFacingErrorCode =
  | "network"
  | "server_unavailable"
  | "rate_limited"
  | "forbidden"
  | "offline_storage_budget"
  | "offline_storage_full";

export class UserFacingError extends Error {
  readonly code: UserFacingErrorCode;

  constructor(code: UserFacingErrorCode, message: string) {
    super(message);
    this.name = "UserFacingError";
    this.code = code;
  }
}

const CODE_KEYS: Record<UserFacingErrorCode, string> = {
  network: "errors.network",
  server_unavailable: "errors.serverUnavailable",
  rate_limited: "errors.rateLimited",
  forbidden: "errors.forbidden",
  offline_storage_budget: "errors.offlineStorageBudget",
  offline_storage_full: "errors.offlineStorageFull",
};

// fetch() rejects with a TypeError whose text depends on the engine:
// WebKit "Load failed", Chromium "Failed to fetch", Gecko "NetworkError ...".
const NETWORK_FAILURE =
  /load failed|failed to fetch|networkerror|network request failed/i;

export function isNetworkFailure(error: unknown): boolean {
  return error instanceof TypeError && NETWORK_FAILURE.test(error.message);
}

export function userFacingErrorCode(
  error: unknown,
): UserFacingErrorCode | null {
  if (error instanceof UserFacingError) return error.code;
  if (isNetworkFailure(error)) return "network";
  if (error instanceof ApiError) {
    if (error.status === 429) return "rate_limited";
    if (error.status === 403) return "forbidden";
    if (error.status >= 500) return "server_unavailable";
  }
  return null;
}

/**
 * The translated text for an error shown to the user. Raw `Error.message`
 * (WebKit "Load failed", an API error body, internal diagnostics) is never
 * shown: unknown errors fall back to the caller's generic key.
 */
export function userFacingErrorMessage(
  error: unknown,
  t: TFunction,
  fallbackKey: string,
): string {
  const code = userFacingErrorCode(error);
  return t(code ? CODE_KEYS[code] : fallbackKey);
}
