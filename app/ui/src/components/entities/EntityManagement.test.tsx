import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EntityDescriptionEditor } from "./EntityDescriptionEditor";
import { EntityEditDrawer } from "./EntityEditDrawer";
import { EntityList } from "./EntityList";
import { EntityMergeDialog } from "./EntityMergeDialog";
import { ApiError, api } from "@/lib/api";

const { useApi, pollTask, useActionLLMStatus } = vi.hoisted(() => ({
  useApi: vi.fn(), pollTask: vi.fn(), useActionLLMStatus: vi.fn(),
}));
vi.mock("@/hooks/use-api", () => ({ useApi }));
vi.mock("@/hooks/use-llm", () => ({ useActionLLMStatus }));
vi.mock("@/hooks/use-task-poll", () => ({ useTaskPoll: () => ({ pollTask }) }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ hasCapability: () => true }) }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  api: vi.fn(),
}));

const scene = {
  slug: "canterbury-scene", name: "Canterbury Scene", kind: "collective" as const,
  source: "migrated" as const, reviewed: false, last_year: 1974, aliases: [], description: "",
  artist_count: 2,
};

beforeEach(() => {
  vi.clearAllMocks();
  useApi.mockImplementation((url: string) => ({
    data: url?.startsWith("/api/scenes?") ? { items: [scene], total: 1 } : null,
    error: null, loading: false, refetch: vi.fn(),
  }));
});

describe("EntityList", () => {
  it("shows stub entities with an unreviewed badge", () => {
    render(<MemoryRouter><EntityList kind="scene" /></MemoryRouter>);
    expect(screen.getByText("Canterbury Scene")).toBeInTheDocument();
    expect(screen.getByText("Unreviewed")).toBeInTheDocument();
  });

  it("filters by scene kind", () => {
    render(<MemoryRouter initialEntries={["/genres?view=scenes&sceneKind=city"]}>
      <EntityList kind="scene" />
    </MemoryRouter>);
    expect(useApi.mock.calls.some(([url]) => url?.includes("kind=city"))).toBe(true);
  });
});

describe("EntityEditDrawer", () => {
  it("saves last_year as null when active is on", async () => {
    vi.mocked(api).mockResolvedValue(scene);
    render(<EntityEditDrawer kind="scene" entity={scene} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.click(screen.getByRole("checkbox", { name: "Still active" }));
    fireEvent.click(screen.getByRole("button", { name: "Save scene" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith(
      "/api/scenes/canterbury-scene", "PATCH", expect.objectContaining({ last_year: null }),
    ));
  });

  it("shows 409 alias conflict", async () => {
    vi.mocked(api).mockRejectedValue(new ApiError(409, "Alias already in use"));
    render(<EntityEditDrawer kind="scene" entity={scene} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("New alias"), { target: { value: "Occupied alias" } });
    fireEvent.click(screen.getByRole("button", { name: "Add alias" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Alias already in use");
  });
});

it("EntityMergeDialog requires a different target", () => {
  render(<EntityMergeDialog kind="scene" entity={scene} onClose={vi.fn()} onMerged={vi.fn()} />);
  expect(screen.getByRole("button", { name: "Merge scene" })).toBeDisabled();
});

beforeEach(() => useActionLLMStatus.mockReturnValue({ available: true }));

it("EntityDescriptionEditor gates Generate on the kind's own AI action", () => {
  render(<EntityDescriptionEditor kind="label" entity={scene} onSaved={vi.fn()} />);
  expect(useActionLLMStatus).toHaveBeenCalledWith("labels.description.generate");
  useActionLLMStatus.mockReturnValue({ available: false });
  render(<EntityDescriptionEditor kind="scene" entity={scene} onSaved={vi.fn()} />);
  expect(useActionLLMStatus).toHaveBeenLastCalledWith("scenes.description.generate");
  expect(screen.getAllByRole("button", { name: "Generate" })).toHaveLength(1);
});

it("EntityDescriptionEditor generate fills the draft and saves with the task id", async () => {
  vi.mocked(api).mockImplementation(async (_url, method) => method === "POST" ? { task_id: "draft-1" } : scene);
  pollTask.mockImplementation((_id, complete) => complete({ description: "Draft from evidence" }));
  render(<EntityDescriptionEditor kind="scene" entity={scene} onSaved={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Generate" }));
  expect(await screen.findByDisplayValue("Draft from evidence")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Save description" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith(
    "/api/scenes/canterbury-scene", "PATCH", { description: "Draft from evidence", ai_task_id: "draft-1" },
  ));
});

it("EntityDescriptionEditor locks the text while a draft is being generated", async () => {
  vi.mocked(api).mockResolvedValue({ task_id: "draft-2" });
  pollTask.mockImplementation(() => undefined);
  render(<EntityDescriptionEditor kind="scene" entity={scene} onSaved={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Generate" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Generating…" })).toBeDisabled());
  expect(screen.getByLabelText("Description")).toBeDisabled();
  // The running action shows the entity-description orb, not a text-only state.
  expect(
    screen.getByRole("button", { name: "Generating…" }).querySelector('[data-ai-orb-kind="entity-description"]'),
  ).not.toBeNull();
});

it("EntityList waits for a pause in typing before it searches", () => {
  vi.useFakeTimers();
  try {
    render(<MemoryRouter><EntityList kind="scene" /></MemoryRouter>);
    const searched = () => useApi.mock.calls.some(([url]) => url?.includes("q=can"));
    fireEvent.change(screen.getByLabelText("Search scenes"), { target: { value: "can" } });
    expect(searched()).toBe(false);
    act(() => {
      vi.advanceTimersByTime(250);
    });
    expect(searched()).toBe(true);
  } finally {
    vi.useRealTimers();
  }
});
