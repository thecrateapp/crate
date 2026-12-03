import { describe, expect, it } from "vitest";
import { createServer as createHttpServer } from "node:http";
import { createServer as createViteServer } from "vite";
import type { ProxyOptions } from "vite";
import { createApiProxyOptions, isLocalApiTarget } from "../../dev-proxy";

async function startOriginEchoServer() {
  const received: { origin?: string | undefined } = { origin: "unset" };
  const server = createHttpServer((request, response) => {
    received.origin = request.headers.origin;
    response.end("ok");
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("Test API did not bind to a TCP port");
  }
  return {
    url: `http://127.0.0.1:${address.port}`,
    received,
    close: () =>
      new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      ),
  };
}

async function postThroughProxy(
  options: ProxyOptions,
  upstream: { received: { origin?: string | undefined } },
) {
  const vite = await createViteServer({
    configFile: false,
    appType: "custom",
    logLevel: "silent",
    server: { host: "127.0.0.1", port: 0, proxy: { "/api": options } },
  });
  try {
    await vite.listen();
    const viteAddress = vite.httpServer?.address();
    if (!viteAddress || typeof viteAddress === "string") {
      throw new Error("Test Vite server did not bind to a TCP port");
    }
    const response = await fetch(
      `http://127.0.0.1:${viteAddress.port}/api/auth/logout`,
      { method: "POST", headers: { Origin: "http://localhost:5173" } },
    );
    expect(response.status).toBe(200);
  } finally {
    await vite.close();
  }
  return upstream.received.origin;
}

describe("Admin development API proxy", () => {
  it("strips upstream cookie domains so local login sessions persist", () => {
    expect(createApiProxyOptions("https://api.lespedants.org")).toMatchObject({
      target: "https://api.lespedants.org",
      changeOrigin: true,
      secure: false,
      cookieDomainRewrite: "",
    });
  });

  it.each([
    ["http://localhost:8585", true],
    ["http://127.0.0.1:8585", true],
    ["http://[::1]:8585", true],
    ["http://api:8585", true],
    ["http://crate-api:8585", true],
    ["http://host.docker.internal:8585", true],
    ["https://api.lespedants.org", false],
    ["http://192.168.1.20:8585", false],
    ["https://localhost.attacker.test", false],
    ["not a url", false],
  ])("classifies %s as a local API target: %s", (target, local) => {
    expect(isLocalApiTarget(target)).toBe(local);
  });

  it("forwards the local dev Origin to a local API for same-origin checks", async () => {
    const upstream = await startOriginEchoServer();
    try {
      const receivedOrigin = await postThroughProxy(
        createApiProxyOptions(upstream.url),
        upstream,
      );
      expect(receivedOrigin).toBe("http://localhost:5173");
    } finally {
      await upstream.close();
    }
  });

  it("strips the local dev Origin before it reaches a hosted API", async () => {
    const hosted = createApiProxyOptions("https://api.lespedants.org");
    expect(hosted.configure).toBeTypeOf("function");
    const upstream = await startOriginEchoServer();
    try {
      // Keep the hosted target's request handling but deliver it locally.
      const receivedOrigin = await postThroughProxy(
        { ...hosted, target: upstream.url },
        upstream,
      );
      expect(receivedOrigin).toBeUndefined();
    } finally {
      await upstream.close();
    }
  });

  it("rewrites a hosted session cookie to a host-only local cookie", async () => {
    const upstream = createHttpServer((_request, response) => {
      response.setHeader(
        "Set-Cookie",
        "crate_session=local-test; Domain=.lespedants.org; Path=/; Secure; HttpOnly; SameSite=None",
      );
      response.end("ok");
    });
    await new Promise<void>((resolve) =>
      upstream.listen(0, "127.0.0.1", resolve),
    );

    const upstreamAddress = upstream.address();
    if (!upstreamAddress || typeof upstreamAddress === "string") {
      throw new Error("Test API did not bind to a TCP port");
    }

    const vite = await createViteServer({
      configFile: false,
      appType: "custom",
      logLevel: "silent",
      server: {
        host: "127.0.0.1",
        port: 0,
        proxy: {
          "/api": createApiProxyOptions(
            `http://127.0.0.1:${upstreamAddress.port}`,
          ),
        },
      },
    });

    try {
      await vite.listen();
      const viteAddress = vite.httpServer?.address();
      if (!viteAddress || typeof viteAddress === "string") {
        throw new Error("Test Vite server did not bind to a TCP port");
      }

      const response = await fetch(
        `http://127.0.0.1:${viteAddress.port}/api/auth/login`,
      );
      const cookie = response.headers.get("set-cookie") ?? "";

      expect(response.status).toBe(200);
      expect(cookie).toContain("crate_session=local-test");
      expect(cookie).not.toContain("Domain=");
      expect(cookie).toContain("Secure");
      expect(cookie).toContain("HttpOnly");
      expect(cookie).toContain("SameSite=None");
    } finally {
      await vite.close();
      await new Promise<void>((resolve, reject) =>
        upstream.close((error) => (error ? reject(error) : resolve())),
      );
    }
  });
});
