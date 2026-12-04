// @vitest-environment node
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { NAV_LINKS } from "../data/nav";

const read = (path: string) => readFileSync(path, "utf8");

describe("the site's own brand", () => {
  it("serves Decks' icons, which the sync of Crate's assets leaves alone", () => {
    execFileSync("node", ["scripts/sync-web-assets.mjs"]);
    for (const name of ["logo.svg", "favicon.svg"]) {
      const icon = read(`public/icons/${name}`);
      // the outlined lower half of the Decks mark
      expect(icon).toContain('fill-rule="evenodd"');
      expect(icon).not.toBe(read("../web/public/icons/logo.svg"));
    }
    expect(read("public/icons/favicon.svg")).not.toBe(
      read("public/icons/logo.svg"),
    );
    for (const [name, size] of [
      ["favicon-32", 32],
      ["icon-192", 192],
      ["icon-512", 512],
    ] as const) {
      expect(readFileSync(`public/icons/${name}.png`).readUInt32BE(16)).toBe(
        size,
      );
    }
  });

  it("builds its image with those icons, not Crate's", () => {
    expect(read("Dockerfile")).not.toContain("app/web/public/icons");
    expect(read("Dockerfile.dockerignore")).not.toContain(
      "app/decks/public/icons",
    );
  });

  it("links Crate from the bar", () => {
    expect(NAV_LINKS).toContainEqual({
      href: "https://cratemusic.app",
      label: "Crate",
    });
  });
});
