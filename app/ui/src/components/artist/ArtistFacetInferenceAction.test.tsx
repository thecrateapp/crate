import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ArtistFacetInferenceAction } from "./ArtistFacetInferenceAction";
import {
  ArtistFacetInferenceDialog,
  type ArtistFacetProposalResult,
} from "./ArtistFacetInferenceDialog";

const llm = vi.hoisted(() => ({
  status: { available: true, model_id: "gemini-3.8-flash" } as {
    available: boolean;
    model_id: string;
  } | null,
  actions: [] as string[],
}));
vi.mock("@/hooks/use-llm", () => ({
  useActionLLMStatus: (action: string) => {
    llm.actions.push(action);
    return llm.status;
  },
}));

const artist = {
  id: 12,
  entity_uid: "artist-uid",
  name: "Green Day",
} as never;
const proposal: ArtistFacetProposalResult = {
  facets: [
    {
      type: "scene",
      value: "east bay punk",
      confidence: "high",
      rationale: "Closely associated with the East Bay punk scene.",
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  llm.status = { available: true, model_id: "gemini-3.8-flash" };
  llm.actions = [];
});

it("keeps the tag glyph at rest and runs the searching orb while inferring", async () => {
  const onClick = vi.fn();
  const { rerender } = render(<ArtistFacetInferenceAction onClick={onClick} />);
  const action = screen.getByRole("button", { name: "Infer facets" });
  expect(action).toHaveAttribute("data-size", "icon-lg");
  expect(
    action.querySelector('[data-admin-ux="artist-infer-facets"]'),
  ).toBeInTheDocument();
  expect(action.querySelector('[data-admin-ux="ai-thinking-orb"]')).toBeNull();
  await userEvent.click(action);
  expect(onClick).toHaveBeenCalledOnce();

  rerender(<ArtistFacetInferenceAction onClick={onClick} loading />);
  const running = screen.getByRole("button", { name: "Inferring facets" });
  expect(running).toBe(action);
  expect(running).toBeDisabled();
  expect(running).toHaveAttribute("aria-busy", "true");
  // The orb is the progress signal, so the busy control is not dimmed.
  expect(running.style.opacity).toBe("1");
  const orb = running.querySelector('[data-admin-ux="ai-thinking-orb"]');
  expect(orb?.tagName).toBe("CANVAS");
  expect(orb).toHaveAttribute("data-ai-orb-state", "searching");
  expect(orb).toHaveAttribute("aria-label", "Inferring facets");
  expect(orb).toHaveStyle({ width: "20px", height: "20px" });
  expect(
    running.querySelector('[data-admin-ux="artist-infer-facets"]'),
  ).toBeNull();
  expect(running.querySelector(".animate-spin")).toBeNull();
});

it("waits with the 64 px orb, then shows the proposal for review", () => {
  const onApprove = vi.fn();
  const { rerender } = render(
    <ArtistFacetInferenceDialog
      open
      onOpenChange={vi.fn()}
      artist={artist}
      proposal={null}
      waiting
      saving={false}
      onApprove={onApprove}
    />,
  );
  const dialog = screen.getByRole("dialog", {
    name: "Review facets for Green Day",
  });
  const orb = within(dialog).getByRole("img", {
    name: "Inferring facets for Green Day",
  });
  expect(orb).toHaveAttribute("data-ai-orb-state", "searching");
  expect(orb).toHaveStyle({ width: "64px", height: "64px" });
  expect(
    within(dialog).getByText(
      "Asking the catalog first, then the model if needed. This can take up to 3 minutes.",
    ),
  ).toBeVisible();
  // The footer action closes the wait; the model keeps working.
  expect(
    within(dialog)
      .getAllByRole("button", { name: "Close" })
      .find((button) => button.dataset.variant === "outline"),
  ).toBeEnabled();
  expect(
    within(dialog).queryByRole("button", { name: "Approve facets" }),
  ).toBeNull();

  rerender(
    <ArtistFacetInferenceDialog
      open
      onOpenChange={vi.fn()}
      artist={artist}
      proposal={proposal}
      saving={false}
      onApprove={onApprove}
    />,
  );
  expect(screen.queryByRole("img", { name: /Inferring facets/ })).toBeNull();
  expect(screen.getByText("east bay punk")).toBeVisible();
  expect(screen.getByRole("button", { name: "Approve facets" })).toBeEnabled();
});

it("shows a failed inference inside the dialog without offering approval", () => {
  render(
    <ArtistFacetInferenceDialog
      open
      onOpenChange={vi.fn()}
      artist={artist}
      proposal={null}
      error="Provider request could not be completed"
      saving={false}
      onApprove={vi.fn()}
    />,
  );
  expect(screen.getByRole("alert")).toHaveTextContent(
    "Provider request could not be completed",
  );
  expect(screen.queryByRole("img", { name: /Inferring facets/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Approve facets" })).toBeNull();
  expect(screen.queryByTestId("artist-facet-proposal")).toBeNull();
});

const catalogProposal: ArtistFacetProposalResult = {
  facets: [
    {
      type: "origin",
      value: "irun",
      slug: "irun",
      confidence: "high",
      rationale: "catalog:2026-12-05",
      sources: ["discogs", "mb"],
      origin: "catalog",
      low_confidence: false,
    },
    {
      type: "era",
      value: "1990s",
      slug: "1990s",
      confidence: "low",
      rationale: "catalog:2026-12-05",
      sources: ["mb"],
      origin: "catalog",
      low_confidence: true,
    },
  ],
  summary: "",
  abstained: false,
  model: null,
  catalog: {
    available: true,
    version: "2026-12-05",
    values: [
      {
        dimension: "origin",
        slug: "irun",
        name: "irun",
        confidence: "high",
        sources: ["discogs", "mb"],
        origin: "catalog",
        low_confidence: false,
      },
      {
        dimension: "era",
        slug: "1990s",
        name: "1990s",
        confidence: "low",
        sources: ["mb"],
        origin: "catalog",
        low_confidence: true,
      },
    ],
    covered: ["origin"],
    missing: ["scene", "era"],
  },
  refine: null,
};

const refinedProposal: ArtistFacetProposalResult = {
  ...catalogProposal,
  facets: [
    ...catalogProposal.facets!,
    {
      type: "scene",
      value: "basque rock",
      confidence: "medium",
      rationale: "Part of the Basque radical rock movement.",
      origin: "ai",
      unsupported: false,
    },
    {
      type: "label",
      value: "oihuka",
      confidence: "medium",
      rationale: "Released records on Oihuka.",
      origin: "ai",
      unsupported: true,
    },
  ],
  model: "gemini-3.8-flash",
  refine: ["scene", "era"],
};

type DialogProps = Parameters<typeof ArtistFacetInferenceDialog>[0];

function renderReview(
  result: ArtistFacetProposalResult,
  extra: Partial<DialogProps> = {},
) {
  const props: DialogProps = {
    open: true,
    onOpenChange: vi.fn(),
    artist,
    proposal: result,
    saving: false,
    onApprove: vi.fn(),
    onRefine: vi.fn(),
    ...extra,
  };
  return { props, ...render(<ArtistFacetInferenceDialog {...props} />) };
}

const row = (value: string) =>
  screen.getByRole("listitem", { name: new RegExp(`^\\w+ ${value}$`) });

describe("catalog review", () => {
  it("shows catalog values with origin and confidence", () => {
    renderReview(refinedProposal);
    const origin = row("irun");
    expect(within(origin).getByText("Catalog")).toBeVisible();
    expect(within(origin).getByText("high confidence")).toBeVisible();
    expect(within(origin).getByText("discogs · mb")).toBeVisible();
    expect(within(origin).queryByText(/Low confidence/)).toBeNull();

    const era = row("1990s");
    expect(within(era).getByText("Catalog")).toBeVisible();
    expect(
      within(era).getByText(
        "Low confidence: it does not cover era. Left unticked it stays a hidden catalog value and may be offered again; ticked it becomes a visible curated facet.",
      ),
    ).toBeVisible();

    const scene = row("basque rock");
    expect(within(scene).getByText("AI")).toBeVisible();
    expect(within(scene).queryByText("Unsupported")).toBeNull();

    const label = row("oihuka");
    expect(within(label).getByText("AI")).toBeVisible();
    expect(within(label).getByText("Unsupported")).toBeVisible();
    expect(
      within(label).getByText("The catalog does not back this label."),
    ).toBeVisible();

    expect(
      screen.getByText(
        "Catalog 2026-12-05 covers origin. Missing: scene, era.",
      ),
    ).toBeVisible();
    expect(
      screen.getByText(
        "Unticking a catalog value of medium or high confidence rejects it: the catalog will not offer it again for this artist.",
      ),
    ).toBeVisible();
    expect(
      screen.getByText(
        "Approval saves the ticked values as this artist's facets, up to 12. Facets it already has are listed and kept unless you untick them.",
      ),
    ).toBeVisible();
  });

  it("offers refine only when the AI action is available and dimensions are missing", () => {
    const available = renderReview(catalogProposal);
    expect(
      screen.getByRole("button", { name: "Refine with AI" }),
    ).toBeEnabled();
    expect(llm.actions).toContain("artists.facets.infer");
    available.unmount();

    llm.status = { available: false, model_id: "gemini-3.8-flash" };
    const unavailable = renderReview(catalogProposal);
    expect(screen.queryByRole("button", { name: "Refine with AI" })).toBeNull();
    unavailable.unmount();

    llm.status = { available: true, model_id: "gemini-3.8-flash" };
    const covered = renderReview({
      ...catalogProposal,
      catalog: { ...catalogProposal.catalog!, missing: [] },
    });
    expect(screen.queryByRole("button", { name: "Refine with AI" })).toBeNull();
    covered.unmount();

    // A refined proposal already holds the AI's answer for those dimensions.
    renderReview(refinedProposal);
    expect(screen.queryByRole("button", { name: "Refine with AI" })).toBeNull();
  });

  it("does not call the AI before the user asks", async () => {
    const { props } = renderReview(catalogProposal);
    expect(props.onRefine).not.toHaveBeenCalled();
    await userEvent.click(
      screen.getByRole("button", { name: "Refine with AI" }),
    );
    expect(props.onRefine).toHaveBeenCalledOnce();
    expect(props.onRefine).toHaveBeenCalledWith(["scene", "era"]);
  });

  it("starts low-confidence catalog values unticked and sends them only when ticked", async () => {
    const { props } = renderReview(catalogProposal);
    const low = within(row("1990s")).getByRole("checkbox", {
      name: "Keep era 1990s",
    });
    expect(low).not.toBeChecked();
    expect(
      within(row("irun")).getByRole("checkbox", { name: "Keep origin irun" }),
    ).toBeChecked();

    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenLastCalledWith([
      {
        type: "origin",
        value: "irun",
        confidence: "high",
        rationale: "catalog:2026-12-05",
        origin: "catalog",
      },
    ]);

    await userEvent.click(low);
    expect(low).toBeChecked();
    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenLastCalledWith([
      {
        type: "origin",
        value: "irun",
        confidence: "high",
        rationale: "catalog:2026-12-05",
        origin: "catalog",
      },
      {
        type: "era",
        value: "1990s",
        confidence: "low",
        rationale: "catalog:2026-12-05",
        origin: "catalog",
      },
    ]);
  });

  it("warns that an unticked catalog value will be rejected", async () => {
    renderReview(catalogProposal);
    expect(within(row("irun")).queryByText(/Will be rejected/)).toBeNull();
    await userEvent.click(
      within(row("irun")).getByRole("checkbox", { name: "Keep origin irun" }),
    );
    expect(
      within(row("irun")).getByText(
        "Will be rejected: the catalog will not offer it again.",
      ),
    ).toBeVisible();
    // A low value left unticked is not rejected, ticked or not.
    const low = within(row("1990s")).getByRole("checkbox", {
      name: "Keep era 1990s",
    });
    expect(low).not.toBeChecked();
    expect(within(row("1990s")).queryByText(/Will be rejected/)).toBeNull();
    await userEvent.click(low);
    await userEvent.click(low);
    expect(within(row("1990s")).queryByText(/Will be rejected/)).toBeNull();
  });

  it("keeps the curator's ticks and added values across a refinement", async () => {
    const { props, rerender } = renderReview(catalogProposal);
    // Untick a catalog value, tick the low one, add a value of one's own.
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Keep origin irun" }),
    );
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Keep era 1990s" }),
    );
    await userEvent.click(
      screen.getByRole("combobox", { name: "New facet dimension" }),
    );
    await userEvent.click(await screen.findByRole("option", { name: "scene" }));
    await userEvent.type(
      screen.getByRole("textbox", { name: "New facet value" }),
      "punk",
    );
    await userEvent.click(screen.getByRole("button", { name: "Add facet" }));

    rerender(
      <ArtistFacetInferenceDialog {...props} proposal={refinedProposal} />,
    );
    expect(
      screen.getByRole("checkbox", { name: "Keep origin irun" }),
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Keep era 1990s" }),
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Keep scene basque rock" }),
    ).toBeChecked();
    expect(within(row("punk")).getByText("Manual")).toBeVisible();

    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenLastCalledWith([
      {
        type: "era",
        value: "1990s",
        confidence: "low",
        rationale: "catalog:2026-12-05",
        origin: "catalog",
      },
      {
        type: "scene",
        value: "basque rock",
        confidence: "medium",
        rationale: "Part of the Basque radical rock movement.",
        origin: "ai",
      },
      {
        type: "label",
        value: "oihuka",
        confidence: "medium",
        rationale: "Released records on Oihuka.",
        origin: "ai",
      },
      {
        type: "scene",
        value: "punk",
        confidence: "high",
        rationale: "",
        origin: "manual",
      },
    ]);

    // A new inference (not a refinement) starts a fresh review.
    rerender(
      <ArtistFacetInferenceDialog
        {...props}
        proposal={{ ...catalogProposal }}
      />,
    );
    expect(
      screen.getByRole("checkbox", { name: "Keep origin irun" }),
    ).toBeChecked();
    expect(screen.queryByRole("listitem", { name: "scene punk" })).toBeNull();
  });

  it("approves the ticked values with their exact origin", async () => {
    const { props } = renderReview(refinedProposal);
    expect(
      within(row("1990s")).getByRole("checkbox", { name: "Keep era 1990s" }),
    ).not.toBeChecked();
    await userEvent.click(
      within(row("oihuka")).getByRole("checkbox", {
        name: "Keep label oihuka",
      }),
    );
    // An AI value left out is not remembered as rejected.
    expect(within(row("oihuka")).queryByText(/Will be rejected/)).toBeNull();

    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenCalledWith([
      {
        type: "origin",
        value: "irun",
        confidence: "high",
        rationale: "catalog:2026-12-05",
        origin: "catalog",
      },
      {
        type: "scene",
        value: "basque rock",
        confidence: "medium",
        rationale: "Part of the Basque radical rock movement.",
        origin: "ai",
      },
    ]);
  });

  it("adds a value of the curator's own as manual", async () => {
    const { props } = renderReview(catalogProposal);
    await userEvent.click(
      screen.getByRole("combobox", { name: "New facet dimension" }),
    );
    await userEvent.click(await screen.findByRole("option", { name: "scene" }));
    await userEvent.type(
      screen.getByRole("textbox", { name: "New facet value" }),
      "Basque Rock",
    );
    await userEvent.click(screen.getByRole("button", { name: "Add facet" }));
    expect(within(row("basque rock")).getByText("Manual")).toBeVisible();

    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenCalledWith(
      expect.arrayContaining([
        {
          type: "scene",
          value: "basque rock",
          confidence: "high",
          rationale: "",
          origin: "manual",
        },
      ]),
    );
  });

  it("treats a legacy AI proposal without origins as AI values", async () => {
    const { props } = renderReview(proposal);
    expect(within(row("east bay punk")).getByText("AI")).toBeVisible();
    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenCalledWith([
      {
        type: "scene",
        value: "east bay punk",
        confidence: "high",
        rationale: "Closely associated with the East Bay punk scene.",
        origin: "ai",
      },
    ]);
  });

  it("blocks approval above the 12-facet cap", async () => {
    renderReview({
      ...refinedProposal,
      facets: Array.from({ length: 13 }, (_, index) => ({
        type: "scene" as const,
        value: `scene ${index + 1}`,
        confidence: "medium" as const,
        rationale: "",
        origin: "ai" as const,
        unsupported: false,
      })),
    });
    const approve = screen.getByRole("button", { name: "Approve facets" });
    expect(approve).toBeDisabled();
    expect(
      screen.getByText("An artist holds at most 12 facets: 13 ticked."),
    ).toBeVisible();
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Keep scene scene 13" }),
    );
    expect(approve).toBeEnabled();
    expect(screen.getByText("12 of 12 ticked")).toBeVisible();
  });

  it("shows an approval error inside the dialog", () => {
    renderReview(catalogProposal, {
      approveError: "origin 'irun' is not a ai value of the reviewed proposal",
    });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "origin 'irun' is not a ai value of the reviewed proposal",
    );
    expect(
      screen.getByRole("button", { name: "Approve facets" }),
    ).toBeEnabled();
  });

  const curatedProposal: ArtistFacetProposalResult = {
    ...catalogProposal,
    curated: [
      {
        type: "label",
        value: "sst",
        slug: "sst",
        confidence: "high",
        rationale: "typed by a curator",
        provenance: "manual",
        provenance_model: null,
      },
      {
        type: "scene",
        value: "c86",
        slug: "c86",
        confidence: "medium",
        rationale: "model said",
        provenance: "ai_inference",
        provenance_model: "old-model",
      },
      // Also proposed by the catalog (as low): shown once, as the catalog row.
      {
        type: "era",
        value: "1990s",
        slug: "1990s",
        confidence: "medium",
        rationale: "",
        provenance: "manual",
        provenance_model: null,
      },
    ],
  };

  it("shows the curated facets ticked and keeps them as manual values", async () => {
    const { props } = renderReview(curatedProposal);
    expect(
      screen.getByText(
        "Approval saves the ticked values as this artist's facets, up to 12. Facets it already has are listed and kept unless you untick them.",
      ),
    ).toBeVisible();
    for (const value of ["sst", "c86"]) {
      expect(within(row(value)).getByText("Curated")).toBeVisible();
      expect(within(row(value)).getByRole("checkbox")).toBeChecked();
    }
    expect(screen.getAllByRole("listitem", { name: "era 1990s" })).toHaveLength(
      1,
    );
    // A curated value the catalog offers as low starts ticked: it is kept.
    expect(
      within(row("1990s")).getByRole("checkbox", { name: "Keep era 1990s" }),
    ).toBeChecked();
    expect(within(row("1990s")).getByText("Curated")).toBeVisible();
    expect(screen.getByText("4 of 12 ticked")).toBeVisible();

    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenLastCalledWith([
      {
        type: "origin",
        value: "irun",
        confidence: "high",
        rationale: "catalog:2026-12-05",
        origin: "catalog",
      },
      {
        type: "era",
        value: "1990s",
        confidence: "low",
        rationale: "catalog:2026-12-05",
        origin: "catalog",
      },
      {
        type: "label",
        value: "sst",
        confidence: "high",
        rationale: "typed by a curator",
        origin: "manual",
      },
      {
        type: "scene",
        value: "c86",
        confidence: "medium",
        rationale: "model said",
        origin: "manual",
      },
    ]);
  });

  it("removes an unticked curated facet from the approval and can tick it again", async () => {
    const { props } = renderReview(curatedProposal);
    const sst = within(row("sst")).getByRole("checkbox", {
      name: "Keep label sst",
    });
    await userEvent.click(sst);
    expect(sst).not.toBeChecked();
    expect(
      within(row("sst")).getByText("Will be removed from this artist."),
    ).toBeVisible();
    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    const sent = vi.mocked(props.onApprove).mock.lastCall![0];
    expect(sent.map((facet) => facet.value)).toEqual(["irun", "1990s", "c86"]);

    await userEvent.click(sst);
    expect(sst).toBeChecked();
    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(
      vi.mocked(props.onApprove).mock.lastCall![0].map((facet) => facet.value),
    ).toEqual(["irun", "1990s", "sst", "c86"]);
  });

  it("does not add a curated value twice and counts it against the cap", async () => {
    const { props } = renderReview({
      ...curatedProposal,
      facets: Array.from({ length: 10 }, (_, index) => ({
        type: "scene" as const,
        value: `scene ${index + 1}`,
        confidence: "medium" as const,
        rationale: "",
        origin: "ai" as const,
        unsupported: false,
      })),
    });
    // 10 proposed + 3 curated.
    expect(
      screen.getByText("An artist holds at most 12 facets: 13 ticked."),
    ).toBeVisible();
    await userEvent.click(
      screen.getByRole("combobox", { name: "New facet dimension" }),
    );
    await userEvent.click(await screen.findByRole("option", { name: "label" }));
    await userEvent.type(
      screen.getByRole("textbox", { name: "New facet value" }),
      "SST",
    );
    await userEvent.click(screen.getByRole("button", { name: "Add facet" }));
    expect(screen.getAllByRole("listitem", { name: "label sst" })).toHaveLength(
      1,
    );
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Keep era 1990s" }),
    );
    expect(screen.getByText("12 of 12 ticked")).toBeVisible();
    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    expect(props.onApprove).toHaveBeenCalledOnce();
  });

  it("waits for the model while a refinement runs", () => {
    renderReview(catalogProposal, { waiting: true, waitingFor: "refinement" });
    expect(
      screen.getByText(
        "Refining with the model. This can take up to 3 minutes.",
      ),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "Approve facets" })).toBeNull();
  });
});
