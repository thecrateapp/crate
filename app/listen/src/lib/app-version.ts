import { App } from "@capacitor/app";

import { isCapacitorRuntime, isTauriRuntime } from "@/lib/platform";

let version: string | null = null;
let pending: Promise<string | null> | null = null;

async function readVersion(): Promise<string | null> {
  try {
    if (isTauriRuntime) {
      return (
        (await window.__crateTauriInvoke?.<string>("plugin:app|version")) ||
        null
      );
    }
    if (isCapacitorRuntime) {
      return (await App.getInfo()).version || null;
    }
  } catch {
    /* the version is diagnostic only */
  }
  return null;
}

export function getAppVersion(): string | null {
  return version;
}

export function loadAppVersion(): Promise<string | null> {
  pending ??= readVersion().then((value) => {
    version = value;
    return value;
  });
  return pending;
}

export function resetAppVersionForTests(): void {
  version = null;
  pending = null;
}
