import { describe, expect, it, vi } from "vitest";

import { requestAndroidPlaybackNotificationPermission } from "@/lib/android-native-notifications";

function permissionsPlugin(notifications: "granted" | "prompt") {
  return {
    checkPermissions: vi.fn().mockResolvedValue({ notifications }),
    requestPermissions: vi.fn().mockResolvedValue({ notifications: "granted" }),
  };
}

describe("Android playback notification permission", () => {
  it("does not prompt when notifications are already allowed", async () => {
    const plugin = permissionsPlugin("granted");

    await requestAndroidPlaybackNotificationPermission(plugin);

    expect(plugin.requestPermissions).not.toHaveBeenCalled();
  });

  it("asks for the notifications permission otherwise", async () => {
    const plugin = permissionsPlugin("prompt");

    await requestAndroidPlaybackNotificationPermission(plugin);

    expect(plugin.requestPermissions).toHaveBeenCalledWith({
      permissions: ["notifications"],
    });
  });

  it("keeps playback going when the permission check fails", async () => {
    const plugin = permissionsPlugin("prompt");
    plugin.checkPermissions.mockRejectedValue(new Error("no activity"));

    await expect(
      requestAndroidPlaybackNotificationPermission(plugin),
    ).resolves.toBeUndefined();
  });
});
