import type { Update } from "@tauri-apps/plugin-updater";

import {
  registerAppUpdateDriver,
  type AppUpdateDriver,
} from "@/lib/app-update";
import { runExitFlushers } from "@/lib/exit-flush";

// The installer can close the app on its own (Windows), so the open play is
// flushed before installing rather than relying on the quit path.
export const UPDATE_FLUSH_TIMEOUT_MS = 2000;

export function createDesktopUpdateDriver(inPlace: boolean): AppUpdateDriver {
  let pending: Update | null = null;

  return {
    inPlace,

    async check() {
      const { check } = await import("@tauri-apps/plugin-updater");
      pending = await check();
      return pending ? { version: pending.version } : null;
    },

    async install(onProgress) {
      const update = pending;
      if (!update) throw new Error("No update has been found");

      let total = 0;
      let received = 0;
      await update.download((event) => {
        if (event.event === "Started") {
          total = event.data.contentLength ?? 0;
          onProgress(total > 0 ? 0 : null);
        } else if (event.event === "Progress") {
          received += event.data.chunkLength;
          onProgress(total > 0 ? Math.min(1, received / total) : null);
        }
      });

      await runExitFlushers(UPDATE_FLUSH_TIMEOUT_MS);
      await update.install();

      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    },
  };
}

export async function initDesktopUpdater(): Promise<void> {
  if (import.meta.env.DEV) return;
  try {
    const inPlace =
      (await window.__crateTauriInvoke?.<boolean>("desktop_update_in_place")) ??
      false;
    registerAppUpdateDriver(createDesktopUpdateDriver(inPlace));
  } catch {
    /* without the command the shell cannot update itself */
  }
}
