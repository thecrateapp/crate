import { beforeEach, describe, expect, it, vi } from "vitest";

const downloads = vi.hoisted(() => ({
  available: vi.fn(() => true),
  cancel: vi.fn(async () => {}),
}));

vi.mock("@/lib/offline-native-downloads", () => ({
  nativeBackgroundDownloadsAvailable: downloads.available,
  cancelNativeBackgroundDownloads: downloads.cancel,
}));

import { revokeOfflineIdentityForServer } from "@/lib/offline-identity";

describe("revoking the offline identity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it("cancels every iOS background download queued with the old token", () => {
    expect(revokeOfflineIdentityForServer("server-a")).toBe(true);

    expect(downloads.cancel).toHaveBeenCalledWith();
  });

  it("leaves other platforms alone", () => {
    downloads.available.mockReturnValue(false);

    revokeOfflineIdentityForServer("server-a");

    expect(downloads.cancel).not.toHaveBeenCalled();
  });
});
