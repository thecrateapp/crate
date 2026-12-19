import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock, useApiMock, useActionLLMStatusMock, waitForTaskMock } =
  vi.hoisted(() => ({
    apiMock: vi.fn(),
    useApiMock: vi.fn(),
    useActionLLMStatusMock: vi.fn(),
    waitForTaskMock: vi.fn(),
  }));

vi.mock("@/lib/tasks", () => ({ waitForTask: waitForTaskMock }));

vi.mock("@/contexts/AuthContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/AuthContext")>()),
  useAuth: () => ({
    hasCapability: (capability: string) =>
      capability === "curation.genres.write",
  }),
}));

vi.mock("@/hooks/use-api", () => ({
  useApi: useApiMock,
}));

vi.mock("@/hooks/use-task-poll", () => ({
  useTaskPoll: () => ({ pollTask: vi.fn() }),
}));

vi.mock("@/hooks/use-llm", () => ({
  useActionLLMStatus: useActionLLMStatusMock,
}));

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message);
    }
  },
  api: apiMock,
}));

vi.mock("@/components/genres/GenreTaxonomyExplorer", () => ({
  GenreTaxonomyExplorer: ({
    filter,
    onUnsupported,
    selectedSlug,
    onSelectGenre,
  }: {
    filter: string;
    onUnsupported?: () => void;
    selectedSlug?: string | null;
    onSelectGenre?: (slug: string | null) => void;
  }) => (
    <div
      data-testid="genre-taxonomy-explorer"
      data-selected-slug={selectedSlug ?? ""}
    >
      Genre taxonomy explorer {filter}
      <button type="button" onClick={() => onSelectGenre?.("mathcore")}>
        Select Mathcore
      </button>
      <button type="button" onClick={onUnsupported}>
        Simulate unsupported wheel
      </button>
    </div>
  ),
}));

vi.mock("sonner", () => ({
  toast: {
    error: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
  },
}));

import { Genres } from "./Genres";

function CurrentLocation() {
  const location = useLocation();
  return (
    <output aria-label="Current location">
      {location.pathname}
      {location.search}
    </output>
  );
}

function renderGenrePage(initialEntry = "/genres/mathcore") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/genres" element={<Genres />} />
        <Route path="/genres/:slug" element={<Genres />} />
      </Routes>
      <CurrentLocation />
    </MemoryRouter>,
  );
}

function taxonomyNode(
  slug: string,
  name: string,
  counts: { artist_count?: number; album_count?: number } = {},
) {
  return {
    slug,
    name,
    description: null,
    musicbrainz_mbid: null,
    wikidata_url: null,
    top_level: true,
    parent_slugs: [],
    children_slugs: [],
    related_slugs: [],
    influenced_by_slugs: [],
    influences_slugs: [],
    fusion_of_slugs: [],
    fusion_genre_slugs: [],
    alias_names: [],
    artist_count: counts.artist_count ?? 3,
    album_count: counts.album_count ?? 5,
    eq_gains: null,
    eq_preset_source: null,
    eq_preset_inherited_from: null,
  };
}

function taxonomyTree(...nodes: ReturnType<typeof taxonomyNode>[]) {
  return {
    data: {
      nodes,
      top_level_slugs: nodes.map((node) => node.slug),
    },
    loading: false,
    error: null,
    refetch: vi.fn(),
  };
}

function rawTag(
  slug: string,
  name: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    id: slug.length,
    name,
    slug,
    artist_count: 4,
    album_count: 5,
    classification: "genre",
    status: "unmapped",
    canonical_slug: null,
    canonical_name: null,
    facets: [],
    ...overrides,
  };
}

function rawTagPage(...items: ReturnType<typeof rawTag>[]) {
  return {
    data: { items, next_offset: null },
    loading: false,
    error: null,
    refetch: vi.fn(),
  };
}

const empty = () => ({
  data: null,
  loading: false,
  error: null,
  refetch: vi.fn(),
});

function renderGenreList(initialEntry = "/genres") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/genres" element={<Genres />} />
        <Route path="/genres/:slug" element={<Genres />} />
      </Routes>
      <CurrentLocation />
    </MemoryRouter>,
  );
}

describe("Genres page", () => {
  beforeEach(() => {
    apiMock.mockReset();
    waitForTaskMock.mockReset();
    apiMock.mockResolvedValue({ ok: true });
    useActionLLMStatusMock.mockReturnValue(null);
    useApiMock.mockReset();
    useApiMock.mockImplementation((url: string | null) => {
      if (url === "/api/genres") {
        return {
          data: [
            {
              id: 1,
              name: "Rock",
              slug: "rock",
              artist_count: 3,
              album_count: 5,
              mapped: true,
            },
          ],
          loading: false,
          error: null,
          refetch: vi.fn(),
        };
      }
      if (url === "/api/genres/taxonomy/tree") {
        return taxonomyTree(taxonomyNode("rock", "Rock"));
      }
      if (url === "/api/genres/sound-intelligence/health") {
        return {
          data: {
            eq: {
              total_genres: 12,
              sources: [
                { source: "genre_taxonomy_preset", count: 4, percent: 33 },
                {
                  source: "genre_taxonomy_inherited_preset",
                  count: 3,
                  percent: 25,
                },
                { source: "no_genre_eq", count: 5, percent: 42 },
              ],
            },
            taxonomy: {
              node_count: 10,
              top_level_count: 2,
              orphan_count: 1,
              missing_description_count: 2,
              missing_direct_eq_count: 3,
              missing_effective_eq_count: 2,
              unmapped_raw_count: 4,
              edge_count: 7,
              locked_edge_count: 5,
              manual_edge_count: 2,
              ai_edge_count: 0,
            },
            listening_priorities: [
              {
                slug: "grime",
                name: "Grime",
                weighted_play_count: 31.5,
                listening_share_90d_pct: 4.3,
              },
            ],
          },
          loading: false,
          error: null,
          refetch: vi.fn(),
        };
      }
      return { data: null, loading: false, error: null, refetch: vi.fn() };
    });
  });

  it("uses the taxonomy explorer by default and retains the canonical grid", () => {
    renderGenreList();

    expect(screen.getByTestId("genre-taxonomy-explorer")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Grid view" }));
    expect(
      screen.getByRole("region", { name: "Canonical taxonomy genres" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Rock/ })).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Tree and wheel view" }),
    );

    expect(screen.getByTestId("genre-taxonomy-explorer")).toBeInTheDocument();
  });

  it("opens the wheel with a selected genre when an old detail URL is used", async () => {
    renderGenrePage();

    expect(screen.getByLabelText("Current location")).toHaveTextContent(
      "/genres?genre=mathcore",
    );
    expect(screen.getByTestId("genre-taxonomy-explorer")).toHaveAttribute(
      "data-selected-slug",
      "mathcore",
    );
  });

  it("selects mapped list entries in the taxonomy wheel instead of the old detail page", () => {
    renderGenreList();
    fireEvent.click(screen.getByRole("button", { name: "Grid view" }));
    fireEvent.click(screen.getByRole("button", { name: /^Rock/ }));

    expect(screen.getByLabelText("Current location")).toHaveTextContent(
      "/genres?view=taxonomy&genre=rock",
    );
    expect(
      screen.getByRole("button", { name: "Tree and wheel view" }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("genre-taxonomy-explorer")).toHaveAttribute(
      "data-selected-slug",
      "rock",
    );
  });

  it("prefills the Tags search and status from a link out of Labels", () => {
    useApiMock.mockImplementation(() => empty());

    renderGenreList(
      "/genres?view=tags&tagStatus=hybrid&tagQuery=factory-sound",
    );

    expect(screen.getByRole("searchbox", { name: "Search tags" })).toHaveValue(
      "factory-sound",
    );
    const urls = useApiMock.mock.calls
      .map(([url]) => url as string | null)
      .filter((url) => url?.startsWith("/api/genres/taxonomy/raw-tags?"));
    const last = new URL(urls[urls.length - 1] ?? "", "http://admin.test");
    expect(last.searchParams.get("q")).toBe("factory-sound");
    expect(last.searchParams.get("status")).toBe("hybrid");
  });

  it("opens the Scenes and Labels tabs from the URL", () => {
    useApiMock.mockImplementation(() => empty());

    renderGenreList("/genres?view=labels");

    expect(
      screen.getByRole("tab", { name: "Labels", selected: true }),
    ).toBeVisible();
    expect(screen.getByRole("tab", { name: "Scenes" })).toBeVisible();
  });

  it("keeps unmapped raw tags in the Tags tab without links to a genre page", () => {
    useApiMock.mockImplementation((url: string | null) =>
      url?.startsWith("/api/genres/taxonomy/raw-tags?")
        ? rawTagPage(rawTag("drone-metal", "Drone metal"))
        : empty(),
    );

    renderGenreList("/genres?view=tags");

    expect(
      screen.getByRole("heading", { level: 3, name: "Drone metal" }),
    ).toBeVisible();
    expect(screen.getByText("unmapped")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "Drone metal" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /Drone metal/ }),
    ).not.toBeInTheDocument();
  });

  it("keeps wheel selection in the URL so it can be shared or restored", () => {
    renderGenreList();
    fireEvent.click(screen.getByRole("button", { name: "Select Mathcore" }));

    expect(screen.getByLabelText("Current location")).toHaveTextContent(
      "/genres?view=taxonomy&genre=mathcore",
    );
  });

  it("places icon-only taxonomy controls in the page header and gives search the full panel width", () => {
    renderGenreList();

    const headerActions = screen.getByRole("group", {
      name: "Genre taxonomy controls",
    });
    expect(headerActions).toContainElement(
      screen.getByRole("button", { name: "Hide empty genres" }),
    );
    expect(headerActions).not.toHaveTextContent("Non-empty only");
    expect(headerActions.closest("header")).not.toBeNull();

    const search = screen.getByPlaceholderText("Filter genres...");
    expect(search.parentElement).toHaveClass("w-full");
    expect(search.parentElement).not.toHaveClass("max-w-xl");
  });

  it("uses the common mono numeric role for taxonomy health counts", () => {
    renderGenreList();
    for (const label of [
      "Needs mapping",
      "Orphan nodes",
      "No genre EQ",
      "Missing copy",
    ]) {
      const count = screen.getByText(label).parentElement?.querySelector("dd");
      expect(count).toHaveClass("font-mono", "font-normal", "tabular-nums");
      expect(count).not.toHaveClass("font-display", "font-semibold");
    }
  });

  it("keeps Sound Intelligence above the taxonomy content in both views", () => {
    renderGenreList();

    const soundIntelligence = screen.getByRole("region", {
      name: "Genre EQ coverage and taxonomy health",
    });
    const soundIntelligenceHeading = soundIntelligence.querySelector("h2");
    expect(soundIntelligenceHeading).toHaveTextContent(/sound intelligence/i);
    expect(soundIntelligenceHeading).not.toHaveTextContent(/^01/);
    const taxonomy = screen.getByRole("heading", { name: "Genre taxonomy" });
    expect(
      soundIntelligence.compareDocumentPosition(taxonomy) & 4,
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Grid view" }));
    expect(
      soundIntelligence.compareDocumentPosition(taxonomy) & 4,
    ).toBeTruthy();
  });

  it("uses gray MonoLabels and the Listen hover recipe for EQ coverage rows", () => {
    renderGenreList();

    const label = screen.getByText("Direct genre EQ");
    const sourceRow = label.closest(".group");
    expect(label).toHaveClass(
      "crate-mono-label",
      "text-text-subtle",
      "uppercase",
      "group-hover:text-accent-action-hi",
    );
    expect(screen.getByText("4 · 33%")).toHaveClass(
      "crate-mono-label",
      "text-text-subtle",
      "uppercase",
      "group-hover:text-accent-action-hi",
    );
    expect(sourceRow).toHaveClass("hover:bg-[var(--hover-bg)]");
    expect(sourceRow?.className).not.toMatch(/hover:border-accent/);
    expect(label.closest(".divide-y")).toBeNull();
  });

  it("shows actionable listening priorities without an effective genre preset", async () => {
    const user = userEvent.setup();
    renderGenreList();

    expect(
      screen.getByRole("region", { name: "Listening-led genre EQ priorities" }),
    ).toHaveTextContent("Most listened without genre EQ");
    expect(
      screen.getByRole("button", { name: "Review Grime genre" }),
    ).toHaveTextContent("31.5 weighted plays");
    expect(screen.getByText("Inherited genre EQ")).toBeVisible();

    await user.click(
      screen.getByRole("button", { name: "Review Grime genre" }),
    );
    expect(screen.getByLabelText("Current location")).toHaveTextContent(
      "/genres?view=taxonomy&genre=grime",
    );
  });

  it("opens taxonomy maintenance from the shared page header", async () => {
    renderGenreList();
    const user = userEvent.setup();

    const maintenanceButton = screen.getByRole("button", {
      name: "Taxonomy maintenance",
    });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    await user.click(maintenanceButton);
    const maintenance = screen.getByRole("menu");
    expect(maintenance).toBeVisible();
    expect(maintenance.querySelectorAll('[role="group"]')).toHaveLength(3);
    for (const section of ["External sources", "Taxonomy curation", "Index"]) {
      expect(screen.getByText(section)).toHaveClass("crate-mono-label");
    }
    expect(
      screen.getByRole("menuitem", { name: "Sync MusicBrainz" }),
    ).toBeVisible();
    expect(
      screen.getByRole("menuitem", { name: "Enrich descriptions" }),
    ).toBeVisible();
    expect(
      screen.getByRole("menuitem", { name: "Infer taxonomy" }),
    ).toBeVisible();
    expect(
      screen.getByRole("menuitem", { name: "Build proposal with AI" }),
    ).toBeVisible();
    expect(
      screen.getByRole("menuitem", { name: "Clean invalid nodes" }),
    ).toBeVisible();
    expect(
      screen.getByRole("menuitem", { name: "Re-index genres" }),
    ).toBeVisible();
    expect(
      screen.queryByRole("heading", { name: "Taxonomy maintenance" }),
    ).not.toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it.each([
    [
      "Infer taxonomy",
      "Inferring taxonomy…",
      "taxonomy-inference",
      "reasoning",
      "twins",
    ],
    [
      "Build proposal with AI",
      "Building AI proposal…",
      "taxonomy-proposal",
      "background",
      "spiral",
    ],
  ])(
    "shows the thinking orb on the %s maintenance action while it runs",
    async (idleName, runningName, kind, state, variant) => {
      apiMock.mockReturnValue(new Promise(() => undefined));
      renderGenreList();
      const user = userEvent.setup();
      const open = () =>
        user.click(
          screen.getByRole("button", { name: "Taxonomy maintenance" }),
        );

      await open();
      const idle = screen.getByRole("menuitem", { name: idleName });
      expect(
        idle.querySelector('[data-admin-ux="ai-thinking-orb"]'),
      ).toHaveAttribute("data-ai-orb-phase", "idle");
      await user.click(idle);

      await user.keyboard("{Escape}");
      await open();
      const running = await screen.findByRole("menuitem", {
        name: runningName,
      });
      expect(running).toHaveAttribute("aria-disabled", "true");
      expect(running.style.opacity).toBe("1");
      const orb = running.querySelector('[data-admin-ux="ai-thinking-orb"]');
      expect(orb).toHaveAttribute("data-ai-orb-kind", kind);
      expect(orb).toHaveAttribute("data-ai-orb-state", state);
      expect(orb).toHaveAttribute("data-ai-orb-variant", variant);
      // Enrich descriptions queues no model, so it never shows an orb.
      expect(
        screen
          .getByRole("menuitem", { name: "Enrich descriptions" })
          .querySelector('[data-admin-ux="ai-thinking-orb"]'),
      ).toBeNull();
    },
  );

  it("applies Hide empty genres to canonical genres in grid view", () => {
    useApiMock.mockImplementation((url: string | null) =>
      url === "/api/genres/taxonomy/tree"
        ? taxonomyTree(
            taxonomyNode("rock", "Rock"),
            taxonomyNode("empty-ambient", "Empty ambient", {
              artist_count: 0,
              album_count: 0,
            }),
          )
        : empty(),
    );

    renderGenreList();
    fireEvent.click(screen.getByRole("button", { name: "Grid view" }));
    expect(screen.getByText("Empty ambient")).toBeVisible();
    expect(screen.getByText("Rock")).toBeVisible();
    expect(screen.getByText("2 canonical genres")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Hide empty genres" }));

    expect(screen.queryByText("Empty ambient")).not.toBeInTheDocument();
    expect(screen.getByText("Rock")).toBeVisible();
    expect(screen.getByText("1 canonical genres")).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Show empty genres" }),
    ).toHaveAttribute("aria-pressed", "true");
  });

  it("sets a facet manually for an unmapped tag when AI is not configured", async () => {
    const user = userEvent.setup();
    useApiMock.mockImplementation((url: string | null) =>
      url?.startsWith("/api/genres/taxonomy/raw-tags?")
        ? rawTagPage(rawTag("instrumental", "Instrumental"))
        : empty(),
    );

    renderGenreList("/genres?view=tags");
    expect(
      screen.queryByRole("button", { name: "Infer taxonomy for Instrumental" }),
    ).not.toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "Set facet for Instrumental" }),
    );

    expect(
      await screen.findByRole("heading", {
        name: "Set Instrumental as a facet",
      }),
    ).toBeVisible();
    expect(apiMock).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox", { name: /facet value/i })).toHaveValue(
      "Instrumental",
    );
    await user.click(screen.getByRole("combobox", { name: /dimension/i }));
    await user.click(screen.getByRole("option", { name: "Vocals" }));
    await user.click(screen.getByRole("button", { name: "Save facet" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/api/genres/taxonomy/raw-tags/instrumental/classification",
        "PUT",
        {
          classification: "facet",
          facets: [{ dimension: "vocals", name: "Instrumental" }],
        },
      ),
    );
  });

  it("ignores an unmapped tag and restores an ignored one from its row", async () => {
    const user = userEvent.setup();
    const refetch = vi.fn();
    useApiMock.mockImplementation((url: string | null) =>
      url?.startsWith("/api/genres/taxonomy/raw-tags?")
        ? {
            ...rawTagPage(
              rawTag("live", "Live"),
              rawTag("seen-live", "Seen live", {
                classification: "ignore",
                status: "ignored",
              }),
            ),
            refetch,
          }
        : empty(),
    );

    renderGenreList("/genres?view=tags");
    await user.click(screen.getByRole("button", { name: "Ignore Live" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/api/genres/taxonomy/raw-tags/live/classification",
        "PUT",
        { classification: "ignore", facets: [] },
      ),
    );
    expect(refetch).toHaveBeenCalled();

    await user.click(
      screen.getByRole("button", { name: "Restore as unmapped" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenLastCalledWith(
        "/api/genres/taxonomy/raw-tags/seen-live/classification",
        "PUT",
        { classification: "genre", facets: [] },
      ),
    );
  });

  it("infers a facet with AI and reviews the proposal before applying it", async () => {
    const user = userEvent.setup();
    useActionLLMStatusMock.mockReturnValue({ available: true });
    useApiMock.mockImplementation((url: string | null) =>
      url?.startsWith("/api/genres/taxonomy/raw-tags?")
        ? rawTagPage(rawTag("instrumental", "Instrumental"))
        : empty(),
    );
    apiMock.mockImplementation(async (path: string) =>
      path.endsWith("/proposal?facet_intent=true")
        ? { task_id: "facet-job" }
        : { ok: true },
    );
    waitForTaskMock.mockResolvedValue({
      status: "completed",
      result: {
        ok: true,
        slug: "instrumental",
        source_kind: "raw_genre",
        recommended_action: "classify_facet",
        description: "",
        aliases: [],
        relations: [],
        facets: [
          {
            dimension: "vocals",
            name: "Instrumental music",
            slug: "instrumental-music",
          },
        ],
        reasoning: "The tag describes the absence of vocals.",
      },
    });

    renderGenreList("/genres?view=tags");
    await user.click(
      screen.getByRole("button", { name: "Infer facet for Instrumental" }),
    );

    expect(
      await screen.findByRole("heading", {
        name: "AI proposal · Instrumental",
      }),
    ).toBeVisible();
    expect(apiMock).toHaveBeenCalledWith(
      "/api/genres/taxonomy/instrumental/proposal?facet_intent=true",
      "POST",
      undefined,
      { signal: undefined },
    );
    expect(waitForTaskMock).toHaveBeenCalledWith(
      "facet-job",
      180_000,
      undefined,
    );
    expect(screen.getByText("Classify as a facet")).toBeVisible();
    expect(screen.getByText("vocals · Instrumental music")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Apply proposal" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenLastCalledWith(
        "/api/genres/taxonomy/instrumental/proposal/apply",
        "POST",
        expect.objectContaining({
          source_kind: "raw_genre",
          recommended_action: "classify_facet",
          facets: [{ dimension: "vocals", name: "Instrumental music" }],
        }),
      ),
    );
  });

  it("falls back to the manual facet dialog when AI facet inference fails", async () => {
    const user = userEvent.setup();
    useActionLLMStatusMock.mockReturnValue({ available: true });
    useApiMock.mockImplementation((url: string | null) =>
      url?.startsWith("/api/genres/taxonomy/raw-tags?")
        ? rawTagPage(rawTag("instrumental", "Instrumental"))
        : empty(),
    );
    apiMock.mockResolvedValue({ task_id: "facet-job" });
    waitForTaskMock.mockResolvedValue({ status: "failed", error: "LLM down" });

    renderGenreList("/genres?view=tags");
    await user.click(
      screen.getByRole("button", { name: "Infer facet for Instrumental" }),
    );

    expect(
      await screen.findByRole("heading", {
        name: "Set Instrumental as a facet",
      }),
    ).toBeVisible();
    expect(
      screen.queryByRole("heading", { name: "AI proposal · Instrumental" }),
    ).not.toBeInTheDocument();
  });

  it("shows taxonomy inference only when configured and reviews raw-tag proposals before applying", async () => {
    const user = userEvent.setup();
    useActionLLMStatusMock.mockReturnValue({ available: true });
    useApiMock.mockImplementation((url: string | null) =>
      url?.startsWith("/api/genres/taxonomy/raw-tags?")
        ? rawTagPage(rawTag("dream-pop", "Dream pop"))
        : empty(),
    );
    apiMock.mockImplementation(async (path: string) =>
      path.endsWith("/proposal") ? { task_id: "proposal-job" } : { ok: true },
    );
    waitForTaskMock.mockResolvedValue({
      status: "completed",
      result: {
        ok: true,
        slug: "dream-pop",
        name: "Dream pop",
        source_kind: "raw_genre",
        recommended_action: "classify_facet",
        description: "",
        aliases: [],
        relations: [],
        facets: [{ dimension: "mood", slug: "dreamy", name: "Dreamy" }],
        reasoning: "The tag describes a mood rather than a taxonomy genre.",
      },
    });

    renderGenreList("/genres?view=tags");
    await user.click(
      screen.getByRole("button", { name: "Infer taxonomy for Dream pop" }),
    );

    expect(
      await screen.findByRole("heading", {
        name: "AI proposal · Dream pop",
      }),
    ).toBeVisible();
    expect(apiMock).toHaveBeenCalledWith(
      "/api/genres/taxonomy/dream-pop/proposal",
      "POST",
      undefined,
      { signal: undefined },
    );
    expect(screen.getByText("Classify as a facet")).toBeVisible();
    expect(screen.getByText("mood · Dreamy")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Apply proposal" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/api/genres/taxonomy/dream-pop/proposal/apply",
        "POST",
        expect.objectContaining({
          source_kind: "raw_genre",
          recommended_action: "classify_facet",
          facets: [{ dimension: "mood", name: "Dreamy" }],
        }),
      ),
    );
  });

  it.each([
    [
      "Infer facet for Dream pop",
      "Inferring facet for Dream pop",
      "searching",
      "lighthouse",
    ],
    [
      "Infer taxonomy for Dream pop",
      "Inferring taxonomy for Dream pop",
      "reasoning",
      "twins",
    ],
  ])(
    "shows the thinking orb on %s while the model runs",
    async (idleName, runningName, orbState, orbVariant) => {
      const user = userEvent.setup();
      useActionLLMStatusMock.mockReturnValue({ available: true });
      useApiMock.mockImplementation((url: string | null) =>
        url?.startsWith("/api/genres/taxonomy/raw-tags?")
          ? rawTagPage(rawTag("dream-pop", "Dream pop"))
          : empty(),
      );
      apiMock.mockResolvedValue({ task_id: "proposal-job" });
      waitForTaskMock.mockReturnValue(new Promise(() => undefined));

      renderGenreList("/genres?view=tags");
      const idle = screen.getByRole("button", { name: idleName });
      // At rest the control wears the idle orb, not a robot or tag glyph.
      const idleOrb = idle.querySelector('[data-admin-ux="ai-thinking-orb"]');
      expect(idleOrb).toHaveAttribute("data-ai-orb-state", "idle");
      expect(idleOrb).toHaveAttribute("data-ai-orb-variant", "blink");
      expect(idle.querySelectorAll("svg")).toHaveLength(1);
      await user.click(idle);

      const running = await screen.findByRole("button", { name: runningName });
      expect(running).toBeDisabled();
      expect(running).toHaveAttribute("aria-busy", "true");
      expect(running.style.opacity).toBe("1");
      // The orb's own svg replaces the idle glyph; no second icon remains.
      expect(running.querySelectorAll("svg")).toHaveLength(1);
      expect(
        running.querySelector('[data-admin-ux="ai-thinking-orb"] svg'),
      ).not.toBeNull();
      const orb = running.querySelector('[data-admin-ux="ai-thinking-orb"]');
      expect(orb).toHaveAttribute("data-ai-orb-state", orbState);
      expect(orb).toHaveAttribute("data-ai-orb-variant", orbVariant);
      expect(
        screen.getByRole("button", { name: "Ignore Dream pop" }),
      ).toBeDisabled();
    },
  );

  it("falls back to the canonical grid when the wheel API lacks core taxonomy data", () => {
    renderGenreList();

    fireEvent.click(
      screen.getByRole("button", { name: "Simulate unsupported wheel" }),
    );

    expect(screen.getByRole("button", { name: "Grid view" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(
      screen.getByText(
        "Showing canonical genres in the grid until the taxonomy wheel is available.",
      ),
    ).toBeVisible();
    expect(
      screen.queryByTestId("genre-taxonomy-explorer"),
    ).not.toBeInTheDocument();
  });

  it("keeps the Genres heading and a retry action when its first load fails", async () => {
    const refetch = vi.fn();
    useApiMock.mockImplementation((url: string | null) =>
      url === "/api/genres"
        ? { data: null, loading: false, error: "offline", refetch }
        : { data: null, loading: false, error: null, refetch: vi.fn() },
    );

    renderGenreList();

    expect(
      screen.getByRole("heading", { level: 1, name: "Genres" }),
    ).toBeVisible();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Could not load the genre catalog.");
    expect(
      screen.queryByText(/Showing the last successful results/),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("renders the header without Sound intelligence when health data is partial", () => {
    useApiMock.mockImplementation((url: string | null) =>
      url === "/api/genres/sound-intelligence/health"
        ? {
            data: { eq: { total_genres: 3, sources: [] } },
            loading: false,
            error: null,
            refetch: vi.fn(),
          }
        : empty(),
    );

    renderGenreList();

    const counts = screen.getByLabelText("Genre taxonomy counts");
    expect(counts).toHaveTextContent("… taxonomy nodes");
    expect(counts).toHaveTextContent("… unmapped tags");
    expect(
      screen.queryByRole("region", {
        name: "Genre EQ coverage and taxonomy health",
      }),
    ).not.toBeInTheDocument();
  });

  it("offers a clear-search action when the genre filter has no matches", () => {
    useApiMock.mockImplementation((url: string | null) =>
      url === "/api/genres/taxonomy/tree"
        ? taxonomyTree(taxonomyNode("mathcore", "Mathcore"))
        : empty(),
    );

    renderGenreList();
    fireEvent.click(screen.getByRole("button", { name: "Grid view" }));
    fireEvent.change(screen.getByPlaceholderText("Filter genres..."), {
      target: { value: "ambient" },
    });

    expect(
      screen.getByRole("heading", {
        name: "No canonical genres match this search",
      }),
    ).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Clear filter" }));
    expect(screen.getByText("Mathcore")).toBeVisible();
  });
});

describe("Genres facets pane", () => {
  it("shows approved artist assignments separately from editable hybrid tag rules", async () => {
    const user = userEvent.setup();
    const origin = { dimension: "origin", slug: "basildon", name: "Basildon" };
    const artist = {
      kind: "artist",
      slug: "basildon-band",
      name: "Basildon Band",
      artist_id: 42,
      artist_slug: "basildon-band",
      canonical_slug: null,
      canonical_name: null,
      facets: [origin],
      revision: "b".repeat(64),
    };
    useApiMock.mockImplementation((path: string | null) => ({
      data:
        path == null
          ? null
          : path.includes("/origin/basildon/sources")
            ? { items: [artist], next_offset: null }
            : {
                dimensions: ["origin"],
                items: [{ ...origin }],
                next_offset: null,
              },
      refetch: vi.fn(),
      loading: false,
      error: null,
    }));

    renderGenrePage("/genres?view=facets");
    await user.click(
      screen.getByRole("button", { name: "Select origin: basildon" }),
    );

    const artistLink = screen.getByRole("link", { name: "Open Basildon Band" });
    expect(artistLink).toHaveAttribute("href", "/artists/basildon-band");
    expect(screen.getByText("0 sources")).toBeVisible();
    expect(screen.queryByText("NaN sources")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Edit facets for Basildon Band" }),
    ).not.toBeInTheDocument();
  });

  it("opens a hybrid assignment and sends only that source's reviewed facets", async () => {
    const user = userEvent.setup();
    const era = { dimension: "era", slug: "1980s", name: "1980s" };
    const scene = { dimension: "scene", slug: "diy", name: "DIY" };
    const hybrid = {
      slug: "80s-hardcore",
      name: "80s hardcore",
      kind: "hybrid",
      canonical_slug: "hardcore-punk",
      canonical_name: "hardcore punk",
      facets: [era, scene],
      revision: "a".repeat(64),
    };
    useApiMock.mockImplementation((path: string | null) => ({
      data:
        path == null
          ? null
          : path.includes("/era/1980s/sources") ||
              path?.includes("facet-sources?kind=hybrid")
            ? { items: [hybrid], next_offset: null }
            : {
                dimensions: ["era", "scene"],
                items: [{ ...era, artist_count: 0, hybrid_count: 1 }],
                next_offset: null,
              },
      refetch: vi.fn(),
      loading: false,
      error: null,
    }));
    apiMock.mockResolvedValue({});
    renderGenrePage("/genres?view=facets&genre=hardcore-punk");

    await user.click(screen.getByRole("button", { name: "Select era: 1980s" }));
    expect(
      screen.getByText("Hybrid mapping · mapped to hardcore punk"),
    ).toBeVisible();
    await user.click(
      screen.getByRole("button", { name: "Edit facets for 80s hardcore" }),
    );
    expect(
      screen.getByText(
        "When an artist has this original tag, the profile receives hardcore punk and the assigned facet values.",
      ),
    ).toBeVisible();
    const save = screen.getByRole("button", { name: "Save decomposition" });
    expect(save).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Remove scene: diy" }));
    expect(
      screen.getByRole("button", { name: "Remove era: 1980s" }),
    ).toBeDisabled();
    await user.click(save);

    expect(apiMock).toHaveBeenCalledWith(
      "/api/genres/taxonomy/raw-tags/80s-hardcore/classification",
      "PUT",
      {
        classification: "hybrid",
        expected_revision: hybrid.revision,
        facets: [{ dimension: "era", name: "1980s" }],
      },
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(screen.getByLabelText("Current location")).toHaveTextContent(
      /view=facets.*facet=era(%3A|:)1980s/,
    );
  });
});

it("Genres Scenes tab lists entities from the API", () => {
  useApiMock.mockImplementation((url: string) => ({
    data: url?.startsWith("/api/scenes?")
      ? {
          items: [
            {
              slug: "kent",
              name: "Kent Session",
              kind: "collective",
              reviewed: true,
              source: "seed",
              artist_count: 2,
            },
          ],
          total: 1,
        }
      : null,
    loading: false,
    error: null,
    refetch: vi.fn(),
  }));
  renderGenrePage("/genres?view=scenes");
  expect(screen.getByText("Kent Session")).toBeInTheDocument();
});
