import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import type {
  CatalogFacetBatch,
  CatalogFacetChange,
  CatalogFacetReviewItem,
} from "@/lib/catalog-facets";
import type {
  BrainConnection,
  BrainConnectionTest,
  BrainStatus,
} from "@/lib/crate-brain";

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
import { CatalogFacetsRedirect, CrateBrain } from "./CrateBrain";

const BRAIN = "/api/admin/brain";
const API = "/api/admin/brain/artist-facets";
const FACETS_ROUTE = "/brain?view=artist-facets";

const brainStatus: BrainStatus = {
  configured: true,
  reachable: true,
  catalog_version: "2026-12-05",
  coverage: {
    artists: 2400000,
    with_genres: 800000,
    albums: 3100000,
    tracks: null,
  },
  source: "environment",
  capabilities: [
    {
      key: "artist_facets",
      label: "Artist facets",
      state: "active",
      detail: "Origin, label and era of library artists.",
    },
    {
      key: "albums",
      label: "Albums",
      state: "not_integrated",
      detail: "Album profiles. Crate does not read them yet.",
    },
    {
      key: "tracks",
      label: "Tracks",
      state: "not_integrated",
      detail: "Track profiles. Crate does not read them yet.",
    },
    {
      key: "sonic_peers",
      label: "Sonic peers",
      state: "not_integrated",
      detail: "Artists that sound alike. Crate does not read them yet.",
    },
  ],
};

const envConnection: BrainConnection = {
  url: "http://crate-brain:8077",
  timeout_seconds: 15,
  source: "environment",
  timeout_source: null,
  editable: false,
};

const settingConnection: BrainConnection = {
  url: "http://brain.lan:8077",
  timeout_seconds: 7.5,
  source: "setting",
  timeout_source: "setting",
  editable: true,
};

const testOk: BrainConnectionTest = {
  reachable: true,
  catalog_version: "2026-12-05",
  coverage: { artists: 2400000, with_genres: null, albums: null, tracks: null },
  error_code: null,
  latency_ms: 12,
};

// The artist facets' own status (the catalog's is brainStatus).
const status = {
  last_refresh: "2026-12-06T03:00:00Z",
  counts: {
    origin: { high: 120, medium: 30, low: 4 },
    label: { medium: 12 },
  },
  pending: 2,
  mismatches: 3,
  not_found: 40,
  errors: 1,
};

const policy = {
  min_confidence: {
    origin: "medium",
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
    label: { add: 3, update: 1 },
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
  dimension: "label",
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
    [`GET ${BRAIN}/status`]: () => brainStatus,
    [`GET ${BRAIN}/connection`]: () => envConnection,
    [`POST ${BRAIN}/connection/test`]: () => testOk,
    [`PUT ${BRAIN}/connection`]: (body) => ({
      ...settingConnection,
      ...(body as object),
    }),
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
      min_confidence: { ...policy.min_confidence, label: "high" },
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

function LocationProbe() {
  const location = useLocation();
  return (
    <output data-testid="location">{`${location.pathname}${location.search}`}</output>
  );
}

const location = () => screen.getByTestId("location").textContent;

function renderPage(capabilities?: string[], route = FACETS_ROUTE) {
  return renderWithAdminProviders(
    <>
      <Routes>
        <Route path="/brain" element={<CrateBrain />} />
        <Route path="/catalog-facets" element={<CatalogFacetsRedirect />} />
      </Routes>
      <LocationProbe />
    </>,
    {
      route,
      auth: capabilities
        ? {
            hasCapability: (capability: string) =>
              capabilities.includes(capability),
            hasAnyCapability: (required: readonly string[]) =>
              required.some((capability) => capabilities.includes(capability)),
          }
        : undefined,
    },
  );
}

const renderOverview = (capabilities?: string[]) =>
  renderPage(capabilities, "/brain");

describe("CrateBrain overview", () => {
  it("opens on the overview with connection, coverage and capabilities", async () => {
    renderOverview();
    expect(
      screen.getByRole("heading", { name: "Crate Brain" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    const connection = await screen.findByRole("region", {
      name: "Connection",
    });
    expect(within(connection).getByText("Connected")).toBeVisible();
    expect(within(connection).getByText("2026-12-05")).toBeVisible();
    expect(within(connection).getByText("Environment")).toBeVisible();
    expect(
      within(connection).getByText(
        "The access token is set with the CRATE_BRAIN_TOKEN environment variable and is never shown here.",
      ),
    ).toBeVisible();

    const coverage = screen.getByRole("region", { name: "Coverage" });
    expect(within(coverage).getByText("Artists")).toBeVisible();
    expect(
      within(coverage).getByText((2400000).toLocaleString()),
    ).toBeVisible();
    expect(within(coverage).getByText("With genres")).toBeVisible();
    // A count the catalog does not send is unknown, not zero.
    expect(within(coverage).getByText("unknown")).toBeVisible();

    const list = screen.getByRole("list", {
      name: "Crate Brain capabilities",
    });
    const items = within(list).getAllByRole("listitem");
    const [first, ...rest] = items;
    if (!first) throw new Error("No capabilities listed");
    expect(items.map((item) => item.getAttribute("data-state"))).toEqual([
      "active",
      "not_integrated",
      "not_integrated",
      "not_integrated",
    ]);
    expect(within(first).getByText("Active")).toBeVisible();
    expect(
      within(first).getByRole("link", { name: "Open Artist facets" }),
    ).toHaveAttribute("href", FACETS_ROUTE);
    for (const item of rest) {
      expect(within(item).getByText("Not integrated yet")).toBeVisible();
      expect(within(item).queryByRole("link")).toBeNull();
    }
    // The artist facets section loads only when its tab opens.
    expect(calls("GET", `${API}/status`)).toHaveLength(0);
  });

  it("shows an environment URL read-only and tests the configured one", async () => {
    renderOverview();
    const connection = await screen.findByRole("region", {
      name: "Connection",
    });
    expect(
      await within(connection).findByText("http://crate-brain:8077"),
    ).toBeVisible();
    expect(
      within(connection).getByText(/Set by the CRATE_BRAIN_URL environment/),
    ).toBeVisible();
    expect(within(connection).queryByRole("textbox")).toBeNull();
    expect(
      within(connection).queryByRole("button", { name: "Save" }),
    ).toBeNull();

    await userEvent.click(
      within(connection).getByRole("button", { name: "Test connection" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        `${BRAIN}/connection/test`,
        "POST",
        {},
      ),
    );
    const result = within(connection).getByRole("status", {
      name: "Connection test result",
    });
    expect(
      await within(result).findByText("Reachable: version 2026-12-05, 12 ms."),
    ).toBeVisible();
    expect(result).toHaveTextContent(
      `Counts: artists ${(2400000).toLocaleString()}.`,
    );
    expect(calls("PUT", `${BRAIN}/connection`)).toHaveLength(0);
  });

  it("saves a URL and timeout set from the page", async () => {
    routes[`GET ${BRAIN}/connection`] = () => settingConnection;
    renderOverview();
    const form = await screen.findByRole("form", {
      name: "Crate Brain connection settings",
    });
    const url = within(form).getByRole("textbox", { name: "Catalog URL" });
    expect(url).toHaveValue("http://brain.lan:8077");
    const timeout = within(form).getByRole("spinbutton", {
      name: "Timeout (seconds)",
    });
    expect(timeout).toHaveValue(7.5);

    await userEvent.clear(url);
    await userEvent.type(url, " http://crate-brain:8077/ ");
    await userEvent.clear(timeout);
    await userEvent.type(timeout, "9");
    const statusReads = calls("GET", `${BRAIN}/status`).length;
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${BRAIN}/connection`, "PUT", {
        url: "http://crate-brain:8077/",
        timeout_seconds: 9,
      }),
    );
    expect(toast.success).toHaveBeenCalledWith("Connection saved");
    await waitFor(() =>
      expect(calls("GET", `${BRAIN}/status`).length).toBeGreaterThan(
        statusReads,
      ),
    );
  });

  it("clears the setting when the fields are emptied", async () => {
    routes[`GET ${BRAIN}/connection`] = () => settingConnection;
    renderOverview();
    const form = await screen.findByRole("form", {
      name: "Crate Brain connection settings",
    });
    await userEvent.clear(
      within(form).getByRole("textbox", { name: "Catalog URL" }),
    );
    await userEvent.clear(
      within(form).getByRole("spinbutton", { name: "Timeout (seconds)" }),
    );
    expect(
      within(form).getByRole("button", { name: "Test connection" }),
    ).toBeDisabled();
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${BRAIN}/connection`, "PUT", {
        url: null,
        timeout_seconds: null,
      }),
    );
  });

  it("shows why a save was refused", async () => {
    routes[`GET ${BRAIN}/connection`] = () => settingConnection;
    routes[`PUT ${BRAIN}/connection`] = () => {
      throw Object.assign(
        new Error(
          JSON.stringify({
            detail: "The URL must not contain a user name or password",
          }),
        ),
        { status: 422 },
      );
    };
    renderOverview();
    const form = await screen.findByRole("form", {
      name: "Crate Brain connection settings",
    });
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The URL must not contain a user name or password",
    );
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("tests the typed URL without saving it and explains a failure", async () => {
    routes[`GET ${BRAIN}/connection`] = () => settingConnection;
    routes[`POST ${BRAIN}/connection/test`] = () => ({
      reachable: false,
      catalog_version: null,
      coverage: null,
      error_code: "http_status",
      latency_ms: 30,
    });
    renderOverview();
    const form = await screen.findByRole("form", {
      name: "Crate Brain connection settings",
    });
    const url = within(form).getByRole("textbox", { name: "Catalog URL" });
    await userEvent.clear(url);
    await userEvent.type(url, "http://other.lan:8077");
    await userEvent.click(
      within(form).getByRole("button", { name: "Test connection" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${BRAIN}/connection/test`, "POST", {
        url: "http://other.lan:8077",
      }),
    );
    expect(
      await screen.findByText(
        /Unreachable: The address answered with an error or a redirect/,
      ),
    ).toBeVisible();
    expect(calls("PUT", `${BRAIN}/connection`)).toHaveLength(0);
  });

  it("keeps a timeout from the environment read-only", async () => {
    routes[`GET ${BRAIN}/connection`] = () => ({
      ...settingConnection,
      timeout_seconds: 20,
      timeout_source: "environment",
    });
    renderOverview();
    const form = await screen.findByRole("form", {
      name: "Crate Brain connection settings",
    });
    expect(within(form).queryByRole("spinbutton")).toBeNull();
    expect(within(form).getByText("20 s (environment)")).toBeVisible();
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${BRAIN}/connection`, "PUT", {
        url: "http://brain.lan:8077",
      }),
    );
  });

  it("hides the connection settings without settings.manage", async () => {
    renderOverview(["library.metadata.write"]);
    const connection = await screen.findByRole("region", {
      name: "Connection",
    });
    expect(within(connection).getByText("Connected")).toBeVisible();
    expect(
      within(connection).getByText(
        "Changing the connection needs the settings permission.",
      ),
    ).toBeVisible();
    expect(
      within(connection).queryByRole("button", { name: "Test connection" }),
    ).toBeNull();
    expect(calls("GET", `${BRAIN}/connection`)).toHaveLength(0);
  });

  it("says when no catalog is configured", async () => {
    routes[`GET ${BRAIN}/status`] = () => ({
      ...brainStatus,
      configured: false,
      reachable: false,
      catalog_version: null,
      coverage: null,
      source: null,
      capabilities: brainStatus.capabilities.map((item) =>
        item.key === "artist_facets"
          ? { ...item, state: "not_configured" }
          : item,
      ),
    });
    routes[`GET ${BRAIN}/connection`] = () => ({
      url: null,
      timeout_seconds: 15,
      source: null,
      timeout_source: null,
      editable: true,
    });
    renderOverview();
    const connection = await screen.findByRole("region", {
      name: "Connection",
    });
    expect(within(connection).getAllByText("Not configured")[0]).toBeVisible();
    expect(screen.getByText("Shown when the catalog answers.")).toBeVisible();
    const list = screen.getByRole("list", {
      name: "Crate Brain capabilities",
    });
    const [facets] = within(list).getAllByRole("listitem");
    if (!facets) throw new Error("No capabilities listed");
    expect(within(facets).getByText("Not configured")).toBeVisible();
  });

  it("switches between the overview and the artist facets tab", async () => {
    renderOverview();
    await screen.findByRole("region", { name: "Connection" });
    await userEvent.click(screen.getByRole("tab", { name: "Artist facets" }));

    expect(location()).toBe(FACETS_ROUTE);
    expect(
      await screen.findByRole("region", { name: "Status" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Connection" })).toBeNull();

    await userEvent.click(screen.getByRole("tab", { name: "Overview" }));
    expect(location()).toBe("/brain?view=overview");
    expect(
      await screen.findByRole("region", { name: "Connection" }),
    ).toBeInTheDocument();
  });

  it("opens the artist facets section from its capability", async () => {
    renderOverview();
    const list = await screen.findByRole("list", {
      name: "Crate Brain capabilities",
    });
    await userEvent.click(
      within(list).getByRole("link", { name: "Open Artist facets" }),
    );
    expect(location()).toBe(FACETS_ROUTE);
    expect(screen.getByRole("tab", { name: "Artist facets" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("redirects the old catalog facets address to the artist facets tab", async () => {
    renderPage(undefined, "/catalog-facets");
    await waitFor(() => expect(location()).toBe(FACETS_ROUTE));
    expect(
      await screen.findByRole("region", { name: "Status" }),
    ).toBeInTheDocument();
  });
});

describe("CrateBrain artist facets", () => {
  it("shows the catalog status, counts and review totals", async () => {
    renderPage();
    expect(
      screen.getByRole("heading", { name: "Crate Brain" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Artist facets" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    const statusPanel = await screen.findByRole("region", { name: "Status" });
    // Reachability and version moved to the overview's Connection panel.
    expect(within(statusPanel).queryByText("Reachable")).toBeNull();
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
    const scene = within(counts).getByRole("row", { name: /label/ });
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
    ).toEqual(["Negu Gorriak", "Label", "basque rock", "add"]);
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

  it("no longer lists scene in the policy panel", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Policy" });
    expect(await within(panel).findByRole("combobox", { name: "Minimum confidence for label" })).toBeVisible();
    expect(within(panel).queryByRole("combobox", { name: "Minimum confidence for scene" })).toBeNull();
  });

  it("saves one policy change as a partial update", async () => {
    renderPage();
    const panel = await screen.findByRole("region", { name: "Policy" });
    await userEvent.click(
      await within(panel).findByRole("combobox", {
        name: "Minimum confidence for label",
      }),
    );
    await userEvent.click(await screen.findByRole("option", { name: "high" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(`${API}/policy`, "PUT", {
        min_confidence: { label: "high" },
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
    await userEvent.click(await screen.findByRole("option", { name: "label" }));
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
        dimension: "label",
        slug: "basque-rock",
      }),
    );
    expect(toast.success).toHaveBeenCalledWith(
      "Rejection undone: the catalog may offer label basque-rock again",
    );
  });
});
