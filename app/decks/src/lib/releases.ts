// The Decks release the site offers, read from GitHub when the site is built. A
// release with a package or a checksum missing fails the build: better no deploy
// than wrong links.

export type OS = "linux" | "macos" | "windows" | "unknown";
export type PackageKind = "linux-appimage" | "linux-deb" | "macos-arm64" | "macos-x86_64" | "windows";

export interface Package {
  kind: PackageKind;
  name: string;
  url: string;
  size: number;
  sha256: string;
}

export interface Release {
  tag: string;
  version: string;
  url: string;
  notesUrl: string;
  packages: Package[];
}

interface Asset {
  name: string;
  size: number;
  browser_download_url: string;
}

interface ApiRelease {
  tag_name: string;
  draft: boolean;
  html_url: string;
  published_at: string;
  assets: Asset[];
}

export interface ReleaseFixture {
  releases: unknown[];
  files: Record<string, string>;
}

const KINDS: [PackageKind, string][] = [
  // The architecture is part of the match: a later release may add ARM builds
  ["linux-appimage", "-x86_64.AppImage"],
  ["linux-deb", "-x86_64.deb"],
  ["macos-arm64", "-arm64.dmg"],
  ["macos-x86_64", "-x86_64.dmg"],
  ["windows", "-amd64.msi"],
];

const api = (repo: string) => `https://api.github.com/repos/${repo}/releases?per_page=20`;

async function ok(fetchFn: typeof fetch, url: string, init?: RequestInit): Promise<Response> {
  const response = await fetchFn(url, init);
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return response;
}

export async function fetchRelease(
  fetchFn: typeof fetch,
  { repo = "thecrateapp/crate-decks", tagPrefix = "decks-v", token = "" } = {},
): Promise<Release> {
  const headers: Record<string, string> = { Accept: "application/vnd.github+json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const releases = (await (await ok(fetchFn, api(repo), { headers })).json()) as ApiRelease[];
  const newest = releases
    .filter((r) => !r.draft && r.tag_name.startsWith(tagPrefix))
    .sort((a, b) => Date.parse(b.published_at) - Date.parse(a.published_at))[0];
  if (!newest) throw new Error(`${repo}: no published ${tagPrefix} release`);

  const checksums = new Map<string, string>();
  for (const asset of newest.assets.filter((a) => /^SHA256SUMS.*\.txt$/.test(a.name))) {
    const text = await (await ok(fetchFn, asset.browser_download_url)).text();
    for (const line of text.split("\n")) {
      const match = /^([0-9a-f]{64})\s+\*?(\S+)/.exec(line.trim());
      if (match) checksums.set(match[2]!, match[1]!);
    }
  }

  const packages = KINDS.map(([kind, suffix]): Package => {
    const asset = newest.assets.find((a) => a.name.endsWith(suffix));
    if (!asset) throw new Error(`${newest.tag_name}: no ${kind} package (*${suffix})`);
    const sha256 = checksums.get(asset.name);
    if (!sha256) throw new Error(`${newest.tag_name}: no checksum for ${asset.name}`);
    return { kind, name: asset.name, url: asset.browser_download_url, size: asset.size, sha256 };
  });

  return {
    tag: newest.tag_name,
    version: newest.tag_name.slice(tagPrefix.length),
    url: newest.html_url,
    notesUrl: newest.html_url,
    packages,
  };
}

/** A fetch that answers from a recorded release: dev, tests and CI. */
export function fixtureFetch(fixture: ReleaseFixture): typeof fetch {
  return (async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.startsWith("https://api.github.com/")) return Response.json(fixture.releases);
    const file = fixture.files[url];
    return file === undefined ? new Response("not found", { status: 404 }) : new Response(file);
  }) as typeof fetch;
}

/**
 * The visitor's system, only when a package surely runs on it. An iPad asking
 * for the desktop site looks like a Mac but has a touch screen.
 */
export function detectOS(ua: string, platform = "", touchPoints = 0): OS {
  if (/Android|iPhone|iPad|iPod|CrOS/.test(ua)) return "unknown";
  if (/Windows NT/.test(ua)) return "windows";
  if (/Macintosh/.test(ua)) return touchPoints > 1 ? "unknown" : "macos";
  if (/Linux/.test(ua)) return /aarch64|arm/i.test(`${ua} ${platform}`) ? "unknown" : "linux";
  return "unknown";
}

export function orderPackages(packages: Package[], os: OS): { mine: Package[]; others: Package[] } {
  const isMine = (p: Package) => p.kind === os || p.kind.startsWith(`${os}-`);
  return { mine: packages.filter(isMine), others: packages.filter((p) => !isMine(p)) };
}
