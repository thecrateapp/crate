import { describe, expect, it } from "vitest";

import { nativeOAuthSchemeForApp } from "@/lib/mobile-build-config";

import { App } from "./capacitor-app";

describe("desktop @capacitor/app stub", () => {
  it("reports no Android debug app id, so OAuth keeps the configured scheme", async () => {
    const info = await App.getInfo();

    expect(info.id).toBe("");
    expect(nativeOAuthSchemeForApp(info.id)).toBe("cratemusic");
  });
});
