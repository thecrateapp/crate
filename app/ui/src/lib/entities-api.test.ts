import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "@/lib/api";
import {
  approveEntityRefinement,
  entityRefinementErrorText,
  isEmptyRefinement,
  normalizeEntityRefinement,
  refinementApprovalErrorText,
  requestEntityRefinement,
} from "./entities-api";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  api: vi.fn(),
}));

beforeEach(() => vi.mocked(api).mockReset());

describe("entity refinement client", () => {
  it("queues a refinement on the kind's route", async () => {
    vi.mocked(api).mockResolvedValue({ task_id: "t1" });
    await expect(
      requestEntityRefinement("label", "blue room"),
    ).resolves.toEqual({ task_id: "t1" });
    expect(api).toHaveBeenCalledWith("/api/labels/blue%20room/refine", "POST");
    await requestEntityRefinement("scene", "bristol");
    expect(api).toHaveBeenLastCalledWith("/api/scenes/bristol/refine", "POST");
  });

  it("posts the reviewed selection to approve", async () => {
    const summary = {
      slug: "bristol",
      removed: [41],
      added: [],
      metadata_applied: [],
      aliases_added: [],
      still_listed: [],
      skipped: [],
    };
    vi.mocked(api).mockResolvedValue(summary);
    const body = {
      task_id: "t1",
      remove_artist_ids: [41],
      add_artist_ids: [77],
      metadata_fields: ["country" as const],
      aliases: ["Bristol Sound"],
    };
    await expect(
      approveEntityRefinement("scene", "bristol", body),
    ).resolves.toBe(summary);
    expect(api).toHaveBeenCalledWith(
      "/api/scenes/bristol/refine/approve",
      "POST",
      body,
    );
  });
});

describe("normalizeEntityRefinement", () => {
  it("fills the lists a result omits and rejects a result without an entity", () => {
    expect(normalizeEntityRefinement(undefined)).toBeNull();
    expect(normalizeEntityRefinement({ summary: "x" })).toBeNull();
    const result = normalizeEntityRefinement({
      entity: { kind: "label", slug: "l", name: "L", entity_uid: "u" },
      members: { remove: [] },
    })!;
    expect(result.members).toEqual({ remove: [], add: [], derived: [] });
    expect(result.metadata).toEqual({ changes: [], aliases: [] });
    expect(result.context).toEqual({
      members: 0,
      member_total: 0,
      candidates: 0,
      truncated: false,
    });
    expect(isEmptyRefinement(result)).toBe(true);
    expect(
      isEmptyRefinement({
        ...result,
        metadata: { changes: [], aliases: [{ alias: "A", reason: "r" }] },
      }),
    ).toBe(false);
  });

  it("does not count derived findings or drops as something to apply", () => {
    const result = normalizeEntityRefinement({
      entity: { kind: "scene", slug: "s", name: "S", entity_uid: "u" },
      members: {
        derived: [
          {
            artist_id: 1,
            name: "A",
            via: ["tag"],
            reason: "r",
            confidence: "low",
          },
        ],
      },
      dropped: [{ item: "add:9", why: "not a listed candidate" }],
    })!;
    expect(isEmptyRefinement(result)).toBe(true);
  });
});

describe("entityRefinementErrorText", () => {
  const configError = (code: string) =>
    new ApiError(
      422,
      JSON.stringify({
        detail: { code, message: "Action scenes.refine is disabled" },
      }),
    );

  it("names the action when no usable model is bound", () => {
    expect(
      entityRefinementErrorText("scene", configError("AI_ACTION_DISABLED")),
    ).toBe("No usable model is bound to Refine scene. Bind one in AI models.");
    expect(
      entityRefinementErrorText("label", configError("AI_CREDENTIAL_REQUIRED")),
    ).toBe("No usable model is bound to Refine label. Bind one in AI models.");
  });

  it("reads the code from the X-Crate-Error header too", () => {
    expect(
      entityRefinementErrorText(
        "scene",
        new ApiError(422, "x", undefined, "AI_CONTEXT_STALE"),
      ),
    ).toBe("The AI configuration is changing. Try again in a moment.");
  });

  it("falls back to the server's message for another code, and explains a 409", () => {
    expect(
      entityRefinementErrorText("scene", configError("AI_SOMETHING_NEW")),
    ).toBe("Action scenes.refine is disabled");
    expect(
      entityRefinementErrorText(
        "label",
        new ApiError(409, JSON.stringify({ detail: "busy" })),
      ),
    ).toBe("A refinement of this label is already running.");
    expect(
      entityRefinementErrorText(
        "label",
        new ApiError(404, JSON.stringify({ detail: "Entity not found" })),
      ),
    ).toBe("Entity not found");
  });
});

describe("refinementApprovalErrorText", () => {
  it("maps 403, 409 and 422 to the next step", () => {
    expect(
      refinementApprovalErrorText(
        new ApiError(403, JSON.stringify({ detail: "Forbidden" })),
      ),
    ).toBe(
      "You do not have permission to apply part of this selection. Nothing was applied.",
    );
    expect(
      refinementApprovalErrorText(
        new ApiError(
          409,
          JSON.stringify({ detail: "A newer refinement exists" }),
        ),
      ),
    ).toBe(
      "This proposal can no longer be applied: A newer refinement exists. Run the refinement again.",
    );
    expect(
      refinementApprovalErrorText(
        new ApiError(
          422,
          JSON.stringify({ detail: "Artist 9 is not in the proposal" }),
        ),
      ),
    ).toBe("The selection was not applied: Artist 9 is not in the proposal.");
    expect(
      refinementApprovalErrorText(
        new ApiError(422, JSON.stringify({ detail: [{ msg: "bad" }] })),
      ),
    ).toBe("The selection was not applied.");
    expect(refinementApprovalErrorText(new Error(""))).toBe(
      "Could not apply the refinement.",
    );
  });
});
