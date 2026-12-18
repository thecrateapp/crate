import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const runtime = vi.hoisted(() => ({ native: false }));

vi.mock("@/lib/platform", () => ({
  get usesNativeFilesystem() {
    return runtime.native;
  },
}));

import {
  requestPersistentOfflineStorage,
  resetOfflineStoragePersistenceForTests,
} from "@/lib/offline-storage-persistence";

function stubStorage(storage: Partial<StorageManager> | undefined) {
  Object.defineProperty(navigator, "storage", {
    value: storage,
    configurable: true,
  });
}

describe("requestPersistentOfflineStorage", () => {
  const original = Object.getOwnPropertyDescriptor(navigator, "storage");

  beforeEach(() => {
    runtime.native = false;
    resetOfflineStoragePersistenceForTests();
  });

  afterEach(() => {
    if (original) Object.defineProperty(navigator, "storage", original);
    else delete (navigator as { storage?: unknown }).storage;
  });

  it("does not ask when storage is already persistent", async () => {
    const persist = vi.fn(async () => true);
    stubStorage({ persisted: async () => true, persist });

    await expect(requestPersistentOfflineStorage()).resolves.toBe(true);
    expect(persist).not.toHaveBeenCalled();
  });

  it("asks once and warns only once when the browser refuses", async () => {
    const persist = vi.fn(async () => false);
    const onDenied = vi.fn();
    stubStorage({ persisted: async () => false, persist });

    await expect(requestPersistentOfflineStorage(onDenied)).resolves.toBe(
      false,
    );
    await expect(requestPersistentOfflineStorage(onDenied)).resolves.toBe(
      false,
    );

    expect(persist).toHaveBeenCalledTimes(1);
    expect(onDenied).toHaveBeenCalledTimes(1);
  });

  it("does not warn when persistence is granted", async () => {
    const onDenied = vi.fn();
    stubStorage({ persisted: async () => false, persist: async () => true });

    await expect(requestPersistentOfflineStorage(onDenied)).resolves.toBe(true);
    expect(onDenied).not.toHaveBeenCalled();
  });

  it("skips native shells, which keep their own files", async () => {
    runtime.native = true;
    const persist = vi.fn(async () => false);
    stubStorage({ persisted: async () => false, persist });

    await expect(requestPersistentOfflineStorage()).resolves.toBeNull();
    expect(persist).not.toHaveBeenCalled();
  });

  it("resolves null where the Storage API is missing", async () => {
    stubStorage(undefined);
    await expect(requestPersistentOfflineStorage()).resolves.toBeNull();
  });
});
