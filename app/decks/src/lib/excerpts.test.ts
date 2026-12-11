import { describe, expect, it } from "vitest";
import excerpts from "../data/excerpts.json";
import pin from "../data/pin.json";
import sources from "../data/excerpt-sources.json";
import { cutExcerpt } from "./excerpts";

const file = "one\n  two {\n    three\n  }\n\nfour\n";

describe("cutExcerpt", () => {
  it("cuts from one anchor up to the next, without trailing blank lines, dedented", () => {
    expect(cutExcerpt(file, "two {", "four")).toEqual({ start: 2, end: 4, text: "two {\n  three\n}" });
  });

  it("fails loudly when an anchor is gone or twice there", () => {
    expect(() => cutExcerpt(file, "five", "four")).toThrow(/five/);
    expect(() => cutExcerpt(file, "two {", "five")).toThrow(/five/);
    expect(() => cutExcerpt(`${file}two {\n`, "two {", "four")).toThrow(/twice|2 times/);
  });
});

describe("excerpts.json", () => {
  it("holds every listed excerpt, taken at the pinned commit", () => {
    expect(pin.commit).toMatch(/^[0-9a-f]{40}$/);
    expect(excerpts.commit).toBe(pin.commit);
    expect(Object.keys(excerpts.excerpts)).toEqual(sources.map((s) => s.id));
    for (const excerpt of Object.values(excerpts.excerpts)) {
      expect(excerpt.text.length).toBeGreaterThan(40);
      expect(excerpt.end).toBeGreaterThan(excerpt.start);
      expect(excerpt.text.split("\n").length).toBeLessThanOrEqual(30);
    }
  });
});
