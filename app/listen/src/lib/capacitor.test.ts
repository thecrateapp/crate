import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@capacitor/core", () => ({
  Capacitor: {
    isNativePlatform: () => true,
    getPlatform: () => "android",
  },
}));

const { getAppInfo } = vi.hoisted(() => ({
  getAppInfo: vi.fn(async () => ({ id: "app.cratemusic.crate" })),
}));

vi.mock("@capacitor/app", () => ({
  App: {
    addListener: vi.fn(),
    getLaunchUrl: vi.fn(async () => null),
    exitApp: vi.fn(),
    getInfo: getAppInfo,
  },
}));

vi.mock("@capacitor/network", () => ({
  Network: {
    addListener: vi.fn(),
    getStatus: vi.fn(async () => ({ connected: true })),
  },
}));

vi.mock("@capacitor/status-bar", () => ({
  StatusBar: {
    setStyle: vi.fn(async () => {}),
    setOverlaysWebView: vi.fn(async () => {}),
    setBackgroundColor: vi.fn(async () => {}),
  },
  Style: { Dark: "DARK" },
}));

vi.mock("@capacitor/browser", () => ({
  Browser: {
    close: vi.fn(async () => {}),
  },
}));

const {
  apiMock,
  getSecureSessionValue,
  removeSecureSessionValue,
  setAuthTokens,
  setAuthTokensForServer,
  setSecureSessionValue,
  waitForPendingSecureSessionWrites,
} = vi.hoisted(() => ({
  apiMock: vi.fn(),
  getSecureSessionValue: vi.fn(),
  removeSecureSessionValue: vi.fn(),
  setAuthTokens: vi.fn(),
  setAuthTokensForServer: vi.fn(() => true),
  setSecureSessionValue: vi.fn(),
  waitForPendingSecureSessionWrites: vi.fn(),
}));
vi.mock("@/lib/api", () => ({
  api: apiMock,
  apiForServer: apiMock,
  setAuthTokens,
  setAuthTokensForServer,
}));
vi.mock("@/lib/native-secure-session", () => ({
  getSecureSessionValue,
  removeSecureSessionValue,
  setSecureSessionValue,
}));
vi.mock("@/lib/server-store", () => ({
  SERVER_STORE_EVENT: "crate-server-store-change",
  waitForPendingSecureSessionWrites,
  getCurrentServerId: () => "server-a",
  getServers: () => [{ id: "server-a" }],
  setCurrentServerId: () => {},
}));

import {
  beginNativeOAuth,
  consumeOAuthCallbackUrl,
  consumePendingOAuthNext,
  getOAuthCallbackPayload,
} from "@/lib/capacitor";

describe("capacitor OAuth callback helpers", () => {
  beforeEach(() => {
    vi.unstubAllEnvs();
    localStorage.clear();
    apiMock.mockReset();
    getSecureSessionValue.mockReset();
    removeSecureSessionValue.mockReset();
    setAuthTokens.mockReset();
    setAuthTokensForServer.mockReset().mockReturnValue(true);
    setSecureSessionValue.mockReset();
    waitForPendingSecureSessionWrites.mockReset();
    waitForPendingSecureSessionWrites.mockResolvedValue(undefined);
    getAppInfo.mockReset().mockResolvedValue({ id: "app.cratemusic.crate" });
  });

  it("rejects desktop token callbacks without an expected state", async () => {
    const result = await consumeOAuthCallbackUrl(
      "cratemusic://oauth/callback?token=abc123&next=%2Fmixes",
    );

    expect(result).toEqual({ handled: false, next: "/" });
    expect(setAuthTokens).not.toHaveBeenCalled();
  });

  it("rejects arbitrary HTTPS callback hosts", async () => {
    const result = await consumeOAuthCallbackUrl(
      "https://listen.lespedants.org/auth/callback?token=abc123&next=%2Fmixes",
    );

    expect(result).toEqual({ handled: false, next: "/" });
    expect(setAuthTokens).not.toHaveBeenCalled();
  });

  it("ignores unrelated URLs", async () => {
    const result = await consumeOAuthCallbackUrl("https://example.com/login");

    expect(result).toEqual({ handled: false, next: "/" });
    expect(setAuthTokens).not.toHaveBeenCalled();
    expect(consumePendingOAuthNext()).toBeNull();
  });

  it("starts native OAuth with an app-owned PKCE binding", async () => {
    apiMock.mockResolvedValue({
      provider: "google",
      login_url: "https://accounts.example/authorize",
    });
    setSecureSessionValue.mockResolvedValue(undefined);

    const result = await beginNativeOAuth("google", "/stats");

    expect(result).toBe("https://accounts.example/authorize");
    expect(apiMock).toHaveBeenCalledWith(
      "server-a",
      "/api/auth/oauth/google/start",
      "POST",
      expect.objectContaining({
        return_to: "cratemusic://oauth/callback",
        native_code_challenge: expect.stringMatching(/^[A-Za-z0-9_-]{43}$/),
        native_state: expect.stringMatching(/^[A-Za-z0-9_-]{16,}$/),
      }),
    );
    expect(setSecureSessionValue).toHaveBeenCalledWith(
      expect.stringMatching(/^crate\.oauth\./),
      expect.stringContaining('"next":"/stats"'),
    );
  });

  it("uses an isolated OAuth callback scheme for debug builds", async () => {
    vi.stubEnv("VITE_CRATE_OAUTH_SCHEME", "cratemusic-dbg");
    apiMock.mockResolvedValue({
      provider: "google",
      login_url: "https://accounts.example/authorize",
    });
    setSecureSessionValue.mockResolvedValue(undefined);

    await beginNativeOAuth("google", "/stats");

    expect(apiMock).toHaveBeenCalledWith(
      "server-a",
      "/api/auth/oauth/google/start",
      "POST",
      expect.objectContaining({
        return_to: "cratemusic-dbg://oauth/callback",
      }),
    );

    getSecureSessionValue.mockResolvedValue(
      JSON.stringify({
        verifier: "v".repeat(43),
        next: "/stats",
        createdAt: Date.now(),
        serverId: "server-a",
      }),
    );
    apiMock.mockResolvedValue({ token: "access-token" });
    removeSecureSessionValue.mockResolvedValue(undefined);

    await expect(
      consumeOAuthCallbackUrl(
        `cratemusic-dbg://oauth/callback?code=one-time-code-token&state=${"s".repeat(
          43,
        )}`,
      ),
    ).resolves.toEqual({ handled: true, next: "/stats" });
    expect(
      await consumeOAuthCallbackUrl(
        `cratemusic://oauth/callback?code=one-time-code-token&state=${"s".repeat(
          43,
        )}`,
      ),
    ).toEqual({ handled: false, next: "/" });
  });

  it("derives the debug callback scheme from a debug install", async () => {
    // A release-mode bundle (VITE_CRATE_OAUTH_SCHEME unset or "cratemusic")
    // synced into the debug APK still signs in through the debug app.
    vi.stubEnv("VITE_CRATE_OAUTH_SCHEME", "cratemusic");
    getAppInfo.mockResolvedValue({ id: "app.cratemusic.crate.debug" });
    apiMock.mockResolvedValue({
      provider: "google",
      login_url: "https://accounts.example/authorize",
    });
    setSecureSessionValue.mockResolvedValue(undefined);

    await beginNativeOAuth("google", "/stats");

    expect(apiMock).toHaveBeenCalledWith(
      "server-a",
      "/api/auth/oauth/google/start",
      "POST",
      expect.objectContaining({
        return_to: "cratemusic-dbg://oauth/callback",
      }),
    );
    expect(
      await consumeOAuthCallbackUrl(
        `cratemusic://oauth/callback?code=one-time-code-token&state=${"s".repeat(
          43,
        )}`,
      ),
    ).toEqual({ handled: false, next: "/" });
  });

  it("keeps the configured scheme when the app id cannot be read", async () => {
    getAppInfo.mockRejectedValue(new Error("App plugin unavailable"));
    apiMock.mockResolvedValue({
      provider: "google",
      login_url: "https://accounts.example/authorize",
    });
    setSecureSessionValue.mockResolvedValue(undefined);

    await beginNativeOAuth("google", "/stats");

    expect(apiMock).toHaveBeenCalledWith(
      "server-a",
      "/api/auth/oauth/google/start",
      "POST",
      expect.objectContaining({
        return_to: "cratemusic://oauth/callback",
      }),
    );
  });

  it("exchanges a one-time callback code and always deletes its verifier", async () => {
    getSecureSessionValue.mockResolvedValue(
      JSON.stringify({
        verifier: "v".repeat(43),
        next: "/stats",
        createdAt: Date.now(),
        serverId: "server-a",
      }),
    );
    apiMock.mockResolvedValue({
      token: "access-token",
      refresh_token: "refresh-token",
      access_expires_at: "2030-01-01T00:00:00Z",
    });
    removeSecureSessionValue.mockResolvedValue(undefined);

    const result = await consumeOAuthCallbackUrl(
      `cratemusic://oauth/callback?code=one-time-code-token&state=${"s".repeat(
        43,
      )}`,
    );

    expect(result).toEqual({ handled: true, next: "/stats" });
    expect(apiMock).toHaveBeenCalledWith(
      "server-a",
      "/api/auth/native/exchange",
      "POST",
      {
        code: "one-time-code-token",
        code_verifier: "v".repeat(43),
        state: "s".repeat(43),
      },
    );
    expect(setAuthTokensForServer).toHaveBeenCalledWith(
      "server-a",
      "access-token",
      "refresh-token",
      "2030-01-01T00:00:00Z",
    );
    expect(waitForPendingSecureSessionWrites).toHaveBeenCalledOnce();
    expect(removeSecureSessionValue).toHaveBeenCalledWith(
      `crate.oauth.${"s".repeat(43)}`,
    );
  });

  it("releases the active callback when pending-record cleanup fails", async () => {
    const state = "s".repeat(43);
    const callbackUrl = `cratemusic://oauth/callback?code=one-time-code-token&state=${state}`;
    const pendingKey = "crate.oauth.pending-callback";
    const record = JSON.stringify({
      verifier: "v".repeat(43),
      next: "/stats",
      createdAt: Date.now(),
      serverId: "server-a",
    });
    let pendingReads = 0;
    getSecureSessionValue.mockImplementation(async (key: string) => {
      if (key === pendingKey) {
        pendingReads += 1;
        if (pendingReads === 2) {
          throw new Error("keychain cleanup unavailable");
        }
        return null;
      }
      return record;
    });
    setSecureSessionValue.mockResolvedValue(undefined);
    removeSecureSessionValue.mockResolvedValue(undefined);
    apiMock.mockResolvedValue({ token: "access-token" });

    await expect(consumeOAuthCallbackUrl(callbackUrl)).resolves.toEqual({
      handled: true,
      next: "/stats",
    });
    await expect(consumeOAuthCallbackUrl(callbackUrl)).resolves.toEqual({
      handled: true,
      next: "/stats",
    });
    expect(apiMock).toHaveBeenCalledTimes(2);
  });

  it("keeps the verifier when native code exchange fails transiently", async () => {
    getSecureSessionValue.mockResolvedValue(
      JSON.stringify({
        verifier: "v".repeat(43),
        next: "/",
        createdAt: Date.now(),
        serverId: "server-a",
      }),
    );
    apiMock.mockRejectedValue(new Error("exchange failed"));
    removeSecureSessionValue.mockResolvedValue(undefined);

    const result = await consumeOAuthCallbackUrl(
      `cratemusic://oauth/callback?code=one-time-code-token&state=${"s".repeat(
        43,
      )}`,
    );

    expect(result).toEqual({ handled: false, next: "/", retryable: true });
    expect(removeSecureSessionValue).not.toHaveBeenCalled();
  });

  it("keeps the callback retryable when the exchanged session cannot be persisted", async () => {
    getSecureSessionValue.mockResolvedValue(
      JSON.stringify({
        verifier: "v".repeat(43),
        next: "/stats",
        createdAt: Date.now(),
        serverId: "server-a",
      }),
    );
    apiMock.mockResolvedValue({
      token: "access-token",
      refresh_token: "refresh-token",
    });
    waitForPendingSecureSessionWrites.mockRejectedValue(
      new Error("keystore unavailable"),
    );
    removeSecureSessionValue.mockResolvedValue(undefined);

    const result = await consumeOAuthCallbackUrl(
      `cratemusic://oauth/callback?code=one-time-code-token&state=${"s".repeat(
        43,
      )}`,
    );

    expect(result).toEqual({ handled: false, next: "/", retryable: true });
    expect(setAuthTokensForServer).toHaveBeenLastCalledWith(
      "server-a",
      null,
      null,
      null,
    );
    expect(removeSecureSessionValue).not.toHaveBeenCalled();
  });

  it("parses token and next from plain search params too", () => {
    expect(getOAuthCallbackPayload("?token=abc123&next=%2Fstats")).toEqual({
      token: "abc123",
      refreshToken: null,
      accessExpiresAt: null,
      next: "/stats",
    });
  });
});
