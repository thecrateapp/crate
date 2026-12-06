import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const platform = vi.hoisted(() => ({
  isTauriRuntime: false,
  isCapacitorRuntime: false,
}));
vi.mock("@/lib/platform", () => platform);

const capacitorApp = vi.hoisted(() => ({ getInfo: vi.fn() }));
vi.mock("@capacitor/app", () => ({ App: capacitorApp }));

import {
  getAppVersion,
  loadAppVersion,
  resetAppVersionForTests,
} from "./app-version";

const tauriInvoke = vi.fn();

beforeEach(() => {
  resetAppVersionForTests();
  platform.isTauriRuntime = false;
  platform.isCapacitorRuntime = false;
  tauriInvoke.mockReset();
  capacitorApp.getInfo.mockReset();
  Object.assign(window, { __crateTauriInvoke: tauriInvoke });
});

afterEach(() => {
  Reflect.deleteProperty(window, "__crateTauriInvoke");
});

describe("app version", () => {
  it("is unknown until it is loaded", () => {
    expect(getAppVersion()).toBeNull();
  });

  it("reads the desktop version from the Tauri app plugin", async () => {
    platform.isTauriRuntime = true;
    tauriInvoke.mockResolvedValue("3.8.2");

    await expect(loadAppVersion()).resolves.toBe("3.8.2");

    expect(tauriInvoke).toHaveBeenCalledWith("plugin:app|version");
    expect(getAppVersion()).toBe("3.8.2");
  });

  it("reads the mobile version from Capacitor", async () => {
    platform.isCapacitorRuntime = true;
    capacitorApp.getInfo.mockResolvedValue({ id: "app", version: "3.8.2" });

    await expect(loadAppVersion()).resolves.toBe("3.8.2");
    expect(getAppVersion()).toBe("3.8.2");
  });

  it("has no version on the web, which always runs the server's build", async () => {
    await expect(loadAppVersion()).resolves.toBeNull();

    expect(tauriInvoke).not.toHaveBeenCalled();
    expect(capacitorApp.getInfo).not.toHaveBeenCalled();
  });

  it("stays null when the native read fails", async () => {
    platform.isTauriRuntime = true;
    tauriInvoke.mockRejectedValue(new Error("not allowed"));

    await expect(loadAppVersion()).resolves.toBeNull();
    expect(getAppVersion()).toBeNull();
  });

  it("treats an empty version as unknown", async () => {
    platform.isCapacitorRuntime = true;
    capacitorApp.getInfo.mockResolvedValue({ id: "app", version: "" });

    await expect(loadAppVersion()).resolves.toBeNull();
  });

  it("reads the native version once", async () => {
    platform.isTauriRuntime = true;
    tauriInvoke.mockResolvedValue("3.8.2");

    await Promise.all([loadAppVersion(), loadAppVersion()]);
    await loadAppVersion();

    expect(tauriInvoke).toHaveBeenCalledTimes(1);
  });
});
