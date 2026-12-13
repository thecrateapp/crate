import { beforeEach, describe, expect, it, vi } from "vitest";

const { runtime, secureClearPrefix, secureGet, secureRemove, secureSet } =
  vi.hoisted(() => ({
    runtime: { isCapacitorRuntime: true, isTauriRuntime: false },
    secureClearPrefix: vi.fn(),
    secureGet: vi.fn(),
    secureRemove: vi.fn(),
    secureSet: vi.fn(),
  }));

vi.mock("@/lib/platform", () => ({
  usesConfigurableServer: true,
  get isCapacitorRuntime() {
    return runtime.isCapacitorRuntime;
  },
  get isTauriRuntime() {
    return runtime.isTauriRuntime;
  },
  usesSecureSessionStore: true,
}));

vi.mock("@/lib/native-secure-session", () => ({
  clearSecureSessionPrefix: secureClearPrefix,
  getSecureSessionValue: secureGet,
  setSecureSessionValue: secureSet,
  removeSecureSessionValue: secureRemove,
}));

describe("native server credential migration", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.resetAllMocks();
    localStorage.clear();
    secureGet.mockResolvedValue(null);
    secureSet.mockResolvedValue(undefined);
    secureRemove.mockResolvedValue(undefined);
    secureClearPrefix.mockResolvedValue(0);
    runtime.isCapacitorRuntime = true;
    runtime.isTauriRuntime = false;
  });

  it("preserves the pre-upgrade server registry during native bootstrap", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          token: "access-secret",
          tokenExpiresAt: "2030-01-01T00:00:00Z",
          refreshToken: "refresh-secret",
        },
      ]),
    );
    localStorage.setItem("crate-current-server", "server-1");
    secureSet.mockResolvedValue(undefined);
    secureGet.mockResolvedValueOnce(null).mockResolvedValue(
      JSON.stringify({
        token: "access-secret",
        refreshToken: "refresh-secret",
        generation: 1,
      }),
    );
    const store = await import("./server-store");

    await store.bootstrapNativeSessionStore();

    expect(store.getCurrentServer()).toMatchObject({
      id: "server-1",
      token: "access-secret",
      refreshToken: "refresh-secret",
    });
    expect(localStorage.getItem("crate-servers")).not.toContain(
      "access-secret",
    );
    expect(localStorage.getItem("crate-servers:v1")).toBeNull();
  });

  it("moves legacy tokens to native secure storage before stripping metadata", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          token: "access-secret",
          tokenExpiresAt: "2030-01-01T00:00:00Z",
          refreshToken: "refresh-secret",
        },
      ]),
    );
    secureSet.mockResolvedValue(undefined);
    secureGet.mockResolvedValueOnce(null).mockResolvedValue(
      JSON.stringify({
        token: "access-secret",
        refreshToken: "refresh-secret",
        generation: 1,
      }),
    );
    const store = await import("./server-store");

    await store.bootstrapNativeSessionStore();

    expect(secureSet).toHaveBeenCalledWith(
      "crate.session.server-1",
      JSON.stringify({
        token: "access-secret",
        refreshToken: "refresh-secret",
        generation: 1,
      }),
    );
    expect(store.getServers()[0]).toMatchObject({
      token: "access-secret",
      refreshToken: "refresh-secret",
    });
    expect(localStorage.getItem("crate-servers")).not.toContain(
      "access-secret",
    );
    expect(localStorage.getItem("crate-servers")).not.toContain(
      "refresh-secret",
    );
  });

  it("preserves legacy credentials when secure verification fails", async () => {
    const legacy = JSON.stringify([
      {
        id: "server-1",
        label: "Crate",
        url: "https://api.example.com",
        token: "access-secret",
        tokenExpiresAt: null,
        refreshToken: "refresh-secret",
      },
    ]);
    localStorage.setItem("crate-servers", legacy);
    secureSet.mockRejectedValue(new Error("keystore unavailable"));
    const store = await import("./server-store");

    await expect(store.bootstrapNativeSessionStore()).rejects.toThrow(
      "Native session migration failed",
    );

    expect(localStorage.getItem("crate-servers")).toBe(legacy);
  });

  it("keeps plaintext credentials if the registry cannot be sanitized after secure verification", async () => {
    const legacy = JSON.stringify([
      {
        id: "server-1",
        label: "Crate",
        url: "https://api.example.com",
        token: "access-secret",
        tokenExpiresAt: null,
        refreshToken: "refresh-secret",
      },
    ]);
    localStorage.setItem("crate-servers", legacy);
    const verified = JSON.stringify({
      token: "access-secret",
      refreshToken: "refresh-secret",
      generation: 1,
    });
    secureGet.mockResolvedValueOnce(null).mockResolvedValue(verified);
    const originalSetItem = localStorage.setItem.bind(localStorage);
    vi.spyOn(localStorage, "setItem").mockImplementation((key, value) => {
      if (key === "crate-servers") throw new Error("storage unavailable");
      originalSetItem(key, value);
    });
    const store = await import("./server-store");

    await expect(store.bootstrapNativeSessionStore()).rejects.toThrow(
      "Native session migration failed",
    );

    expect(secureSet).toHaveBeenCalledOnce();
    expect(localStorage.getItem("crate-servers")).toBe(legacy);
  });

  it("loads an existing secure session into memory before React renders", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    secureGet.mockResolvedValue(
      JSON.stringify({
        token: "access-secret",
        refreshToken: "refresh-secret",
      }),
    );
    const store = await import("./server-store");

    await store.bootstrapNativeSessionStore();

    expect(store.getServers()[0]).toMatchObject({
      token: "access-secret",
      refreshToken: "refresh-secret",
    });
  });

  it("keeps the pre-server token until secure migration is verified", async () => {
    localStorage.setItem("crate-auth-token", "access-secret");
    secureSet.mockResolvedValue(undefined);
    secureGet.mockResolvedValue(
      JSON.stringify({
        token: "access-secret",
        refreshToken: null,
        generation: 1,
      }),
    );
    const store = await import("./server-store");

    store.migrateLegacyToken("https://api.example.com");

    expect(localStorage.getItem("crate-auth-token")).toBe("access-secret");
    expect(localStorage.getItem("crate-servers")).toContain("access-secret");

    await store.bootstrapNativeSessionStore();

    expect(store.getCurrentServer()?.token).toBe("access-secret");
    expect(localStorage.getItem("crate-auth-token")).toBeNull();
    expect(localStorage.getItem("crate-servers")).not.toContain(
      "access-secret",
    );
  });

  it("surfaces secure persistence failures to the login flow", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem("crate-current-server", "server-1");
    secureGet.mockResolvedValue(null);
    secureSet.mockRejectedValue(new Error("keystore unavailable"));
    const store = await import("./server-store");
    await store.bootstrapNativeSessionStore();

    store.setCurrentServerAuthTokens("access-secret", "refresh-secret");

    await expect(store.waitForPendingSecureSessionWrites()).rejects.toThrow(
      "Native session persistence failed",
    );
  });

  it("retries failed secure-session deletion during the next bootstrap", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem("crate-current-server", "server-1");
    secureGet.mockResolvedValue(null);
    secureRemove.mockRejectedValueOnce(new Error("keystore unavailable"));
    const firstStore = await import("./server-store");
    await firstStore.bootstrapNativeSessionStore();

    firstStore.removeServer("server-1");
    await expect(
      firstStore.waitForPendingSecureSessionWrites(),
    ).rejects.toThrow("Native session persistence failed");
    expect(localStorage.getItem("crate-pending-session-removals:v1")).toContain(
      "server-1",
    );

    secureRemove.mockResolvedValue(undefined);
    vi.resetModules();
    const restartedStore = await import("./server-store");
    await restartedStore.bootstrapNativeSessionStore();

    expect(secureRemove).toHaveBeenLastCalledWith("crate.session.server-1");
    expect(
      localStorage.getItem("crate-pending-session-removals:v1"),
    ).toBeNull();
  });

  it("retries pending removals for independent servers concurrently", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Primary",
          url: "https://primary.example.com",
          tokenExpiresAt: null,
        },
        {
          id: "server-2",
          label: "Secondary",
          url: "https://secondary.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem(
      "crate-pending-session-removals:v1",
      JSON.stringify({ "server-1": 1, "server-2": 1 }),
    );
    secureGet.mockResolvedValue(null);
    let resolveFirstRemoval: (() => void) | undefined;
    secureRemove.mockImplementation((key: string) => {
      if (key === "crate.session.server-1") {
        return new Promise<void>((resolve) => {
          resolveFirstRemoval = resolve;
        });
      }
      return Promise.resolve();
    });
    const store = await import("./server-store");

    const bootstrap = store.bootstrapNativeSessionStore();

    await vi.waitFor(() => expect(secureRemove).toHaveBeenCalledTimes(2));
    resolveFirstRemoval!();
    await bootstrap;
    expect(
      localStorage.getItem("crate-pending-session-removals:v1"),
    ).toBeNull();
  });

  it("does not rehydrate a secure session while its removal is pending", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem(
      "crate-pending-session-removals:v1",
      JSON.stringify({ "server-1": 1 }),
    );
    secureRemove.mockRejectedValue(new Error("keystore unavailable"));
    secureGet.mockResolvedValue(
      JSON.stringify({
        token: "logged-out-access",
        refreshToken: "logged-out-refresh",
      }),
    );
    const store = await import("./server-store");

    await expect(store.bootstrapNativeSessionStore()).rejects.toThrow(
      "Native session migration failed",
    );

    expect(store.getServers()[0]).toMatchObject({
      token: null,
      refreshToken: null,
    });
    expect(secureGet).toHaveBeenCalledOnce();
    expect(localStorage.getItem("crate-pending-session-removals:v1")).toContain(
      "server-1",
    );
  });

  it("does not let a failed logout tombstone delete a later login", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem("crate-current-server", "server-1");
    secureGet.mockResolvedValue(null);
    secureRemove.mockRejectedValueOnce(new Error("keystore unavailable"));
    secureSet.mockResolvedValue(undefined);
    const store = await import("./server-store");
    await store.bootstrapNativeSessionStore();

    store.setCurrentServerAuthTokens(null, null, null);
    await expect(store.waitForPendingSecureSessionWrites()).rejects.toThrow(
      "Native session persistence failed",
    );
    expect(localStorage.getItem("crate-pending-session-removals:v1")).toContain(
      "server-1",
    );

    store.setCurrentServerAuthTokens("new-access", "new-refresh", null);
    await store.waitForPendingSecureSessionWrites();

    expect(secureSet).toHaveBeenLastCalledWith(
      "crate.session.server-1",
      JSON.stringify({
        token: "new-access",
        refreshToken: "new-refresh",
        generation: 2,
      }),
    );
    expect(
      localStorage.getItem("crate-pending-session-removals:v1"),
    ).toBeNull();
  });

  it("does not let a stale logout tombstone delete a newer login after a crash", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem(
      "crate-pending-session-removals:v1",
      JSON.stringify({ "server-1": 1 }),
    );
    let secureValue: string | null = JSON.stringify({
      token: "new-access",
      refreshToken: "new-refresh",
      generation: 2,
    });
    secureGet.mockImplementation(async () => secureValue);
    secureRemove.mockImplementation(async () => {
      secureValue = null;
    });
    const store = await import("./server-store");

    await store.bootstrapNativeSessionStore();

    expect(secureRemove).not.toHaveBeenCalled();
    expect(store.getServers()[0]).toMatchObject({
      token: "new-access",
      refreshToken: "new-refresh",
    });
    expect(
      localStorage.getItem("crate-pending-session-removals:v1"),
    ).toBeNull();
  });

  it("does not let a corrupted generation index make logout older than its secure session", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem("crate-current-server", "server-1");
    secureGet.mockResolvedValue(
      JSON.stringify({
        token: "access-secret",
        refreshToken: "refresh-secret",
        generation: 5,
      }),
    );
    secureRemove.mockRejectedValue(new Error("keystore unavailable"));
    const store = await import("./server-store");
    await store.bootstrapNativeSessionStore();
    localStorage.setItem("crate-session-generations:v1", "corrupt");

    store.setCurrentServerAuthTokens(null, null, null);
    await expect(store.waitForPendingSecureSessionWrites()).rejects.toThrow(
      "Native session persistence failed",
    );

    expect(
      JSON.parse(
        localStorage.getItem("crate-pending-session-removals:v1") ?? "{}",
      ),
    ).toEqual({ "server-1": 6 });
  });

  it("still deletes secure credentials when the logout tombstone cannot be persisted", async () => {
    // Throwing here used to leave the session in secure storage and abort the
    // logout. Removing it now is never worse than keeping it: without the
    // tombstone the only loss is the retry after a crash mid-removal.
    const secrets = await import("./server-store-secrets");
    const setItem = vi
      .spyOn(window.localStorage, "setItem")
      .mockImplementation((key) => {
        if (key === "crate-pending-session-removals:v1") {
          throw new Error("storage unavailable");
        }
      });

    expect(() => secrets.removeQueuedSecret("server-1")).not.toThrow();
    await secrets.waitForPendingSecureSessionWrites();
    expect(secureRemove).toHaveBeenCalledWith("crate.session.server-1");
    setItem.mockRestore();
  });

  it("keeps a newer logout tombstone when an older login write completes", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          tokenExpiresAt: null,
        },
      ]),
    );
    localStorage.setItem("crate-current-server", "server-1");
    secureGet.mockResolvedValue(null);
    let resolveLoginWrite: (() => void) | undefined;
    secureSet.mockReturnValue(
      new Promise<void>((resolve) => {
        resolveLoginWrite = resolve;
      }),
    );
    let rejectLogoutRemoval: ((error: Error) => void) | undefined;
    secureRemove.mockReturnValue(
      new Promise<void>((_, reject) => {
        rejectLogoutRemoval = reject;
      }),
    );
    const store = await import("./server-store");
    await store.bootstrapNativeSessionStore();

    store.setCurrentServerAuthTokens("access-secret", "refresh-secret");
    await vi.waitFor(() => expect(secureSet).toHaveBeenCalledOnce());
    store.setCurrentServerAuthTokens(null, null, null);

    resolveLoginWrite!();
    await vi.waitFor(() => expect(secureRemove).toHaveBeenCalledOnce());

    expect(localStorage.getItem("crate-pending-session-removals:v1")).toContain(
      "server-1",
    );

    rejectLogoutRemoval!(new Error("keystore unavailable"));
    await expect(store.waitForPendingSecureSessionWrites()).rejects.toThrow(
      "Native session persistence failed",
    );
    expect(localStorage.getItem("crate-pending-session-removals:v1")).toContain(
      "server-1",
    );
  });

  it("uses the newer secure session instead of stale plaintext during Tauri migration", async () => {
    runtime.isCapacitorRuntime = false;
    runtime.isTauriRuntime = true;
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          token: "stale-access",
          tokenExpiresAt: null,
          refreshToken: "stale-refresh",
        },
      ]),
    );
    secureGet.mockResolvedValue(
      JSON.stringify({
        token: "current-access",
        refreshToken: "current-refresh",
        generation: 5,
      }),
    );
    const store = await import("./server-store");

    await store.bootstrapNativeSessionStore();

    expect(secureSet).not.toHaveBeenCalled();
    expect(store.getServers()[0]).toMatchObject({
      token: "current-access",
      refreshToken: "current-refresh",
    });
    expect(localStorage.getItem("crate-servers")).not.toContain("stale-access");
    expect(localStorage.getItem("crate-servers")).not.toContain(
      "current-access",
    );
  });

  it("fails closed on a corrupt secure session instead of overwriting it with plaintext", async () => {
    const legacy = JSON.stringify([
      {
        id: "server-1",
        label: "Crate",
        url: "https://api.example.com",
        token: "stale-access",
        tokenExpiresAt: null,
        refreshToken: "stale-refresh",
      },
    ]);
    localStorage.setItem("crate-servers", legacy);
    secureGet.mockResolvedValue("{corrupt vault data");
    const store = await import("./server-store");

    await expect(store.bootstrapNativeSessionStore()).rejects.toThrow(
      "Native session migration failed",
    );

    expect(secureSet).not.toHaveBeenCalled();
    expect(localStorage.getItem("crate-servers")).toBe(legacy);
  });

  it("rejects structurally invalid secure session JSON instead of migrating plaintext over it", async () => {
    localStorage.setItem(
      "crate-servers",
      JSON.stringify([
        {
          id: "server-1",
          label: "Crate",
          url: "https://api.example.com",
          token: "stale-access",
          tokenExpiresAt: null,
          refreshToken: null,
        },
      ]),
    );
    secureGet.mockResolvedValue("[]");
    const store = await import("./server-store");

    await expect(store.bootstrapNativeSessionStore()).rejects.toThrow(
      "Native session migration failed",
    );

    expect(secureSet).not.toHaveBeenCalled();
    expect(localStorage.getItem("crate-servers")).toContain("stale-access");
  });

  describe("with localStorage full", () => {
    async function bootstrappedStore() {
      localStorage.setItem(
        "crate-servers",
        JSON.stringify([
          {
            id: "server-1",
            label: "Crate",
            url: "https://api.example.com",
            tokenExpiresAt: null,
          },
        ]),
      );
      localStorage.setItem("crate-current-server", "server-1");
      secureGet.mockResolvedValue(
        JSON.stringify({
          token: "old-access",
          refreshToken: "old-refresh",
          generation: 3,
        }),
      );
      const store = await import("./server-store");
      await store.bootstrapNativeSessionStore();
      vi.spyOn(localStorage, "setItem").mockImplementation(() => {
        throw new DOMException("quota", "QuotaExceededError");
      });
      return store;
    }

    it("still persists a rotated refresh token to secure storage", async () => {
      const store = await bootstrappedStore();

      expect(() =>
        store.setServerAuthTokens(
          "server-1",
          "new-access",
          "new-refresh",
          null,
        ),
      ).not.toThrow();
      await store.waitForPendingSecureSessionWrites();

      expect(secureSet).toHaveBeenCalledWith(
        "crate.session.server-1",
        JSON.stringify({
          token: "new-access",
          refreshToken: "new-refresh",
          generation: 4,
        }),
      );
    });

    it("still removes the secure session on logout", async () => {
      const store = await bootstrappedStore();

      expect(() =>
        store.setServerAuthTokens("server-1", null, null, null),
      ).not.toThrow();
      await store.waitForPendingSecureSessionWrites();

      expect(secureRemove).toHaveBeenCalledWith("crate.session.server-1");
    });
  });

  describe("orphaned secure sessions", () => {
    it("clears crate.session entries when no server registry exists", async () => {
      const store = await import("./server-store");

      await store.bootstrapNativeSessionStore();

      expect(secureClearPrefix).toHaveBeenCalledTimes(1);
      expect(secureClearPrefix).toHaveBeenCalledWith("crate.session.");
    });

    it.each([
      ["an empty registry", "[]"],
      ["a corrupt registry", "{not json"],
    ])("keeps every entry with %s", async (_label, raw) => {
      localStorage.setItem("crate-servers", raw);
      const store = await import("./server-store");

      await store.bootstrapNativeSessionStore();

      expect(secureClearPrefix).not.toHaveBeenCalled();
    });

    it("keeps every entry when servers are registered", async () => {
      localStorage.setItem(
        "crate-servers",
        JSON.stringify([
          {
            id: "server-1",
            label: "Crate",
            url: "https://api.example.com",
            tokenExpiresAt: null,
          },
        ]),
      );
      secureGet.mockResolvedValue(
        JSON.stringify({ token: "a", refreshToken: "r", generation: 1 }),
      );
      const store = await import("./server-store");

      await store.bootstrapNativeSessionStore();

      expect(secureClearPrefix).not.toHaveBeenCalled();
      expect(store.getServerById("server-1")?.refreshToken).toBe("r");
    });

    it("does not try to list by prefix on Tauri", async () => {
      runtime.isCapacitorRuntime = false;
      runtime.isTauriRuntime = true;
      const store = await import("./server-store");

      await store.bootstrapNativeSessionStore();

      expect(secureClearPrefix).not.toHaveBeenCalled();
    });

    it("boots even when the cleanup fails", async () => {
      secureClearPrefix.mockRejectedValue(new Error("keychain locked"));
      const store = await import("./server-store");

      await expect(
        store.bootstrapNativeSessionStore(),
      ).resolves.toBeUndefined();
    });
  });

  describe("corrupt secure session records", () => {
    it.each([
      ["not JSON", "{corrupt vault data"],
      ["not a session", "[]"],
    ])("names the server whose record is %s", async (_label, raw) => {
      localStorage.setItem(
        "crate-servers",
        JSON.stringify([
          { id: "server-ok", label: "Ok", url: "https://ok.example" },
          { id: "server-bad", label: "Bad", url: "https://bad.example" },
        ]),
      );
      secureGet.mockImplementation(async (key: string) =>
        key === "crate.session.server-bad"
          ? raw
          : JSON.stringify({ token: "a", refreshToken: "r", generation: 1 }),
      );
      const store = await import("./server-store");

      const error = await store.bootstrapNativeSessionStore().then(
        () => null,
        (reason: unknown) => reason,
      );

      expect(store.findSecureSessionCorruptError(error)?.serverId).toBe(
        "server-bad",
      );
    });

    it("does not mistake other failures for a corrupt record", async () => {
      localStorage.setItem(
        "crate-servers",
        JSON.stringify([{ id: "s1", label: "S", url: "https://s.example" }]),
      );
      secureGet.mockRejectedValue(new Error("keychain locked"));
      const store = await import("./server-store");

      const error = await store.bootstrapNativeSessionStore().then(
        () => null,
        (reason: unknown) => reason,
      );

      expect(error).not.toBeNull();
      expect(store.findSecureSessionCorruptError(error)).toBeNull();
    });

    it("clears only the damaged server record", async () => {
      const store = await import("./server-store");

      await store.clearCorruptSecureSession("server-bad");

      expect(secureRemove).toHaveBeenCalledTimes(1);
      expect(secureRemove).toHaveBeenCalledWith("crate.session.server-bad");
      expect(secureClearPrefix).not.toHaveBeenCalled();
    });
  });
});
