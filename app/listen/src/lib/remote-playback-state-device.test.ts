import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({
  api: vi.fn(() => Promise.resolve({})),
  apiFetch: vi.fn(),
}));

vi.mock("@/lib/app-version", () => ({
  getAppVersion: vi.fn(),
  loadAppVersion: vi.fn(),
}));

import { api } from "@/lib/api";
import { getAppVersion, loadAppVersion } from "@/lib/app-version";

import {
  getCurrentConnectDevice,
  markCurrentConnectDevicePresent,
  registerCurrentConnectDevice,
} from "./remote-playback-state";

const mockApi = vi.mocked(api);
const mockGetVersion = vi.mocked(getAppVersion);
const mockLoadVersion = vi.mocked(loadAppVersion);

let loaded: string | null;

beforeEach(() => {
  mockApi.mockClear();
  loaded = null;
  mockGetVersion.mockImplementation(() => loaded);
  mockLoadVersion.mockImplementation(async () => {
    loaded = "3.8.2";
    return loaded;
  });
});

describe("current device payload", () => {
  it("carries the app version once it is known", () => {
    loaded = "3.8.2";

    expect(getCurrentConnectDevice().app_version).toBe("3.8.2");
  });

  it("leaves the version out while it is unknown", () => {
    expect(getCurrentConnectDevice().app_version).toBeUndefined();
  });
});

describe("device registration", () => {
  it("waits for the version before registering the device", async () => {
    await registerCurrentConnectDevice();

    expect(mockApi).toHaveBeenCalledWith(
      "/api/me/devices/current",
      "PUT",
      expect.objectContaining({ app_version: "3.8.2" }),
    );
  });

  it("waits for the version before refreshing presence", async () => {
    await markCurrentConnectDevicePresent();

    expect(mockApi).toHaveBeenCalledWith(
      "/api/me/devices/current/presence",
      "POST",
      expect.objectContaining({ app_version: "3.8.2" }),
    );
  });

  it("still registers the device when the version cannot be read", async () => {
    mockLoadVersion.mockResolvedValue(null);

    await registerCurrentConnectDevice();

    const body = mockApi.mock.calls[0]![2] as { app_version?: string };
    expect(body.app_version).toBeUndefined();
  });
});
