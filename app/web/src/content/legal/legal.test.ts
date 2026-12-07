import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const dir = dirname(fileURLToPath(import.meta.url));
const pages = readdirSync(dir).filter((name) => name.endsWith(".md"));

function frontmatter(source: string): Record<string, string> {
  const match = /^---\n([\s\S]*?)\n---\n/.exec(source);
  if (!match) return {};
  return Object.fromEntries(
    match[1].split("\n").map((line) => {
      const at = line.indexOf(":");
      return [
        line.slice(0, at).trim(),
        line
          .slice(at + 1)
          .trim()
          .replace(/^"|"$/g, ""),
      ];
    }),
  );
}

describe("legal pages", () => {
  it("ships the privacy policy and the support page", () => {
    expect(pages.sort()).toEqual(["privacy.md", "support.md"]);
  });

  it.each(pages)("%s has valid frontmatter", (name) => {
    const data = frontmatter(readFileSync(join(dir, name), "utf8"));
    expect(data.title?.length).toBeGreaterThan(0);
    expect(data.title.length).toBeLessThanOrEqual(90);
    expect(data.description?.length).toBeLessThanOrEqual(160);
    expect(Number.isNaN(Date.parse(data.updated))).toBe(false);
  });

  it.each(pages)("%s names no private instance of the maintainer", (name) => {
    const body = readFileSync(join(dir, name), "utf8");
    expect(body).not.toMatch(/lespedants/i);
  });

  it.each(pages)(
    "%s names a contact address and no streaming brands",
    (name) => {
      const body = readFileSync(join(dir, name), "utf8");
      expect(body).toMatch(/@cratemusic\.app/);
      expect(body).not.toMatch(
        /spotify|apple music|tidal|deezer|youtube music/i,
      );
    },
  );
});
