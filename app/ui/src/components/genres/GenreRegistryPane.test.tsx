import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import type {
  RegistryEntry,
  RegistryEntryDetail,
  RegistryEntryPage,
  RegistryStatus,
} from "@/lib/catalog-registry";
import { GenreRegistryPane } from "./GenreRegistryPane";

const { useApiMock, startSyncMock } = vi.hoisted(() => ({
  useApiMock: vi.fn(),
  startSyncMock: vi.fn(),
}));

vi.mock("@/hooks/use-api", () => ({ useApi: useApiMock }));
vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));
vi.mock("@/lib/catalog-registry", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/catalog-registry")>()),
  startRegistrySync: startSyncMock,
}));

const status: RegistryStatus = {
  configured: true,
  status: "ok",
  catalog_version: "2026-12-05",
  registry_hash: "hash-1",
  attempted_version: null,
  synced_at: "2026-12-06T10:30:00Z",
  error_code: null,
  counts: { labels: 2, scenes: 1 },
  supports_candidates: true,
  syncing: false,
};

function entry(overrides: Partial<RegistryEntry>): RegistryEntry {
  return {
    kind: "label",
    entry_key: "factory",
    catalog_version: "2026-12-05",
    state: "published",
    slug: "factory",
    name: "Factory",
    mark: null,
    record: {},
    evidence: {},
    synced_at: "2026-12-06T10:30:00Z",
    crate_usage: null,
    ...overrides,
  };
}

const labelPage: RegistryEntryPage = {
  items: [
    entry({}),
    entry({ entry_key: "mute", slug: "mute", name: "Mute" }),
  ],
  total: 2,
  catalog_version: "2026-12-05",
};

const labelDetail: RegistryEntryDetail = {
  ...entry({
    evidence: {
      albums: { original: 10, reissue: 3, undated: 1 },
      artists: 7,
      relations: { high: 4, medium: 3, low: 3 },
      top_artists: [
        { id: "a1", name: "Joy Division", albums: 5, confidence: "high" },
      ],
    },
    crate_usage: {
      catalog_active: 6,
      catalog_inactive: 1,
      curated: { manual: 2 },
      hybrid_tag: 3,
    },
  }),
  hybrid_tags: [{ slug: "factory-sound", name: "factory sound" }],
  facets_href: "/genres?view=facets&facet=label:factory",
};

const scenePage: RegistryEntryPage = {
  items: [
    entry({
      kind: "scene",
      entry_key: "madchester",
      slug: "madchester",
      name: "Madchester",
      mark: "fixed",
    }),
  ],
  total: 1,
  catalog_version: "2026-12-05",
};

function respond(
  overrides: {
    status?: Partial<RegistryStatus> | null;
    list?: RegistryEntryPage | null;
    detail?: RegistryEntryDetail | null;
  } = {},
) {
  useApiMock.mockImplementation((url: string | null) => {
    const base = { loading: false, error: null, refetch: vi.fn() };
    if (!url) return { ...base, data: null };
    if (url.endsWith("/status"))
      return {
        ...base,
        data: overrides.status === null ? null : { ...status, ...overrides.status },
      };
    if (/\/(labels|scenes)\?/.test(url))
      return {
        ...base,
        data:
          overrides.list === undefined
            ? url.includes("/scenes?")
              ? scenePage
              : labelPage
            : overrides.list,
      };
    return {
      ...base,
      data: overrides.detail === undefined ? labelDetail : overrides.detail,
    };
  });
}

function Where() {
  const location = useLocation();
  return <p data-testid="where">{location.search}</p>;
}

function renderPane(
  kind: "label" | "scene",
  route: string,
  hasCapability: (capability: string) => boolean = () => true,
) {
  return renderWithAdminProviders(
    <>
      <GenreRegistryPane kind={kind} />
      <Routes>
        <Route path="*" element={<Where />} />
      </Routes>
    </>,
    { route, auth: { hasCapability: vi.fn(hasCapability) } },
  );
}

describe("GenreRegistryPane", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    respond();
    startSyncMock.mockResolvedValue({ task_id: "t1" });
  });

  it("renders labels from the mirror with marks and counts", () => {
    renderPane("label", "/genres?view=labels");

    expect(screen.getByText(/Catalog 2026-12-05/)).toBeInTheDocument();
    expect(screen.getByText("2 labels, 1 scenes")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Select label: factory" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Select label: mute" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("published")).toHaveLength(2);
    expect(screen.getByText("2 in catalog")).toBeInTheDocument();
  });

  it("shows scene marks", () => {
    renderPane("scene", "/genres?view=scenes");

    expect(screen.getByText("fixed")).toBeInTheDocument();
    expect(
      screen.getByRole("combobox", { name: "Filter by mark" }),
    ).toBeInTheDocument();
  });

  it("selecting an entry updates ?label= and shows evidence", async () => {
    const user = userEvent.setup();
    renderPane("label", "/genres?view=labels");
    await user.click(
      screen.getByRole("button", { name: "Select label: factory" }),
    );

    await waitFor(() =>
      expect(screen.getByTestId("where")).toHaveTextContent("label=factory"),
    );
  });

  it("shows evidence, accuracy note and usage for the selected label", () => {
    renderPane("label", "/genres?view=labels&label=factory");

    expect(screen.getByText("Original")).toBeInTheDocument();
    expect(screen.getByText("Joy Division")).toBeInTheDocument();
    expect(
      screen.getByText(/194 of 199 relations correct \(97\.5 %\)/),
    ).toBeInTheDocument();
    expect(screen.getByText(/not by a person/)).toBeInTheDocument();
    expect(screen.getByText("Catalog, active")).toBeInTheDocument();
    expect(screen.getByText("Catalog, below threshold")).toBeInTheDocument();
    expect(screen.getByText("manual: 2")).toBeInTheDocument();
  });

  it("does not show album counts for the artists of a scene", () => {
    respond({
      detail: {
        ...labelDetail,
        kind: "scene",
        slug: "madchester",
        entry_key: "madchester",
        name: "Madchester",
        mark: "fixed",
        evidence: {
          artists: 52,
          top_artists: [{ id: "a1", name: "Oasis", albums: 0 }],
        },
      },
    });
    renderPane("scene", "/genres?view=scenes&scene=madchester");

    expect(screen.getByText("Oasis")).toBeInTheDocument();
    expect(screen.getByText("Artists in the scene")).toBeInTheDocument();
    expect(screen.queryByText(/0 albums/)).toBeNull();
  });

  it("facets link points to label:<slug>", () => {
    renderPane("label", "/genres?view=labels&label=factory");

    expect(screen.getByRole("link", { name: "Open in Facets" })).toHaveAttribute(
      "href",
      "/genres?view=facets&facet=label:factory",
    );
    expect(
      screen.getByRole("link", { name: "Hybrid tag: factory sound" }),
    ).toHaveAttribute(
      "href",
      "/genres?view=tags&tagStatus=hybrid&tagQuery=factory-sound",
    );
  });

  it("invalid slug in the URL is ignored", () => {
    renderPane("label", "/genres?view=labels&label=..%2Fhealth");

    expect(
      screen.getByText("Select a label to see what the catalog says about it."),
    ).toBeInTheDocument();
    const details = useApiMock.mock.calls
      .map(([url]) => url as string | null)
      .filter((url) => url?.includes("/labels/"));
    expect(details).toEqual([]);
  });

  it("says why a candidate has no data", () => {
    respond({
      detail: {
        ...labelDetail,
        state: "candidate",
        evidence: {},
        crate_usage: null,
        slug: null,
        facets_href: null,
        hybrid_tags: [],
      },
    });
    renderPane("label", "/genres?view=labels&label=factory");

    expect(
      screen.getByText(/No data in catalog 2026-12-05/),
    ).toBeInTheDocument();
  });

  it("shows unconfigured, old catalog, never synced and error states", () => {
    respond({ status: { configured: false, status: "unconfigured", catalog_version: null } });
    const first = renderPane("label", "/genres?view=labels");
    expect(screen.getByText(/No catalog is configured/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Set it up in Crate Brain" }),
    ).toBeInTheDocument();
    first.unmount();

    respond({ status: { status: "never", catalog_version: null, synced_at: null } });
    const second = renderPane("label", "/genres?view=labels");
    expect(screen.getByText(/Not synced yet/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sync now" })).toBeEnabled();
    second.unmount();

    respond({ status: { status: "unsupported" } });
    const third = renderPane("label", "/genres?view=labels");
    expect(
      screen.getByText(/older than the featured labels/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Showing catalog 2026-12-05/)).toBeInTheDocument();
    third.unmount();

    respond({ status: { status: "error", error_code: "timeout" } });
    renderPane("label", "/genres?view=labels");
    expect(
      screen.getByText(/The last sync failed. The catalog did not answer in time/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Showing catalog 2026-12-05/)).toBeInTheDocument();
  });

  it("sync button only with curation.genres.write", async () => {
    const user = userEvent.setup();
    const first = renderPane(
      "label",
      "/genres?view=labels",
      (capability) => capability !== "curation.genres.write",
    );
    expect(screen.queryByRole("button", { name: "Sync now" })).toBeNull();
    first.unmount();

    renderPane("label", "/genres?view=labels");
    await user.click(screen.getByRole("button", { name: "Sync now" }));

    await waitFor(() => expect(startSyncMock).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("button", { name: "Syncing…" })).toBeDisabled();
  });

  it("tells filtered-out from empty", () => {
    respond({ list: { items: [], total: 0, catalog_version: null } });
    renderPane("scene", "/genres?view=scenes");

    expect(
      screen.getByText(/nothing has been synced from a catalog/),
    ).toBeInTheDocument();
  });
});
