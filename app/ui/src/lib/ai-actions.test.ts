import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { AI_ACTION_PERMISSIONS } from "@/hooks/use-llm";
import { featureSends } from "@/lib/ai-models";
import {
  AI_ACTION_KIND,
  AI_ACTION_KIND_AHEAD_OF_BACKEND,
  AI_IDLE_ORB,
  AI_KIND_ORB,
  aiActionKind,
  aiOrbLook,
  type AiActionKind,
} from "./ai-actions";

const registry = readFileSync(
  resolve(process.cwd(), "../crate/ai/actions.py"),
  "utf8",
);
const backendIds = [...registry.matchAll(/_action\(\s*"([^"]+)"/g)].map(
  (match) => match[1] as string,
);

// The library's own non-work states: nothing happening, a usage limit that
// resets, and a retry after an error. A running action never shows them.
const NON_WORK_STATES = new Set(["idle", "waiting", "retrying"]);

describe("AI action orb map", () => {
  it("reads the backend registry", () => {
    expect(backendIds.length).toBeGreaterThanOrEqual(17);
  });

  it("maps every registered action id to a kind", () => {
    for (const id of backendIds) expect(aiActionKind(id), id).toBeDefined();
  });

  it("holds ids beyond the backend only while they are listed as ahead of it", () => {
    const extra = Object.keys(AI_ACTION_KIND).filter(
      (id) => !backendIds.includes(id),
    );
    for (const id of extra)
      expect(AI_ACTION_KIND_AHEAD_OF_BACKEND, id).toContain(id);
    for (const id of AI_ACTION_KIND_AHEAD_OF_BACKEND)
      expect(AI_ACTION_KIND[id], id).toBeDefined();
  });

  it("gates every registered id on a permission and describes what it sends", () => {
    for (const id of backendIds) {
      expect(AI_ACTION_PERMISSIONS[id], id).toBeTruthy();
      expect(
        featureSends({ id, description: "fallback" } as never),
        id,
      ).not.toBe("fallback");
    }
  });

  it("gives every kind one distinct state and variant that is real work", () => {
    const kinds = Object.keys(AI_KIND_ORB) as AiActionKind[];
    const looks = kinds.map((kind) => {
      const look = aiOrbLook(kind);
      expect(NON_WORK_STATES.has(look.state ?? "idle"), kind).toBe(false);
      return `${look.state}/${look.variant}`;
    });
    expect(new Set(looks).size).toBe(kinds.length);
  });

  it("keeps one idle orb for every control, apart from every running look", () => {
    expect(AI_IDLE_ORB).toEqual({ state: "idle", variant: "blink" });
    for (const kind of Object.keys(AI_KIND_ORB) as AiActionKind[])
      expect(aiOrbLook(kind).state, kind).not.toBe("idle");
  });

  it("uses only kinds that exist", () => {
    for (const kind of Object.values(AI_ACTION_KIND))
      expect(AI_KIND_ORB[kind]).toBeDefined();
  });

  it("gives scene and label refinement the entity-refinement kind", () => {
    expect(backendIds).toContain("scenes.refine");
    expect(backendIds).toContain("labels.refine");
    expect(aiActionKind("scenes.refine")).toBe("entity-refinement");
    expect(aiActionKind("labels.refine")).toBe("entity-refinement");
    expect(aiOrbLook("entity-refinement")).toEqual({
      state: "compacting",
      variant: "squeeze",
    });
  });
});
