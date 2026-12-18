import i18next, { type TFunction } from "i18next";
import { beforeAll, describe, expect, it } from "vitest";

import en from "@/i18n/catalogs/en.json";
import es from "@/i18n/catalogs/es.json";
import { ApiError } from "../../../shared/web/api";
import {
  isNetworkFailure,
  UserFacingError,
  userFacingErrorMessage,
} from "@/lib/user-facing-error";

let t: TFunction;

beforeAll(async () => {
  const instance = i18next.createInstance();
  await instance.init({
    lng: "es",
    resources: { en: { translation: en }, es: { translation: es } },
    keySeparator: false,
    interpolation: { escapeValue: false },
  });
  t = instance.t;
});

const FALLBACK = "actions.offline.toasts.updateFailed";

describe("userFacingErrorMessage", () => {
  it.each([
    ["WebKit", new TypeError("Load failed")],
    ["Chromium", new TypeError("Failed to fetch")],
    ["Gecko", new TypeError("NetworkError when attempting to fetch resource.")],
  ])("translates a %s network failure", (_engine, error) => {
    expect(isNetworkFailure(error)).toBe(true);
    expect(userFacingErrorMessage(error, t, FALLBACK)).toBe(
      es["errors.network"],
    );
  });

  it("never shows a raw API error body", () => {
    const error = new ApiError(400, '{"detail":"Album 12 has no tracks"}');
    const message = userFacingErrorMessage(error, t, FALLBACK);
    expect(message).toBe(es[FALLBACK]);
    expect(message).not.toContain("detail");
  });

  it.each([
    [429, "errors.rateLimited"],
    [403, "errors.forbidden"],
    [500, "errors.serverUnavailable"],
    [503, "errors.serverUnavailable"],
  ] as const)("maps API status %s to %s", (status, key) => {
    expect(
      userFacingErrorMessage(new ApiError(status, "{}"), t, FALLBACK),
    ).toBe(es[key]);
  });

  it("translates typed errors by code, not by message", () => {
    const error = new UserFacingError(
      "offline_storage_budget",
      "Offline copies are above the iOS browser storage budget",
    );
    expect(userFacingErrorMessage(error, t, FALLBACK)).toBe(
      es["errors.offlineStorageBudget"],
    );
  });

  it.each([
    new Error("Track offline requires track identity"),
    new TypeError("undefined is not an object"),
    "plain string",
    null,
  ])("falls back to the generic key for %s", (error) => {
    expect(userFacingErrorMessage(error, t, FALLBACK)).toBe(es[FALLBACK]);
  });
});
