/** Dev-server response adaptation only. Never shipped in the Listen runtime. */
export function loopbackProxyCookies(
  cookies: string[] | undefined,
  host: string | undefined,
  secure: boolean,
): string[] | undefined {
  if (
    !cookies ||
    !/^(localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$/i.test(host ?? "")
  )
    return cookies;
  return cookies.map((cookie) => {
    const hostOnly = cookie.replace(/;\s*Domain=[^;]*/gi, "");
    if (secure) return hostOnly;
    return hostOnly
      .replace(/;\s*Secure(?=;|$)/gi, "")
      .replace(/;\s*SameSite=None(?=;|$)/gi, "; SameSite=Lax");
  });
}

const LOOPBACK_HOST =
  /^(localhost|.+\.localhost|127(?:\.\d{1,3}){3}|::1|0\.0\.0\.0)$/i;

/**
 * True when the proxy target is the local development API: a loopback host,
 * host.docker.internal, or a single-label Docker Compose service name. Keep in
 * step with `isLocalApiTarget` in app/ui/dev-proxy.ts. Local APIs allow the
 * Vite origins (CRATE_CORS_EXTRA_ORIGINS in docker-compose.dev.yaml), so the
 * browser Origin is forwarded to them; a hosted API would reject it.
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

/** Strip the local dev Origin before a request reaches a hosted API. */
export function withoutBrowserOrigin(request: {
  removeHeader(name: string): void;
}): void {
  request.removeHeader("origin");
}
