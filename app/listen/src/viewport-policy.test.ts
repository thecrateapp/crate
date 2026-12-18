import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const html = readFileSync(resolve(process.cwd(), "index.html"), "utf8");

function viewportContent(): string {
  const match = html.match(/<meta\s+name="viewport"\s+content="([^"]*)"/);
  if (!match) throw new Error("index.html has no viewport meta tag");
  return match[1] ?? "";
}

describe("viewport policy", () => {
  it("lets users pinch-zoom", () => {
    const content = viewportContent();
    expect(content).not.toMatch(/user-scalable\s*=\s*no/);
    expect(content).not.toMatch(/maximum-scale/);
    expect(content).toContain("viewport-fit=cover");
  });

  it("keeps form controls at 16px so iOS does not auto-zoom on focus", () => {
    expect(html).toMatch(
      /@supports \(-webkit-touch-callout: none\)\s*\{\s*input, textarea, select \{ font-size: 16px !important; \}/,
    );
  });
});
