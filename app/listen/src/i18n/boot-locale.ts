import { detectPreferredLocale } from "@/i18n/language-detector";
import { getLocalListenLocalePreference } from "@/i18n/language-preference";
import type { ListenLocale } from "@/i18n/locales";

function browserLanguages(): readonly string[] {
  if (typeof navigator === "undefined") return [];
  return navigator.languages ?? [];
}

/**
 * The locale Listen boots with before i18next exists: the device preference
 * chosen in Settings, then the browser languages, then the fallback.
 */
export function resolveBootLocale(): ListenLocale {
  return detectPreferredLocale({
    devicePreference: getLocalListenLocalePreference(),
    browserLanguages: browserLanguages(),
  });
}

/** Keeps `<html lang>` in sync so assistive tech reads copy with the right voice. */
export function applyDocumentLocale(locale: ListenLocale): void {
  if (typeof document === "undefined") return;
  if (document.documentElement.lang !== locale) {
    document.documentElement.lang = locale;
  }
}
