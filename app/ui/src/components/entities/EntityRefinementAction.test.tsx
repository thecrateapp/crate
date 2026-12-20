import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "@/lib/api";
import { EntityEditDrawer } from "./EntityEditDrawer";
import { EntityRefinementAction } from "./EntityRefinementAction";

const { useApi, pollTask, useActionLLMStatus, hasCapability, toast } =
  vi.hoisted(() => ({
    useApi: vi.fn(),
    pollTask: vi.fn(),
    useActionLLMStatus: vi.fn(),
    hasCapability: vi.fn(),
    toast: { success: vi.fn(), error: vi.fn() },
  }));
vi.mock("@/hooks/use-api", () => ({ useApi }));
vi.mock("@/hooks/use-llm", () => ({ useActionLLMStatus }));
vi.mock("@/hooks/use-task-poll", () => ({ useTaskPoll: () => ({ pollTask }) }));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ hasCapability }),
}));
vi.mock("sonner", () => ({ toast }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  api: vi.fn(),
}));

const scene = {
  slug: "bristol",
  name: "Bristol Sound",
  kind: "city" as const,
  place: "Bristol",
  source: "seed" as const,
  reviewed: true,
  aliases: [],
  description: "",
  artist_count: 3,
};

const proposal = {
  entity: {
    kind: "scene",
    slug: "bristol",
    name: "Bristol Sound",
    entity_uid: "u-1",
  },
  members: {
    remove: [
      {
        artist_id: 41,
        name: "Noisia",
        source: "ai",
        reason: "Not from Bristol.",
        confidence: "high",
        also_derived: [],
      },
    ],
    add: [
      {
        artist_id: 77,
        name: "Tricky",
        reason: "Bristol trip hop.",
        confidence: "high",
      },
    ],
    derived: [],
  },
  metadata: {
    changes: [
      {
        field: "first_year",
        current: null,
        proposed: 1985,
        reason: "Wild Bunch.",
      },
    ],
    aliases: [],
  },
  summary: "One outlier.",
  dropped: [],
  context: { members: 3, member_total: 3, candidates: 20, truncated: false },
  model: "m",
  saved: false,
};

let capabilities: Set<string>;

beforeEach(() => {
  vi.clearAllMocks();
  capabilities = new Set(["library.metadata.write", "curation.genres.write"]);
  hasCapability.mockImplementation((capability: string) =>
    capabilities.has(capability),
  );
  useActionLLMStatus.mockReturnValue({ available: true });
  useApi.mockReturnValue({
    data: null,
    error: null,
    loading: false,
    refetch: vi.fn(),
  });
});

function renderAction(onApplied = vi.fn()) {
  render(
    <EntityRefinementAction
      kind="scene"
      entity={scene}
      onApplied={onApplied}
    />,
  );
  return onApplied;
}

describe("EntityRefinementAction", () => {
  it("wears the idle orb and gates on the kind's own refine action", () => {
    renderAction();
    expect(useActionLLMStatus).toHaveBeenCalledWith("scenes.refine");
    const button = screen.getByRole("button", { name: "Refine with AI" });
    expect(button).toBeEnabled();
    const orb = button.querySelector('[data-admin-ux="ai-thinking-orb"]');
    expect(orb).toHaveAttribute("data-ai-orb-phase", "idle");
  });

  it("is not offered without library.metadata.write or without a usable model", () => {
    capabilities.delete("library.metadata.write");
    const { unmount } = render(
      <EntityRefinementAction
        kind="label"
        entity={scene}
        onApplied={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: "Refine with AI" })).toBeNull();
    unmount();
    capabilities.add("library.metadata.write");
    useActionLLMStatus.mockReturnValue({ available: false });
    render(
      <EntityRefinementAction
        kind="label"
        entity={scene}
        onApplied={vi.fn()}
      />,
    );
    expect(useActionLLMStatus).toHaveBeenCalledWith("labels.refine");
    expect(screen.queryByRole("button", { name: "Refine with AI" })).toBeNull();
  });

  it("queues, waits with the refinement orb, reviews and applies only the checked items", async () => {
    const refreshed = { ...scene, artist_count: 2 };
    vi.mocked(api).mockImplementation(async (url: string, method?: string) => {
      if (url.endsWith("/refine")) return { task_id: "task-9" };
      if (url.endsWith("/refine/approve"))
        return {
          slug: "bristol",
          removed: [41],
          added: [],
          metadata_applied: [],
          aliases_added: [],
          still_listed: [],
          skipped: [],
        };
      if (method === undefined || method === "GET") return refreshed;
      throw new Error(`unexpected ${method} ${url}`);
    });
    let complete: (result: Record<string, unknown>) => void = () => undefined;
    pollTask.mockImplementation((_id: string, onComplete: typeof complete) => {
      complete = onComplete;
    });
    const onApplied = renderAction();
    fireEvent.click(screen.getByRole("button", { name: "Refine with AI" }));
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith("/api/scenes/bristol/refine", "POST"),
    );
    expect(pollTask).toHaveBeenCalledWith(
      "task-9",
      expect.any(Function),
      expect.any(Function),
      undefined,
      240000,
    );
    expect(screen.getByTestId("entity-refinement-waiting")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Refining…", hidden: true }),
    ).toBeDisabled();

    act(() => complete(proposal));
    fireEvent.click(
      await screen.findByRole("checkbox", { name: "Remove Noisia" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Apply selected" }));
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(
        "/api/scenes/bristol/refine/approve",
        "POST",
        {
          task_id: "task-9",
          remove_artist_ids: [41],
          add_artist_ids: [],
          metadata_fields: [],
          aliases: [],
        },
      ),
    );
    await waitFor(() =>
      expect(onApplied).toHaveBeenCalledWith(
        refreshed,
        expect.objectContaining({ removed: [41] }),
      ),
    );
    expect(api).toHaveBeenCalledWith("/api/scenes/bristol");
    expect(toast.success).toHaveBeenCalledWith("Refinement applied");
    expect(screen.getByTestId("entity-refinement-applied")).toHaveTextContent(
      "Noisia",
    );
  });

  it("toasts a 409 from approve and keeps the proposal under review", async () => {
    vi.mocked(api).mockImplementation(async (url: string) => {
      if (url.endsWith("/refine")) return { task_id: "task-1" };
      throw new ApiError(
        409,
        JSON.stringify({ detail: "A newer refinement exists" }),
      );
    });
    pollTask.mockImplementation(
      (_id: string, onComplete: (result: unknown) => void) =>
        onComplete(proposal),
    );
    const onApplied = renderAction();
    fireEvent.click(screen.getByRole("button", { name: "Refine with AI" }));
    fireEvent.click(
      await screen.findByRole("checkbox", { name: "Add Tricky" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Apply selected" }));
    const message =
      "This proposal can no longer be applied: A newer refinement exists. Run the refinement again.";
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message));
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(
      screen.getByTestId("entity-refinement-proposal"),
    ).toBeInTheDocument();
    expect(onApplied).not.toHaveBeenCalled();
  });

  it("maps a 422 AI configuration error from the queue to a toast", async () => {
    vi.mocked(api).mockRejectedValue(
      new ApiError(
        422,
        JSON.stringify({
          detail: { code: "AI_ACTION_DISABLED", message: "disabled" },
        }),
      ),
    );
    renderAction();
    fireEvent.click(screen.getByRole("button", { name: "Refine with AI" }));
    const message =
      "No usable model is bound to Refine scene. Bind one in AI models.";
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message));
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(pollTask).not.toHaveBeenCalled();
  });

  it("reports a failed task in the dialog", async () => {
    vi.mocked(api).mockResolvedValue({ task_id: "task-2" });
    pollTask.mockImplementation(
      (_id: string, _done: unknown, onFailed: (error?: string) => void) =>
        onFailed("Model answer was not valid JSON"),
    );
    renderAction();
    fireEvent.click(screen.getByRole("button", { name: "Refine with AI" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Model answer was not valid JSON",
    );
  });
});

describe("EntityEditDrawer refinement entry", () => {
  it("offers Refine with AI for a stored entity, even read-only, and not while creating", () => {
    const { unmount } = render(
      <MemoryRouter>
        <EntityEditDrawer
          kind="scene"
          entity={scene}
          readOnly
          onClose={vi.fn()}
          onSaved={vi.fn()}
        />
      </MemoryRouter>,
    );
    expect(
      screen.getByRole("button", { name: "Refine with AI" }),
    ).toBeInTheDocument();
    unmount();
    render(
      <MemoryRouter>
        <EntityEditDrawer kind="scene" onClose={vi.fn()} onSaved={vi.fn()} />
      </MemoryRouter>,
    );
    expect(screen.queryByRole("button", { name: "Refine with AI" })).toBeNull();
  });

  it("reloads applied fields into the form so Save keeps the refinement", async () => {
    const refreshed = { ...scene, country: "GB" };
    vi.mocked(api).mockImplementation(
      async (url: string, method?: string, body?: unknown) => {
        if (url.endsWith("/refine")) return { task_id: "task-5" };
        if (url.endsWith("/refine/approve"))
          return {
            slug: "bristol",
            removed: [],
            added: [],
            metadata_applied: ["country"],
            aliases_added: [],
            still_listed: [],
            skipped: [],
          };
        if (method === "PATCH") return { ...refreshed, ...(body as object) };
        return refreshed;
      },
    );
    pollTask.mockImplementation(
      (_id: string, onComplete: (result: unknown) => void) =>
        onComplete({
          ...proposal,
          members: { remove: [], add: [], derived: [] },
          metadata: {
            changes: [
              {
                field: "country",
                current: null,
                proposed: "GB",
                reason: "UK scene.",
              },
            ],
            aliases: [],
          },
        }),
    );
    const onSaved = vi.fn();
    render(
      <MemoryRouter>
        <EntityEditDrawer
          kind="scene"
          entity={scene}
          onClose={vi.fn()}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    );
    // An unrelated unsaved edit must survive the reload.
    fireEvent.change(screen.getByLabelText("Place"), {
      target: { value: "Bristol, England" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Refine with AI" }));
    fireEvent.click(
      await screen.findByRole("checkbox", { name: "Change Country" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Apply selected" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(refreshed));
    fireEvent.click(screen.getByText("Close", { selector: "button" }));
    await waitFor(() =>
      expect(screen.getByLabelText("Country")).toHaveValue("GB"),
    );
    expect(screen.getByLabelText("Place")).toHaveValue("Bristol, England");
    fireEvent.click(screen.getByRole("button", { name: "Save scene" }));
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(
        "/api/scenes/bristol",
        "PATCH",
        expect.objectContaining({ country: "GB", place: "Bristol, England" }),
      ),
    );
  });
});
