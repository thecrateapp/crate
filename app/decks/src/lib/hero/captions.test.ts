import { describe, expect, it } from "vitest";
import { captionAt } from "./captions";

const plan = { startS: 20, endS: 30, entryS: 20, bassHandoffS: 25 };

describe("captionAt", () => {
  it("follows the transition: entry, bass swap, exit", () => {
    expect(captionAt(plan, 19.9)).toBeNull();
    expect(captionAt(plan, 20)).toBe("entry");
    expect(captionAt(plan, 24.9)).toBe("entry");
    expect(captionAt(plan, 25)).toBe("bass");
    expect(captionAt(plan, 29.9)).toBe("bass");
    expect(captionAt(plan, 30)).toBe("exit");
  });

  it("swaps at the middle without a bass handoff", () => {
    const blend = { ...plan, bassHandoffS: null };
    expect(captionAt(blend, 24.9)).toBe("entry");
    expect(captionAt(blend, 25.1)).toBe("bass");
  });
});
