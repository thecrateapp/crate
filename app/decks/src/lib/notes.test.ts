import { describe, expect, it } from "vitest";
import { renderNotes } from "./notes";

describe("renderNotes", () => {
  it("drops the title and puts every heading under the page's own", () => {
    const html = renderNotes("# Decks 1.0.0\n\nHello.\n\n## Downloads\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", "decks-v1.0.0");
    expect(html).not.toContain("Decks 1.0.0</h");
    expect(html).toContain("<h3>Downloads</h3>");
    expect(html).toContain("<table>");
  });

  it("points a link into the repository at the release's tag", () => {
    const html = renderNotes("[Gatekeeper](macos-gatekeeper.md) and [Crate](https://cratemusic.app)", "decks-v1.0.0");
    expect(html).toContain('href="https://github.com/thecrateapp/crate-decks/blob/decks-v1.0.0/docs/releases/macos-gatekeeper.md"');
    expect(html).toContain('href="https://cratemusic.app"');
  });

  it("shows raw HTML as text", () => {
    expect(renderNotes('<img src=x onerror="alert(1)">', "decks-v1")).not.toContain("<img");
  });

  it("is empty for a release without notes", () => {
    expect(renderNotes("", "decks-v1")).toBe("");
  });
});
