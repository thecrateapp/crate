import { registerPlugin, type PluginListenerHandle } from "@capacitor/core";

import {
  AppUpdatePermissionRequired,
  registerAppUpdateDriver,
  type AppUpdateDriver,
} from "@/lib/app-update";

interface CrateAppUpdatePlugin {
  check(): Promise<{ available: boolean; versionName?: string }>;
  install(): Promise<void>;
  addListener(
    eventName: "downloadProgress",
    listener: (progress: { received: number; total: number }) => void,
  ): Promise<PluginListenerHandle>;
}

const PERMISSION_REQUIRED = "permission_required";

export function createAndroidUpdateDriver(
  plugin: CrateAppUpdatePlugin = registerPlugin<CrateAppUpdatePlugin>(
    "CrateAppUpdate",
  ),
): AppUpdateDriver {
  return {
    inPlace: true,

    async check() {
      const result = await plugin.check();
      return result.available && result.versionName
        ? { version: result.versionName }
        : null;
    },

    async install(onProgress) {
      const listener = await plugin.addListener(
        "downloadProgress",
        ({ received, total }) =>
          onProgress(total > 0 ? Math.min(1, received / total) : null),
      );
      try {
        await plugin.install();
      } catch (error) {
        if ((error as { code?: string } | null)?.code === PERMISSION_REQUIRED) {
          throw new AppUpdatePermissionRequired();
        }
        throw error;
      } finally {
        await listener.remove();
      }
    },
  };
}

export function initAndroidUpdates(): void {
  registerAppUpdateDriver(createAndroidUpdateDriver());
}
