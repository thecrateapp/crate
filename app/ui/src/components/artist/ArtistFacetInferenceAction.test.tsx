import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";

import { ArtistFacetInferenceAction } from "./ArtistFacetInferenceAction";
import {
  ArtistFacetInferenceDialog,
  type ArtistFacetProposalResult,
} from "./ArtistFacetInferenceDialog";

vi.mock("@/hooks/use-llm", () => ({
  useActionLLMStatus: () => ({ available: true, model_id: "gemini-3.8-flash" }),
}));
vi.mock("@/lib/api", () => ({ api: vi.fn() }));
vi.mock("@/lib/tasks", () => ({ waitForTask: vi.fn() }));
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

import { api } from "@/lib/api";
import { waitForTask } from "@/lib/tasks";

const mockApi = vi.mocked(api);
const mockWaitForTask = vi.mocked(waitForTask);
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
  mockApi
    .mockResolvedValueOnce({ task_id: "facet-task" })
    .mockResolvedValueOnce({ facets: [] });
  mockWaitForTask.mockResolvedValue({
    status: "completed",
    result: proposal as unknown as Record<string, unknown>,
  });
});

it("runs from the header action and opens review only after the proposal arrives", async () => {
  function Harness() {
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState<ArtistFacetProposalResult | null>(
      null,
    );

    async function infer() {
      setLoading(true);
      try {
        const { task_id } = await api<{ task_id: string }>(
          "/api/artists/by-entity/artist-uid/facets/infer",
          "POST",
        );
        const task = await waitForTask(task_id, 180000);
        setResult(task.result as ArtistFacetProposalResult);
      } finally {
        setLoading(false);
      }
    }

    return (
      <>
        <ArtistFacetInferenceAction
          onClick={() => void infer()}
          loading={loading}
        />
        <ArtistFacetInferenceDialog
          open={result !== null}
          onOpenChange={(open) => {
            if (!open) setResult(null);
          }}
          artist={artist}
          proposal={result}
          saving={false}
          onApprove={() =>
            void api(
              "/api/artists/by-entity/artist-uid/facets/approve",
              "POST",
              {
                facets: result?.facets,
              },
            )
          }
        />
      </>
    );
  }

  render(<Harness />);
  const action = screen.getByRole("button", { name: "Infer facets" });
  expect(action).toHaveAttribute("data-size", "icon-lg");
  expect(
    action.querySelector('[data-admin-ux="artist-infer-facets"]'),
  ).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();

  await userEvent.click(action);
  await waitFor(() =>
    expect(
      screen.getByRole("dialog", { name: "Review facets for Green Day" }),
    ).toBeInTheDocument(),
  );
  expect(mockApi).toHaveBeenNthCalledWith(
    1,
    "/api/artists/by-entity/artist-uid/facets/infer",
    "POST",
  );
  expect(screen.getByText("east bay punk")).toBeInTheDocument();
  await userEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Approve facets",
    }),
  );
  expect(mockApi).toHaveBeenNthCalledWith(
    2,
    "/api/artists/by-entity/artist-uid/facets/approve",
    "POST",
    { facets: proposal.facets },
  );
});
