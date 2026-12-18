import type { CrateNativePlaybackPlugin } from "@/lib/native-playback-plugin";

type PermissionsPlugin = Pick<
  CrateNativePlaybackPlugin,
  "checkPermissions" | "requestPermissions"
>;

/**
 * Android 13+ shows the playback notification (and its media controls) only
 * with POST_NOTIFICATIONS. Asked once, best-effort: playback keeps working
 * when the listener declines.
 */
export async function requestAndroidPlaybackNotificationPermission(
  plugin: PermissionsPlugin,
): Promise<void> {
  try {
    const permissions = await plugin.checkPermissions();
    if (permissions.notifications === "granted") return;
    await plugin.requestPermissions({ permissions: ["notifications"] });
  } catch {
    // Notification permission is best-effort; playback must keep working if declined.
  }
}
