import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";

import { ArtistFacetInferenceAction } from "./ArtistFacetInferenceAction";
import {
  ArtistFacetInferenceDialog,
  type ArtistFacetProposalResult,
} from "./ArtistFacetInferenceDialog";

vi.mock("@/hooks/use-llm", () => ({
  useActionLLMStatus: () => ({ available: true, model_id: "gemini-3.8-flash" }),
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
      "Waiting for the model. This can take up to 3 minutes.",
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
