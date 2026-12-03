import type { ProxyOptions } from "vite";

const LOOPBACK_HOST =
  /^(localhost|.+\.localhost|127(?:\.\d{1,3}){3}|::1|0\.0\.0\.0)$/i;

/**
 * True when the proxy target is the local development API: a loopback host,
 * host.docker.internal, or a single-label Docker Compose service name such as
 * `api`. Those APIs allow the Vite origins through CRATE_CORS_EXTRA_ORIGINS in
 * docker-compose.dev.yaml. Unparseable targets count as remote.
 */
export function isLocalApiTarget(target: string): boolean {
  let hostname: string;
  try {
    hostname = new URL(target).hostname.replace(/^\[|\]$/g, "");
  } catch {
    return false;
  }
  return (
    LOOPBACK_HOST.test(hostname) ||
    hostname === "host.docker.internal" ||
    /^[a-z0-9-]+$/i.test(hostname)
  );
}

/**
 * Keep upstream auth cookies usable from the local Vite origin. When API_URL
 * points at a hosted API, its cookies are scoped to that production domain;
 * browsers reject them on localhost/127.0.0.1 unless the dev proxy strips the
 * Domain attribute. The upstream Secure and HttpOnly flags are preserved.
 *
 * The browser Origin is forwarded to a local API so its CookieCsrfMiddleware
 * enforces the same-origin rules it applies in production. A hosted API does
 * not list http://localhost:5173 as an allowed origin and would reject every
 * cookie-authenticated write, so the Origin is stripped for remote targets;
 * the API then falls back to Sec-Fetch-Site, which the browser reports as
 * same-origin for requests to the Vite server.
 */
export function createApiProxyOptions(target: string): ProxyOptions {
  const options: ProxyOptions = {
    target,
    changeOrigin: true,
    secure: false,
    cookieDomainRewrite: "",
  };
  if (!isLocalApiTarget(target)) {
    options.configure = (proxy) => {
      proxy.on("proxyReq", (request) => request.removeHeader("origin"));
    };
  }
  return options;
}
