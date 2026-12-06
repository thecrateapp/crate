import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AppUpdatePermissionRequired,
  checkForAppUpdate,
  getAppUpdateState,
  installAppUpdate,
  registerAppUpdateDriver,
  subscribeAppUpdate,
  type AppUpdateDriver,
} from "./app-update";

let unregister: (() => void) | null = null;

function register(driver: Partial<AppUpdateDriver> = {}) {
  const full: AppUpdateDriver = {
    inPlace: true,
    check: vi.fn(async () => ({ version: "3.9.0" })),
    install: vi.fn(async () => undefined),
    ...driver,
  };
  unregister = registerAppUpdateDriver(full);
  return full;
}

afterEach(() => {
  unregister?.();
  unregister = null;
});

describe("app update store", () => {
  it("is unsupported until a driver registers", () => {
    expect(getAppUpdateState()).toMatchObject({
      supported: false,
      status: "idle",
    });
  });

  it("registers a driver and reports whether it installs in place", () => {
    register({ inPlace: false });

    expect(getAppUpdateState()).toMatchObject({
      supported: true,
      inPlace: false,
      status: "idle",
    });
  });

  it("returns to unsupported when the driver unregisters", () => {
    register();
    unregister?.();
    unregister = null;

    expect(getAppUpdateState().supported).toBe(false);
  });

  it("does nothing without a driver", async () => {
    await checkForAppUpdate();
    await installAppUpdate();

    expect(getAppUpdateState().status).toBe("idle");
  });

  it("reports an available version", async () => {
    register();

    await checkForAppUpdate();

    expect(getAppUpdateState()).toMatchObject({
      status: "available",
      version: "3.9.0",
    });
  });

  it("reports up to date when the driver finds nothing", async () => {
    register({ check: vi.fn(async () => null) });

    await checkForAppUpdate();

    expect(getAppUpdateState()).toMatchObject({
      status: "upToDate",
      version: null,
    });
  });

  it("keeps a failed check as an error and recovers on the next one", async () => {
    const check = vi
      .fn()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ version: "3.9.0" });
    register({ check });

    await checkForAppUpdate();
    expect(getAppUpdateState()).toMatchObject({
      status: "error",
      error: "offline",
    });

    await checkForAppUpdate();
    expect(getAppUpdateState()).toMatchObject({
      status: "available",
      error: null,
    });
  });

  it("does not start a second check while one is running", async () => {
    let finish: (value: { version: string } | null) => void = () => {};
    const check = vi.fn(
      () =>
        new Promise<{ version: string } | null>((resolve) => {
          finish = resolve;
        }),
    );
    register({ check });

    const first = checkForAppUpdate();
    await checkForAppUpdate();
    finish({ version: "3.9.0" });
    await first;

    expect(check).toHaveBeenCalledTimes(1);
  });

  it("installs only after an update was found", async () => {
    const driver = register();

    await installAppUpdate();
    expect(driver.install).not.toHaveBeenCalled();

    await checkForAppUpdate();
    await installAppUpdate();
    expect(driver.install).toHaveBeenCalledTimes(1);
  });

  it("never installs when the install is the user's own", async () => {
    const driver = register({ inPlace: false });

    await checkForAppUpdate();
    await installAppUpdate();

    expect(driver.install).not.toHaveBeenCalled();
    expect(getAppUpdateState().status).toBe("available");
  });

  it("publishes download progress while installing", async () => {
    const seen: Array<number | null> = [];
    const install = vi.fn(async (onProgress: (f: number | null) => void) => {
      onProgress(0.25);
      seen.push(getAppUpdateState().progress);
      onProgress(null);
      seen.push(getAppUpdateState().progress);
    });
    register({ install });

    await checkForAppUpdate();
    await installAppUpdate();

    expect(seen).toEqual([0.25, null]);
  });

  it("turns a failed install into an error the user can retry", async () => {
    register({ install: vi.fn(async () => Promise.reject(new Error("disk"))) });

    await checkForAppUpdate();
    await installAppUpdate();

    expect(getAppUpdateState()).toMatchObject({
      status: "error",
      error: "disk",
      progress: null,
    });
  });

  it("offers the update again once the installer was handed over", async () => {
    register();

    await checkForAppUpdate();
    await installAppUpdate();

    expect(getAppUpdateState()).toMatchObject({
      status: "available",
      version: "3.9.0",
      progress: null,
    });
  });

  it("waits for the user to allow installs and keeps the version on offer", async () => {
    const install = vi
      .fn()
      .mockRejectedValueOnce(new AppUpdatePermissionRequired())
      .mockResolvedValueOnce(undefined);
    register({ install });

    await checkForAppUpdate();
    await installAppUpdate();
    expect(getAppUpdateState()).toMatchObject({
      status: "permission",
      version: "3.9.0",
      progress: null,
      error: null,
    });

    await installAppUpdate();
    expect(install).toHaveBeenCalledTimes(2);
    expect(getAppUpdateState().status).toBe("available");
  });

  it("ignores the result of a driver that was replaced meanwhile", async () => {
    let finish: (value: { version: string } | null) => void = () => {};
    register({
      check: () =>
        new Promise<{ version: string } | null>((resolve) => {
          finish = resolve;
        }),
    });
    const pending = checkForAppUpdate();
    register({ check: vi.fn(async () => null) });

    finish({ version: "9.9.9" });
    await pending;

    expect(getAppUpdateState().version).toBeNull();
  });

  it("notifies subscribers on every change and stops after unsubscribe", async () => {
    const listener = vi.fn();
    const off = subscribeAppUpdate(listener);
    register();

    await checkForAppUpdate();
    const calls = listener.mock.calls.length;
    off();
    await checkForAppUpdate();

    expect(calls).toBeGreaterThan(1);
    expect(listener.mock.calls.length).toBe(calls);
  });
});
