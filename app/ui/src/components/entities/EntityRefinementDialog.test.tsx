import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { EntityRefinementResult } from "@/lib/entities-api";
import { EntityRefinementDialog } from "./EntityRefinementDialog";

const PROPOSAL: EntityRefinementResult = {
  entity: {
    kind: "label",
    slug: "blue-room",
    name: "Blue Room",
    entity_uid: "u-1",
  },
  members: {
    remove: [
      {
        artist_id: 41,
        name: "Noisia",
        source: "seed",
        reason: "Drum and bass, unlike the roster.",
        confidence: "high",
        also_derived: ["tag"],
      },
      {
        artist_id: 42,
        name: "Burial",
        source: "ai",
        reason: "Never released here.",
        confidence: "low",
        also_derived: [],
      },
    ],
    add: [
      {
        artist_id: 77,
        name: "Tricky",
        reason: "Shares the roster's trip hop releases.",
        confidence: "medium",
      },
    ],
    derived: [
      {
        artist_id: 52,
        name: "Pendulum",
        via: ["catalog"],
        reason: "Drum and bass act.",
        confidence: "medium",
      },
    ],
  },
  metadata: {
    changes: [
      {
        field: "country",
        current: null,
        proposed: "GB",
        reason: "Bristol label.",
      },
    ],
    aliases: [
      { alias: "Blue Room Released", reason: "Name on early sleeves." },
    ],
  },
  summary: "One outlier and a missing country.",
  dropped: [
    { item: "add:999", why: "not a listed candidate" },
    { item: "field:musicbrainz_mbid", why: "not a refinable label field" },
  ],
  context: { members: 38, member_total: 40, candidates: 200, truncated: true },
  model: "provider/model",
  saved: false,
};

function renderDialog(
  props: Partial<Parameters<typeof EntityRefinementDialog>[0]> = {},
) {
  const onApply = vi.fn();
  const view = render(
    <EntityRefinementDialog
      open
      onOpenChange={vi.fn()}
      kind="label"
      entityName="Blue Room"
      proposal={PROPOSAL}
      canAssign
      canCurate
      onApply={onApply}
      {...props}
    />,
  );
  return { onApply, ...view };
}

describe("EntityRefinementDialog", () => {
  it("shows the 64 px refinement orb while the task runs", () => {
    renderDialog({ proposal: null, waiting: true });
    const waiting = screen.getByTestId("entity-refinement-waiting");
    const orb = waiting.querySelector('[data-admin-ux="ai-thinking-orb"]');
    expect(orb).toHaveAttribute("data-ai-orb-kind", "entity-refinement");
    expect(orb?.querySelector("svg")).toHaveAttribute("width", "64");
    expect(screen.queryByRole("button", { name: "Apply selected" })).toBeNull();
  });

  it("shows a failed refinement in place of the proposal", () => {
    renderDialog({
      proposal: null,
      error: "No usable model is bound to Refine label. Bind one in AI models.",
    });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "No usable model is bound to Refine label",
    );
    expect(screen.queryByTestId("entity-refinement-proposal")).toBeNull();
  });

  it("says there is nothing to change when the proposal has nothing to apply", () => {
    renderDialog({
      proposal: {
        ...PROPOSAL,
        members: { remove: [], add: [], derived: PROPOSAL.members.derived },
        metadata: { changes: [], aliases: [] },
      },
    });
    expect(screen.getByTestId("entity-refinement-empty")).toHaveTextContent(
      "Nothing to change",
    );
    expect(screen.queryByRole("button", { name: "Apply selected" })).toBeNull();
    // Derived findings and drops still show; they need no action.
    expect(
      screen.getByRole("listitem", { name: "Derived Pendulum" }),
    ).toBeInTheDocument();
  });

  it("starts with nothing selected and sends exactly the checked items", () => {
    const { onApply } = renderDialog();
    for (const box of screen.getAllByRole("checkbox"))
      expect(box).not.toBeChecked();
    const apply = screen.getByRole("button", { name: "Apply selected" });
    expect(apply).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Remove Noisia" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Add Tricky" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Change Country" }));
    fireEvent.click(
      screen.getByRole("checkbox", { name: "Add alias Blue Room Released" }),
    );
    expect(screen.getByText("4 selected")).toBeInTheDocument();
    fireEvent.click(apply);
    expect(onApply).toHaveBeenCalledWith({
      remove_artist_ids: [41],
      add_artist_ids: [77],
      metadata_fields: ["country"],
      aliases: ["Blue Room Released"],
    });
  });

  it("shows the review context, the source badge and the also-derived note", () => {
    renderDialog();
    expect(
      screen.getByText("One outlier and a missing country."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /38 of 40 members considered · 200 candidates shown · provider\/model/,
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/The record was cut to fit the model/),
    ).toBeInTheDocument();
    const noisia = screen.getByRole("listitem", { name: "Remove Noisia" });
    expect(within(noisia).getByText("Seed")).toBeInTheDocument();
    expect(within(noisia).getByText("high confidence")).toBeInTheDocument();
    expect(
      within(noisia).getByText("Stays listed through tags."),
    ).toBeInTheDocument();
    expect(screen.getByText("not set → GB")).toBeInTheDocument();
  });

  it("lists derived members without a checkbox", () => {
    renderDialog();
    const pendulum = screen.getByRole("listitem", { name: "Derived Pendulum" });
    expect(within(pendulum).queryByRole("checkbox")).toBeNull();
    expect(within(pendulum).getByText("Via the catalog")).toBeInTheDocument();
    expect(screen.getByText(/cannot be removed\s+here/)).toBeInTheDocument();
  });

  it("folds the discarded suggestions with their reasons", () => {
    renderDialog();
    const summary = screen.getByText("2 suggestions were discarded");
    const details = summary.closest("details")!;
    expect(details).not.toHaveAttribute("open");
    expect(within(details).getByText("Add artist 999")).toBeInTheDocument();
    expect(
      within(details).getByText(/not a listed candidate/),
    ).toBeInTheDocument();
    expect(within(details).getByText("musicbrainz_mbid")).toBeInTheDocument();
  });

  it("disables metadata and aliases without curation.genres.write and explains why", () => {
    renderDialog({ canCurate: false });
    expect(
      screen.getByRole("checkbox", { name: "Change Country" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("checkbox", { name: "Add alias Blue Room Released" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("checkbox", { name: "Remove Noisia" }),
    ).toBeEnabled();
    expect(
      screen.getByText(/requires permission to manage\s+scenes and labels/),
    ).toBeInTheDocument();
  });

  it("shows the approval error above the proposal", () => {
    renderDialog({
      approveError:
        "This proposal can no longer be applied. Run the refinement again.",
    });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "can no longer be applied",
    );
    expect(
      screen.getByTestId("entity-refinement-proposal"),
    ).toBeInTheDocument();
  });

  it("reports the applied summary with names and skipped reasons", () => {
    renderDialog({
      applied: {
        slug: "blue-room",
        removed: [41],
        added: [77],
        metadata_applied: ["country"],
        aliases_added: [],
        still_listed: [41],
        skipped: [{ item: "alias:Blue Room Released", why: "already applied" }],
      },
    });
    const summary = screen.getByTestId("entity-refinement-applied");
    expect(within(summary).getByText("Noisia")).toBeInTheDocument();
    expect(within(summary).getByText("Tricky")).toBeInTheDocument();
    expect(within(summary).getByText("Country")).toBeInTheDocument();
    expect(
      within(summary).getByText(
        "Still listed through tags or the catalog: Noisia.",
      ),
    ).toBeInTheDocument();
    expect(
      within(summary).getByText("Alias Blue Room Released"),
    ).toBeInTheDocument();
    expect(within(summary).getByText(/already applied/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Apply selected" })).toBeNull();
    expect(screen.queryByTestId("entity-refinement-proposal")).toBeNull();
  });
});
