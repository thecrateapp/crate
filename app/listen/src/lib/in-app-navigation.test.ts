import { afterEach, describe, expect, it, vi } from "vitest";

import {
  getInAppNavigator,
  registerInAppNavigator,
} from "@/lib/in-app-navigation";

describe("in-app navigation registry", () => {
  let cleanup: (() => void) | null = null;
  afterEach(() => {
    cleanup?.();
    cleanup = null;
  });

  it("is empty until a navigator registers", () => {
    expect(getInAppNavigator()).toBeNull();
  });

  it("exposes the registered navigator and clears it on cleanup", () => {
    const navigate = vi.fn();
    const unregister = registerInAppNavigator(navigate);
    expect(getInAppNavigator()).toBe(navigate);
    unregister();
    expect(getInAppNavigator()).toBeNull();
  });

  it("keeps a newer registration when an older one cleans up", () => {
    const first = registerInAppNavigator(vi.fn());
    const newer = vi.fn();
    cleanup = registerInAppNavigator(newer);
    first();
    expect(getInAppNavigator()).toBe(newer);
  });
});
