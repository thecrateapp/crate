import { beforeEach, describe, expect, it, vi } from "vitest";

const downloads = vi.hoisted(() => ({
  available: vi.fn(() => true),
  cancel: vi.fn(async () => {}),
}));

vi.mock("@/lib/offline-native-downloads", () => ({
  nativeBackgroundDownloadsAvailable: downloads.available,
  cancelNativeBackgroundDownloadsForProfile: downloads.cancel,
}));

import {
  persistVerifiedOfflineIdentity,
  revokeOfflineIdentityForServer,
} from "@/lib/offline-identity";

describe("revoking the offline identity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    downloads.available.mockReturnValue(true);
    localStorage.clear();
  });

  it("cancels the revoked server's iOS background downloads only", () => {
    persistVerifiedOfflineIdentity({
      serverId: "server-a",
      serverUrl: "https://a.example.test",
      userId: 1,
      profileKey: "profile-a-1",
    });

    expect(revokeOfflineIdentityForServer("server-a")).toBe(true);

    expect(downloads.cancel).toHaveBeenCalledOnce();
    expect(downloads.cancel).toHaveBeenCalledWith("profile-a-1");
  });

  it("cancels nothing for a server without an active identity", () => {
    revokeOfflineIdentityForServer("server-b");

    expect(downloads.cancel).not.toHaveBeenCalled();
  });

  it("leaves other platforms alone", () => {
    downloads.available.mockReturnValue(false);

    revokeOfflineIdentityForServer("server-a");

    expect(downloads.cancel).not.toHaveBeenCalled();
  });
});
