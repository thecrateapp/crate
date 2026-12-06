import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@capacitor/core", () => ({ registerPlugin: vi.fn(() => ({})) }));

import {
  AppUpdatePermissionRequired,
  checkForAppUpdate,
  getAppUpdateState,
  installAppUpdate,
  registerAppUpdateDriver,
} from "@/lib/app-update";

import {
  createAndroidUpdateDriver,
  initAndroidUpdates,
} from "./android-update-driver";

type ProgressListener = (progress: { received: number; total: number }) => void;

function fakePlugin(overrides: Record<string, unknown> = {}) {
  let listener: ProgressListener = () => undefined;
  const remove = vi.fn(async () => undefined);
  const plugin = {
    check: vi.fn(async () => ({ available: true, versionName: "3.9.0" })),
    install: vi.fn(async () => {
      listener({ received: 50, total: 200 });
    }),
    addListener: vi.fn(async (_event: string, next: ProgressListener) => {
      listener = next;
      return { remove };
    }),
    ...overrides,
  };
  return {
    plugin,
    remove,
    emit: (p: Parameters<ProgressListener>[0]) => listener(p),
  };
}

function permissionDenied() {
  return Object.assign(new Error("denied"), { code: "permission_required" });
}

let unregister: (() => void) | null = null;

afterEach(() => {
  unregister?.();
  unregister = null;
});

describe("android update driver", () => {
  it("installs in place through the system installer", () => {
    expect(createAndroidUpdateDriver(fakePlugin().plugin).inPlace).toBe(true);
  });

  it("reports the version name of an available update", async () => {
    const driver = createAndroidUpdateDriver(fakePlugin().plugin);

    await expect(driver.check()).resolves.toEqual({ version: "3.9.0" });
  });

  it("reports nothing when the app is current", async () => {
    const { plugin } = fakePlugin({
      check: vi.fn(async () => ({ available: false })),
    });

    await expect(createAndroidUpdateDriver(plugin).check()).resolves.toBeNull();
  });

  it("reports nothing when the plugin announces no version name", async () => {
    const { plugin } = fakePlugin({
      check: vi.fn(async () => ({ available: true })),
    });

    await expect(createAndroidUpdateDriver(plugin).check()).resolves.toBeNull();
  });

  it("turns download events into a fraction and stops listening afterwards", async () => {
    const { plugin, remove } = fakePlugin();
    const seen: Array<number | null> = [];

    await createAndroidUpdateDriver(plugin).install((fraction) =>
      seen.push(fraction),
    );

    expect(plugin.addListener).toHaveBeenCalledWith(
      "downloadProgress",
      expect.any(Function),
    );
    expect(seen).toEqual([0.25]);
    expect(remove).toHaveBeenCalledOnce();
  });

  it("reports unknown progress when the total is not known", async () => {
    const harness = fakePlugin();
    harness.plugin.install = vi.fn(async () => {
      harness.emit({ received: 10, total: 0 });
    });
    const seen: Array<number | null> = [];

    await createAndroidUpdateDriver(harness.plugin).install((fraction) =>
      seen.push(fraction),
    );

    expect(seen).toEqual([null]);
  });

  it("asks the user to allow installs when the system requires it", async () => {
    const { plugin, remove } = fakePlugin({
      install: vi.fn(async () => Promise.reject(permissionDenied())),
    });

    await expect(
      createAndroidUpdateDriver(plugin).install(() => undefined),
    ).rejects.toBeInstanceOf(AppUpdatePermissionRequired);
    expect(remove).toHaveBeenCalledOnce();
  });

  it("passes any other install failure through", async () => {
    const { plugin, remove } = fakePlugin({
      install: vi.fn(async () => Promise.reject(new Error("disk full"))),
    });

    await expect(
      createAndroidUpdateDriver(plugin).install(() => undefined),
    ).rejects.toThrow("disk full");
    expect(remove).toHaveBeenCalledOnce();
  });
});

describe("android update flow through the store", () => {
  it("lands in the permission state, then installs once the user allowed it", async () => {
    const install = vi
      .fn()
      .mockRejectedValueOnce(permissionDenied())
      .mockResolvedValueOnce(undefined);
    const { plugin } = fakePlugin({ install });
    unregister = registerAppUpdateDriver(createAndroidUpdateDriver(plugin));

    await checkForAppUpdate();
    await installAppUpdate();
    expect(getAppUpdateState()).toMatchObject({
      status: "permission",
      version: "3.9.0",
    });

    await installAppUpdate();
    expect(install).toHaveBeenCalledTimes(2);
  });

  it("can offer the update again after the user cancels the system installer", async () => {
    const { plugin } = fakePlugin();
    unregister = registerAppUpdateDriver(createAndroidUpdateDriver(plugin));

    await checkForAppUpdate();
    await installAppUpdate();

    expect(getAppUpdateState()).toMatchObject({
      status: "available",
      version: "3.9.0",
      progress: null,
    });
  });

  it("registers its driver for the app to use", () => {
    initAndroidUpdates();

    expect(getAppUpdateState()).toMatchObject({
      supported: true,
      inPlace: true,
    });
    registerAppUpdateDriver(createAndroidUpdateDriver(fakePlugin().plugin))();
  });
});
