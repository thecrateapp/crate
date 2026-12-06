import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import type {
  CatalogFacetBatch,
  CatalogFacetChange,
  CatalogFacetReviewItem,
} from "@/lib/catalog-facets";

const { apiMock, waitForTaskMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  waitForTaskMock: vi.fn(),
}));

vi.mock("@/lib/api", () => ({ api: apiMock }));
vi.mock("@/lib/tasks", () => ({ waitForTask: waitForTaskMock }));
vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}));

import { toast } from "sonner";
import { CatalogFacets } from "./CatalogFacets";

const API = "/api/admin/brain/artist-facets";

const status = {
  configured: true,
  reachable: true,
  catalog_version: "2026-12-05",
  last_refresh: "2026-12-06T03:00:00Z",
  counts: {
    origin: { high: 120, medium: 30, low: 4 },
    scene: { medium: 12 },
  },
  pending: 2,
  mismatches: 3,
  not_found: 40,
  errors: 1,
};

const policy = {
  min_confidence: {
    origin: "medium",
    scene: "medium",
    label: "medium",
    era: "medium",
  },
  modes: { sweep: "review", refresh: "auto", enrichment: "auto" },
};

function batch(overrides: Partial<CatalogFacetBatch>): CatalogFacetBatch {
  return {
    id: 7,
    kind: "sweep",
    mode: "review",
    status: "previewed",
    catalog_version: "2026-12-05",
    created_at: "2026-12-06T10:00:00Z",
    applied_at: null,
    undone_at: null,
    counts: {},
    summary: {},
    ...overrides,
  };
}

const previewed = batch({
  id: 7,
  counts: {
    scene: { add: 3, update: 1 },
    era: { remove: 2 },
  },
});
const applied = batch({
  id: 8,
  kind: "refresh",
  mode: "auto",
  status: "applied",
  applied_at: "2026-12-06T11:00:00Z",
  counts: { origin: { add: 5 } },
  summary: { total: 5 },
});
const policyBatch = batch({
  id: 9,
  kind: "policy",
  mode: "auto",
  status: "applied",
  summary: { turned_active: 4, turned_inactive: 0 },
});

const change: CatalogFacetChange = {
  artist_id: 11,
  artist_name: "Negu Gorriak",
  dimension: "scene",
  slug: "basque-rock",
  action: "add",
  before: null,
  after: { name: "basque rock", confidence: "high" },
};

const reviewItem: CatalogFacetReviewItem = {
  artist_id: 12,
  name: "Kortatu",
  mbid: "mbid-12",
  status: "mismatch",
  name_match: false,
  catalog_version: "2026-12-05",
  error_code: null,
  checked_at: "2026-12-06T09:00:00Z",
};

type Route = (body: unknown) => unknown;
let routes: Record<string, Route>;
let batches: CatalogFacetBatch[];

function page<T>(items: T[], hasMore = false) {
  return { items, limit: 50, offset: 0, has_more: hasMore };
}

function conflict(detail: string) {
  return Object.assign(new Error(JSON.stringify({ detail })), {
    status: 409,
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  batches = [previewed, applied, policyBatch];
  routes = {
    [`GET ${API}/status`]: () => status,
    [`GET ${API}/policy`]: () => policy,
    [`GET ${API}/batches?limit=50&offset=0`]: () => page(batches),
    [`GET ${API}/batches/7?limit=50&offset=0`]: () => ({
      batch: previewed,
      changes: page([change]),
    }),
    [`GET ${API}/batches/8?limit=50&offset=0`]: () => ({
      batch: applied,
      changes: page([]),
    }),
    [`GET ${API}/batches/9?limit=50&offset=0`]: () => ({
      batch: policyBatch,
      changes: page([]),
    }),
    [`GET ${API}/review?status=mismatch&limit=50&offset=0`]: () =>
      page([reviewItem], true),
    [`GET ${API}/review?status=mismatch&limit=50&offset=50`]: () => ({
      ...page([{ ...reviewItem, artist_id: 13, name: "Su Ta Gar" }]),
      offset: 50,
    }),
    [`GET ${API}/review?status=not_found&limit=50&offset=0`]: () =>
      page([
        {
          ...reviewItem,
          artist_id: 14,
          name: "Lost Band",
          status: "not_found",
        },
      ]),
    [`POST ${API}/sweeps`]: () => ({ task_id: "sweep-task" }),
    [`POST ${API}/batches/7/apply`]: () => ({
      total: 6,
      by_dimension: {},
      active: 6,
      inactive: 0,
      skipped: 0,
      rejected: 0,
      curated: 0,
      stale: 0,
      dropped_count: 0,
    }),
    [`POST ${API}/batches/8/undo`]: () => ({
      deleted: 5,
      restored: 0,
      skipped: 0,
      superseded: 0,
      rejected: 0,
      missing_artist: 0,
    }),
    [`PUT ${API}/policy`]: () => ({
      ...policy,
      min_confidence: { ...policy.min_confidence, scene: "high" },
      change: { batch_id: 10, turned_active: 0, turned_inactive: 12 },
    }),
    [`DELETE ${API}/rejections`]: () => ({ cleared: true }),
  };
  apiMock.mockImplementation(
    async (url: string, method = "GET", body?: unknown) => {
      const route = routes[`${method} ${url}`];
      if (!route) throw new Error(`Unexpected ${method} ${url}`);
      return route(body);
    },
  );
  waitForTaskMock.mockReturnValue(new Promise(() => {}));
});

const calls = (method: string, url: string) =>
  apiMock.mock.calls.filter(
    ([callUrl, callMethod = "GET"]) => callUrl === url && callMethod === method,
  );

function renderPage(capabilities?: string[]) {
  return renderWithAdminProviders(<CatalogFacets />, {
    auth: capabilities
      ? {
          hasCapability: (capability: string) =>
            capabilities.includes(capability),
          hasAnyCapability: (required: readonly string[]) =>
            required.some((capability) => capabilities.includes(capability)),
        }
      : undefined,
  });
}

describe("CatalogFacets", () => {
  it("shows the catalog status, counts and review totals", async () => {
    renderPage();
    expect(
      screen.getByRole("heading", { name: "Catalog facets" }),
    ).toBeInTheDocument();
    const statusPanel = await screen.findByRole("region", { name: "Status" });
    expect(within(statusPanel).getByText("Reachable")).toBeVisible();
    expect(within(statusPanel).getByText("2026-12-05")).toBeVisible();
    const counts = within(statusPanel).getByRole("table", {
      name: "Stored catalog facets by confidence",
    });
    const origin = within(counts).getByRole("row", { name: /origin/ });
    expect(
      within(origin)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["4", "30", "120"]);
    expect(within(statusPanel).getByText("Mismatches")).toBeVisible();
    expect(within(statusPanel).getByText("40")).toBeVisible();
  });

  it("preview shows counts and apply is a second step", async () => {
    batches = [];
    renderPage();
    const sweep = await screen.findByRole("button", { name: "Preview sweep" });
    await userEvent.click(sweep);
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${API}/sweeps`, "POST", {
        mode: "preview",
      }),
    );
    expect(waitForTaskMock).toHaveBeenCalledWith(
      "sweep-task",
      expect.any(Number),
      expect.anything(),
    );
    // The sweep never applies anything itself.
    expect(apiMock.mock.calls.some(([url]) => url.endsWith("/apply"))).toBe(
      false,
    );

    batches = [previewed];
    await userEvent.click(
      screen.getByRole("button", { name: "Refresh batches" }),
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Open batch 7" }),
    );
    const detail = await screen.findByRole("region", { name: "Batch 7" });
    const counts = within(detail).getByRole("table", {
      name: "Changes by dimension",
    });
    const scene = within(counts).getByRole("row", { name: /scene/ });
    expect(
      within(scene)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["3", "1", "0"]);
    const era = within(counts).getByRole("row", { name: /era/ });
    expect(
      within(era)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["0", "0", "2"]);
    const rows = within(detail).getByRole("table", {
      name: "Changes by artist",
    });
    const added = within(rows).getByRole("row", { name: /Negu Gorriak/ });
    expect(
      within(added)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["Negu Gorriak", "Scene", "basque rock", "add"]);
    expect(
      within(detail).queryByRole("button", { name: "Undo batch 7" }),
    ).toBeNull();

    expect(calls("POST", `${API}/batches/7/apply`)).toHaveLength(0);
    await userEvent.click(
      within(detail).getByRole("button", { name: "Apply batch 7" }),
    );
    await waitFor(() =>
      expect(calls("POST", `${API}/batches/7/apply`)).toHaveLength(1),
    );
    expect(toast.success).toHaveBeenCalledWith("Batch 7 applied: 6 changes");
  });

  it("keeps apply disabled until the batch is read again", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Open batch 7" }),
    );
    const detail = await screen.findByRole("region", { name: "Batch 7" });
    const apply = within(detail).getByRole("button", {
      name: "Apply batch 7",
    });
    // The refetch after apply hangs until the test releases it.
    let release!: () => void;
    routes[`GET ${API}/batches/7?limit=50&offset=0`] = () =>
      new Promise((resolve) => {
        release = () =>
          resolve({
            batch: { ...previewed, status: "applied" },
            changes: page([change]),
          });
      });
    await userEvent.click(apply);
    await waitFor(() =>
      expect(calls("POST", `${API}/batches/7/apply`)).toHaveLength(1),
    );
    await waitFor(() =>
      expect(calls("GET", `${API}/batches/7?limit=50&offset=0`)).toHaveLength(
        2,
      ),
    );
    expect(apply).toBeDisabled();
    await userEvent.click(apply);
    expect(calls("POST", `${API}/batches/7/apply`)).toHaveLength(1);

    release();
    expect(
      await within(detail).findByRole("button", { name: "Undo batch 7" }),
    ).toBeEnabled();
    expect(
      within(detail).queryByRole("button", { name: "Apply batch 7" }),
    ).toBeNull();
  });

  it("undo button restores previous batch", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Open batch 8" }),
    );
    const detail = await screen.findByRole("region", { name: "Batch 8" });
    expect(
      within(detail).queryByRole("button", { name: "Apply batch 8" }),
    ).toBeNull();
    await userEvent.click(
      within(detail).getByRole("button", { name: "Undo batch 8" }),
    );
    await waitFor(() =>
      expect(calls("POST", `${API}/batches/8/undo`)).toHaveLength(1),
    );
    expect(toast.success).toHaveBeenCalledWith(
      "Batch 8 undone: 0 restored, 5 removed, 0 left alone",
    );
  });

  it("does not offer undo for a policy batch", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Open batch 9" }),
    );
    const detail = await screen.findByRole("region", { name: "Batch 9" });
    expect(
      within(detail).queryByRole("button", { name: "Undo batch 9" }),
    ).toBeNull();
    expect(
      within(detail).getByText(
        "A policy change is undone by setting the policy back.",
      ),
    ).toBeVisible();
  });

  it("labels a preview a newer sweep replaced as superseded", async () => {
    const superseded = batch({
      id: 6,
      status: "failed",
      summary: { reason: "superseded", superseded_by: 7 },
    });
    batches = [previewed, superseded];
    routes[`GET ${API}/batches/6?limit=50&offset=0`] = () => ({
      batch: superseded,
      changes: page([]),
    });
    renderPage();
    const sweeps = await screen.findByRole("region", {
      name: "Sweeps and batches",
    });
    const row = (
      await within(sweeps).findByRole("button", { name: "Open batch 6" })
    ).closest("li") as HTMLElement;
    expect(within(row).getByText("superseded")).toBeVisible();
    expect(within(row).queryByText("failed")).toBeNull();
    await userEvent.click(
      within(row).getByRole("button", { name: "Open batch 6" }),
    );
    const detail = await screen.findByRole("region", { name: "Batch 6" });
    expect(within(detail).getByText("superseded")).toBeVisible();
    expect(
      within(detail).getByText(
        "A newer sweep planned these artists again (batch 7).",
      ),
    ).toBeVisible();
    expect(
      within(detail).queryByRole("button", { name: "Apply batch 6" }),
    ).toBeNull();
  });

  it("explains a refused second sweep", async () => {
    routes[`POST ${API}/sweeps`] = () => {
      throw conflict("A catalog sweep is running");
    };
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Preview sweep" }),
    );
    const sweeps = screen.getByRole("region", { name: "Sweeps and batches" });
    expect(await within(sweeps).findByRole("alert")).toHaveTextContent(
      "A catalog sweep is running",
    );
    expect(toast.error).toHaveBeenCalledWith("A catalog sweep is running");
  });

  it("hides the policy without settings.manage and never reads it", async () => {
    renderPage(["library.metadata.write"]);
    await screen.findByRole("region", { name: "Status" });
    expect(screen.queryByRole("region", { name: "Policy" })).toBeNull();
    expect(calls("GET", `${API}/policy`)).toHaveLength(0);
  });

  it("offers modes only for the triggers that read them", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Policy" });
    expect(
      await within(panel).findByRole("switch", {
        name: "Apply Daily refresh automatically",
      }),
    ).toBeChecked();
    expect(
      within(panel).getByRole("switch", {
        name: "Apply Artist enrichment automatically",
      }),
    ).toBeChecked();
    // The sweep button always previews: a sweep mode would do nothing.
    expect(
      within(panel).queryByRole("switch", {
        name: "Apply Library sweep automatically",
      }),
    ).toBeNull();
    expect(within(panel).queryByText("Library sweep")).toBeNull();
  });

  it("saves a trigger turned to review as its mode alone", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Policy" });
    await userEvent.click(
      await within(panel).findByRole("switch", {
        name: "Apply Daily refresh automatically",
      }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${API}/policy`, "PUT", {
        modes: { refresh: "review" },
      }),
    );
  });

  it("saves one policy change as a partial update", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Policy" });
    await userEvent.click(
      await within(panel).findByRole("combobox", {
        name: "Minimum confidence for scene",
      }),
    );
    await userEvent.click(await screen.findByRole("option", { name: "high" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${API}/policy`, "PUT", {
        min_confidence: { scene: "high" },
      }),
    );
    expect(toast.success).toHaveBeenCalledWith(
      "Policy saved: 0 facets shown, 12 hidden",
    );
  });

  it("filters and pages the review list", async () => {
    renderPage();
    const review = await screen.findByRole("region", { name: "Review" });
    expect(await within(review).findByText("Kortatu")).toBeVisible();
    await userEvent.click(within(review).getByRole("button", { name: "Next" }));
    expect(await within(review).findByText("Su Ta Gar")).toBeVisible();
    await userEvent.click(
      within(review).getByRole("button", { name: "Not found" }),
    );
    expect(await within(review).findByText("Lost Band")).toBeVisible();
  });

  it("undoes a rejection with the artist, dimension and slug", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Rejections" });
    await userEvent.type(
      within(panel).getByRole("spinbutton", { name: "Artist ID" }),
      "11",
    );
    await userEvent.click(
      within(panel).getByRole("combobox", { name: "Dimension" }),
    );
    await userEvent.click(await screen.findByRole("option", { name: "scene" }));
    await userEvent.type(
      within(panel).getByRole("textbox", { name: "Slug" }),
      "basque-rock",
    );
    await userEvent.click(
      within(panel).getByRole("button", { name: "Undo rejection" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${API}/rejections`, "DELETE", {
        artist_id: 11,
        dimension: "scene",
        slug: "basque-rock",
      }),
    );
    expect(toast.success).toHaveBeenCalledWith(
      "Rejection undone: the catalog may offer scene basque-rock again",
    );
  });
});
