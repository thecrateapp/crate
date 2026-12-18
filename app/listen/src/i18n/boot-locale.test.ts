import { afterEach, describe, expect, it } from "vitest";

import { applyDocumentLocale, resolveBootLocale } from "@/i18n/boot-locale";

function setBrowserLanguages(languages: string[]) {
  Object.defineProperty(navigator, "languages", {
    value: languages,
    configurable: true,
  });
}

describe("boot locale", () => {
  afterEach(() => {
    localStorage.clear();
    setBrowserLanguages(["en-US"]);
    document.documentElement.lang = "en";
  });

  it("prefers the locale chosen in Settings over the browser", () => {
    localStorage.setItem("crate-listen-locale", "eu");
    setBrowserLanguages(["es-ES"]);
    expect(resolveBootLocale()).toBe("eu");
  });

  it("falls back to the first supported browser language", () => {
    setBrowserLanguages(["pl-PL", "es-ES", "en-US"]);
    expect(resolveBootLocale()).toBe("es");
  });

  it("falls back to English when nothing is supported", () => {
    setBrowserLanguages(["pl-PL"]);
    expect(resolveBootLocale()).toBe("en");
  });

  it("writes the locale to the html lang attribute", () => {
    applyDocumentLocale("es");
    expect(document.documentElement.lang).toBe("es");
  });
});
