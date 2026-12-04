import { describe, expect, it } from "vitest";
import fixture from "../data/release.fixture.json";
import { detectOS, fetchRelease, fetchReleases, fixtureFetch, orderPackages } from "./releases";

type Fixture = typeof fixture;
const copy = (): Fixture => structuredClone(fixture) as Fixture;
const read = (data: Fixture = copy()) => fetchRelease(fixtureFetch(data));
const decks = (data: Fixture) => data.releases.find((r) => r.tag_name === "decks-v1.0.0-beta")!;

describe("fetchRelease", () => {
  it("maps the release to five packages with their sizes and checksums", async () => {
    const release = await read();
    expect(release.tag).toBe("decks-v1.0.0-beta");
    expect(release.version).toBe("1.0.0-beta");
    expect(release.url).toBe("https://github.com/thecrateapp/crate-decks/releases/tag/decks-v1.0.0-beta");
    expect(release.packages.map((p) => p.kind)).toEqual([
      "linux-appimage",
      "linux-deb",
      "macos-arm64",
      "macos-x86_64",
      "windows",
    ]);
    for (const p of release.packages) {
      expect(p.url).toContain(`/decks-v1.0.0-beta/${p.name}`);
      expect(p.size).toBeGreaterThan(1_000_000);
      expect(p.sha256).toMatch(/^[0-9a-f]{64}$/);
    }
    expect(release.packages[0]!.sha256).toMatch(/^4cac4ab7/);
  });

  it("skips drafts and other tags, and takes a prerelease", async () => {
    const data = copy();
    data.releases.unshift({ ...structuredClone(decks(data)), tag_name: "decks-v9.0.0", draft: true, published_at: "2099-01-01T00:00:00Z" });
    expect((await read(data)).tag).toBe("decks-v1.0.0-beta");
  });

  it("takes the newest published Decks release", async () => {
    const data = copy();
    const newer = structuredClone(decks(data));
    newer.tag_name = "decks-v1.0.1";
    newer.published_at = "2099-01-01T00:00:00Z";
    data.releases.push(newer);
    expect((await read(data)).tag).toBe("decks-v1.0.1");
  });

  it("fails without a Decks release", async () => {
    const data = copy();
    data.releases = data.releases.filter((r) => !r.tag_name.startsWith("decks-v"));
    await expect(read(data)).rejects.toThrow(/no published decks-v release/);
  });

  it("names the missing package", async () => {
    const data = copy();
    const release = decks(data);
    release.assets = release.assets.filter((a) => !a.name.endsWith(".msi"));
    await expect(read(data)).rejects.toThrow(/windows/);
  });

  it("names the package without a checksum", async () => {
    const data = copy();
    const release = decks(data);
    release.assets = release.assets.filter((a) => a.name !== "SHA256SUMS-windows.txt");
    await expect(read(data)).rejects.toThrow(/checksum.*\.msi/);
  });

  it("takes the x86_64 package when a release also ships ARM ones", async () => {
    const data = copy();
    const release = decks(data);
    for (const name of ["crate-decks-1.0.0-beta-aarch64.AppImage", "crate-decks-1.0.0-beta-arm64.deb", "crate-decks-1.0.0-beta-arm64.msi"]) {
      release.assets.unshift({ name, size: 2_000_000, browser_download_url: `https://example.invalid/${name}` });
    }
    expect((await read(data)).packages.map((p) => p.name)).toEqual([
      "crate-decks-1.0.0-beta-x86_64.AppImage",
      "crate-decks-1.0.0-beta-x86_64.deb",
      "crate-decks-1.0.0-beta-arm64.dmg",
      "crate-decks-1.0.0-beta-x86_64.dmg",
      "crate-decks-1.0.0-beta-amd64.msi",
    ]);
  });

  it("fails when GitHub fails", async () => {
    const failing = async () => new Response("rate limited", { status: 403 });
    await expect(fetchRelease(failing as typeof fetch)).rejects.toThrow(/403/);
  });
});

describe("detectOS", () => {
  const mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15";
  it.each([
    ["windows", "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0", "Win32", 0],
    ["macos", mac, "MacIntel", 0],
    ["macos", "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.6; rv:140.0) Gecko/20100101 Firefox/140.0", "MacIntel", 0],
    ["linux", "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0", "Linux x86_64", 0],
    ["unknown", mac, "MacIntel", 5],
    ["unknown", "Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) Mobile/15E148", "iPad", 5],
    ["unknown", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) Mobile/15E148", "iPhone", 5],
    ["unknown", "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) Chrome/126.0 Safari/537.36", "Linux x86_64", 0],
    ["unknown", "Mozilla/5.0 (X11; Linux aarch64) Chrome/126.0 Safari/537.36", "Linux aarch64", 0],
    ["unknown", "Mozilla/5.0 (Linux; Android 14; Pixel 8) Chrome/126.0 Mobile Safari/537.36", "Linux armv81", 5],
  ] as const)("says %s", (os, ua, platform, touchPoints) => {
    expect(detectOS(ua, platform, touchPoints)).toBe(os);
  });
});

describe("orderPackages", () => {
  it("puts the visitor's packages first", async () => {
    const { packages } = await read();
    const kinds = (os: Parameters<typeof orderPackages>[1]) => {
      const { mine, others } = orderPackages(packages, os);
      return [mine.map((p) => p.kind), others.length];
    };
    expect(kinds("linux")).toEqual([["linux-appimage", "linux-deb"], 3]);
    expect(kinds("macos")).toEqual([["macos-arm64", "macos-x86_64"], 3]);
    expect(kinds("windows")).toEqual([["windows"], 4]);
    expect(kinds("unknown")).toEqual([[], 5]);
  });
});

describe("fetchReleases", () => {
  it("lists every Decks release, newest first, without drafts or other tags", async () => {
    const data = copy();
    const older = structuredClone(decks(data));
    Object.assign(older, { tag_name: "decks-v0.9.0", published_at: "2020-01-01T00:00:00Z", body: null });
    const draft = structuredClone(decks(data));
    Object.assign(draft, { tag_name: "decks-v9.0.0", draft: true });
    data.releases.unshift(older, draft);
    const releases = await fetchReleases(fixtureFetch(data));
    expect(releases.map((r) => r.tag)).toEqual(["decks-v1.0.0-beta", "decks-v0.9.0"]);
    expect(releases[0]).toMatchObject({ version: "1.0.0-beta", prerelease: true, date: "2026-12-03T18:34:03Z" });
    expect(releases[0]!.notes).toContain("## Downloads");
    expect(releases[1]!.notes).toBe("");
  });
});
