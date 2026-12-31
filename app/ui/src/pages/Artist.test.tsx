import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Route, Routes, useLocation } from "react-router";
import type { ReactNode } from "react";

import { renderWithAdminProviders } from "@/test/render-with-admin-providers";

const {
  mockUseApi,
  mockArtistEnrichment,
  mockOverview,
  mockHero,
  mockBioDialog,
  mockStats,
} = vi.hoisted(() => ({
  mockUseApi: vi.fn(),
  mockArtistEnrichment: vi.fn(),
  mockOverview: vi.fn(),
  mockHero: vi.fn(),
  mockBioDialog: vi.fn(),
  mockStats: vi.fn(),
}));

import {
  Artist,
  MergeArtistDialog,
  refreshArtistProbableSetlist,
} from "./Artist";

vi.mock("@/lib/api", () => ({
  api: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: {
    error: vi.fn(),
    success: vi.fn(),
  },
}));

vi.mock("@/hooks/use-api", () => ({
  useApi: mockUseApi,
}));

vi.mock("@/hooks/use-artist-data", () => ({
  useTopTracks: () => [],
  useArtistEnrichment: mockArtistEnrichment,
}));

vi.mock("@/lib/tasks", () => ({
  waitForTask: vi.fn(),
}));

const llm = vi.hoisted(() => ({ available: true }));
vi.mock("@/hooks/use-llm", () => ({
  useActionLLMStatus: () => ({ available: llm.available }),
}));

vi.mock("@/components/artist/ArtistHeroSection", () => ({
  ArtistHeroSection: (props: Record<string, unknown>) => {
    mockHero(props);
    return null;
  },
}));

vi.mock("@/components/artist/ArtistMetadataEditor", () => ({
  ArtistMetadataEditor: () => null,
}));
vi.mock("@/components/artist/MusicBrainzArtistConfirmDialog", () => ({
  MusicBrainzArtistConfirmDialog: (props: {
    open: boolean;
    onConfirmed: (mbid: string) => void;
  }) =>
    props.open ? (
      <button onClick={() => props.onConfirmed("chosen-mbid")}>
        Confirm MusicBrainz artist
      </button>
    ) : null,
}));
vi.mock("@/components/artist/ArtistBioResearchDialog", () => ({
  ArtistBioResearchDialog: (props: {
    onApply: (bio: string) => Promise<void>;
  }) => {
    mockBioDialog(props);
    return null;
  },
}));

vi.mock("@/components/artist/ArtistRepairDialog", () => ({
  ArtistRepairDialog: () => null,
}));

vi.mock("@/components/artist/ArtistDiscographySection", () => ({
  ArtistDiscographySection: () => null,
}));

vi.mock("@/components/artist/ArtistLoadingState", () => ({
  ArtistLoadingState: () => null,
}));

vi.mock("@/components/artist/ArtistOverviewSection", () => ({
  ArtistOverviewSection: (props: Record<string, unknown>) => {
    mockOverview(props);
    return <div data-testid="artist-overview" />;
  },
}));

vi.mock("@/components/artist/ArtistSetlistSection", () => ({
  ArtistSetlistSection: () => null,
}));

vi.mock("@/components/artist/ArtistShowsSection", () => ({
  ArtistShowsSection: () => null,
}));

vi.mock("@/components/artist/ArtistSimilarSection", () => ({
  ArtistSimilarSection: () => null,
}));

vi.mock("@/components/artist/ArtistStatsSection", () => ({
  ArtistStatsSection: (props: Record<string, unknown>) => {
    mockStats(props);
    return null;
  },
}));

vi.mock("@/components/artist/ArtistTopTracksSection", () => ({
  ArtistTopTracksSection: () => null,
}));

vi.mock("@/components/artist/ArtistTabsNav", () => ({
  ArtistTabsNav: ({
    children,
    onChange,
  }: {
    children: ReactNode;
    onChange: (value: string) => void;
  }) => (
    <>
      <button onClick={() => onChange("stats")}>Open stats test tab</button>
      {children}
    </>
  ),
}));

vi.mock("@/components/artist/artistPageData", () => ({
  buildArtistTabs: () => [],
  buildArtistTags: () => [],
  buildExternalLinks: () => [],
  buildMergedSimilarArtists: () => [],
  computePopularityScore: () => 0,
}));

vi.mock("@/lib/system-playlist-blueprints", () => ({
  createSystemPlaylistFromBlueprint: vi.fn(),
}));

import { api } from "@/lib/api";
import { waitForTask } from "@/lib/tasks";
import { toast } from "sonner";

const mockApi = vi.mocked(api);
const mockWaitForTask = vi.mocked(waitForTask);

beforeEach(() => {
  vi.clearAllMocks();
  llm.available = true;
  mockArtistEnrichment.mockReturnValue({
    enrichment: null,
    loading: false,
    refetch: vi.fn(),
  });
  mockUseApi.mockReturnValue({
    data: null,
    loading: false,
    error: null,
    refetch: vi.fn(),
  });
  mockApi.mockResolvedValue({
    artists: [
      {
        id: 22,
        entity_uid: "target-artist",
        slug: "target-artist",
        name: "Target Artist",
      },
    ],
  });
});

describe("Artist page load state", () => {
  it("supplies the complete artist and library data to the consolidated Overview", async () => {
    const enrichment = {
      musicbrainz: {
        area: "Toronto",
        country: "CA",
        members: [{ name: "Member" }],
      },
      lastfm: { listeners: 123, playcount: 456 },
      spotify: { followers: 789, popularity: 30 },
    };
    mockArtistEnrichment.mockReturnValue({
      enrichment,
      loading: false,
      refetch: vi.fn(),
    });
    mockUseApi.mockImplementation((url: string | null) => ({
      data:
        url === "/api/artist-slugs/artist"
          ? {
              id: 7,
              slug: "artist",
              name: "Artist",
              bio: "Biography",
              albums: [
                { name: "One", tracks: 4, size_mb: 100 },
                { name: "Two", tracks: 8, size_mb: 200 },
              ],
            }
          : null,
      loading: false,
      error: null,
      refetch: vi.fn(),
    }));
    renderWithAdminProviders(
      <Routes>
        <Route path="/artists/:artistSlug" element={<Artist />} />
      </Routes>,
      { route: "/artists/artist#about" },
    );
    await waitFor(() =>
      expect(mockOverview).toHaveBeenCalledWith(
        expect.objectContaining({
          bioText: "Biography",
          musicbrainz: enrichment.musicbrainz,
          lastfm: enrichment.lastfm,
          spotify: enrichment.spotify,
          albumCount: 2,
          totalTracks: 12,
          totalSizeMb: 300,
        }),
      ),
    );
    expect(screen.getByTestId("artist-overview")).toBeInTheDocument();
  });

  it("loads an artist whose slug is all digits by slug, not as a database ID", async () => {
    renderWithAdminProviders(
      <Routes>
        <Route path="/artists/:artistSlug" element={<Artist />} />
      </Routes>,
      { route: "/artists/311" },
    );

    await waitFor(() => {
      expect(mockUseApi).toHaveBeenCalledWith("/api/artist-slugs/311");
    });
    expect(mockUseApi).not.toHaveBeenCalledWith("/api/artists/311");
  });

  it("shows a retryable error when the artist request fails", async () => {
    const refetch = vi.fn();
    mockUseApi.mockImplementation((url: string | null) => ({
      data: null,
      loading: false,
      error: url ? "network error" : null,
      refetch,
    }));

    renderWithAdminProviders(
      <Routes>
        <Route path="/artists/:artistSlug" element={<Artist />} />
      </Routes>,
      { route: "/artists/camel" },
    );

    expect(
      screen.getByText(
        "This artist could not be loaded. Try again or return to Browse.",
      ),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("distinguishes an absent artist from a failed request", () => {
    renderWithAdminProviders(
      <Routes>
        <Route path="/artists/:artistSlug" element={<Artist />} />
      </Routes>,
      { route: "/artists/missing-artist" },
    );

    expect(
      screen.getByRole("heading", { name: "Artist not found" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Browse artists" }),
    ).toHaveAttribute("href", "/browse");
  });
});

describe("MergeArtistDialog", () => {
  it("searches artists and returns the selected canonical artist", async () => {
    const onMerge = vi.fn();
    render(
      <MergeArtistDialog
        open
        currentArtistId={12}
        currentArtistName="Source Artist"
        busy={false}
        onOpenChange={vi.fn()}
        onMerge={onMerge}
      />,
    );

    await userEvent.type(screen.getByRole("searchbox"), "target");

    const result = await screen.findByText("Target Artist");
    const resultButton = result.closest("button");
    expect(resultButton).toHaveClass("hover:text-accent-action-hi");
    expect(resultButton).not.toHaveClass("hover:bg-accent-action/8");
    expect(resultButton).not.toHaveClass("text-white/88");

    await userEvent.click(screen.getByText("Target Artist"));

    await waitFor(() => {
      expect(mockApi).toHaveBeenCalledWith("/api/search?q=target&limit=12");
    });
    expect(onMerge).toHaveBeenCalledWith(
      expect.objectContaining({
        id: 22,
        name: "Target Artist",
      }),
    );
  });
});

describe("refreshArtistProbableSetlist", () => {
  it("waits for the task and refetches enrichment", async () => {
    const refreshed = {
      setlist: {
        probable_setlist: [{ title: "New Song", frequency: 1, play_count: 3 }],
      },
    };
    const refetch = vi.fn().mockResolvedValue(refreshed);
    mockApi.mockResolvedValueOnce({
      task_id: "setlist-task",
      status: "queued",
    });
    mockWaitForTask.mockResolvedValueOnce({
      status: "completed",
      result: { status: "ready", songs: 1 },
    });

    const result = await refreshArtistProbableSetlist(
      { artistId: 42, artistEntityUid: "artist-uid" },
      refetch,
    );

    expect(mockApi).toHaveBeenCalledWith(
      "/api/artists/by-entity/artist-uid/probable-setlist/refresh",
      "POST",
    );
    expect(mockWaitForTask).toHaveBeenCalledWith("setlist-task", 120000);
    expect(refetch).toHaveBeenCalledOnce();
    expect(result).toEqual({ enrichment: refreshed, status: "ready" });
  });

  it("does not refetch when the refresh task fails", async () => {
    const refetch = vi.fn();
    mockApi.mockResolvedValueOnce({
      task_id: "setlist-task",
      status: "queued",
    });
    mockWaitForTask.mockResolvedValueOnce({
      status: "failed",
      error: "Setlist.fm rate limit exceeded",
    });

    await expect(
      refreshArtistProbableSetlist({ artistId: 42 }, refetch),
    ).rejects.toThrow("Setlist.fm rate limit exceeded");
    expect(refetch).not.toHaveBeenCalled();
  });
});

it("enables analysis for a capable non-admin role", async () => {
  mockUseApi.mockImplementation((url: string | null) => ({
    data:
      url === "/api/artist-slugs/camel"
        ? { id: 7, name: "Camel", slug: "camel", albums: [] }
        : null,
    loading: false,
    error: null,
    refetch: vi.fn(),
  }));
  await act(async () => {
    renderWithAdminProviders(
      <Routes>
        <Route path="/artists/:artistSlug" element={<Artist />} />
      </Routes>,
      {
        route: "/artists/camel",
        auth: {
          isAdmin: false,
          hasCapability: (cap) => cap === "library.analysis.manage",
        },
      },
    );
  });
  expect(mockHero).toHaveBeenLastCalledWith(
    expect.objectContaining({ canAnalyze: true, canEditMetadata: false }),
  );
});

it("persists the Overview biography proposal before refetch and displays canonical saved text over old provider prose", async () => {
  let completeSave!: (value: Awaited<ReturnType<typeof waitForTask>>) => void;
  const saved = new Promise<Awaited<ReturnType<typeof waitForTask>>>(
    (resolve) => {
      completeSave = resolve;
    },
  );
  mockApi.mockResolvedValue({ task_id: "save-reviewed-bio" });
  mockWaitForTask.mockReturnValue(saved);
  let canonicalBio = "Old canonical biography";
  const refetch = vi.fn();
  mockArtistEnrichment.mockReturnValue({
    enrichment: { lastfm: { bio: "Old provider biography" } },
    loading: false,
    refetch: vi.fn(),
  });
  mockUseApi.mockImplementation((url: string | null) => ({
    data:
      url === "/api/artist-slugs/artist"
        ? {
            id: 7,
            entity_uid: "artist-uid",
            slug: "artist",
            name: "Artist",
            bio: canonicalBio,
            albums: [],
          }
        : null,
    loading: false,
    error: null,
    refetch,
  }));
  const routes = (
    <Routes>
      <Route path="/artists/:artistSlug" element={<Artist />} />
    </Routes>
  );
  const { unmount } = renderWithAdminProviders(routes, {
    route: "/artists/artist",
  });
  await waitFor(() => expect(mockBioDialog).toHaveBeenCalled());
  const proposal = "Reviewed canonical biography";
  const { onApply } = mockBioDialog.mock.lastCall![0] as {
    onApply: (bio: string) => Promise<void>;
  };
  const applying = onApply(proposal);
  await waitFor(() =>
    expect(mockWaitForTask).toHaveBeenCalledWith("save-reviewed-bio", 60000),
  );
  expect(refetch).not.toHaveBeenCalled();
  await act(async () => {
    canonicalBio = proposal;
    completeSave({ status: "completed", result: { changed_fields: ["bio"] } });
    await applying;
  });
  expect(mockApi).toHaveBeenCalledWith(
    "/api/artists/by-entity/artist-uid/metadata",
    "PUT",
    { bio: proposal },
  );
  expect(refetch).toHaveBeenCalledTimes(1);
  unmount();
  renderWithAdminProviders(routes, { route: "/artists/artist" });
  await waitFor(() =>
    expect(mockOverview).toHaveBeenLastCalledWith(
      expect.objectContaining({ bioText: proposal }),
    ),
  );
});

it("passes the loaded catalogue identity to Stats without another catalogue request", async () => {
  const albums = [
    {
      id: 44,
      entity_uid: "album-44",
      name: "Full catalogue album",
      year: "2004",
      tracks: 4,
      formats: ["FLAC"],
      size_mb: 100,
      has_cover: true,
    },
  ];
  mockUseApi.mockImplementation((url: string | null) => ({
    data:
      url === "/api/artist-slugs/camel"
        ? {
            id: 7,
            entity_uid: "artist-7",
            slug: "camel",
            name: "Camel",
            albums,
            total_tracks: 20,
            genre_profile: [{ name: "Rock", weight: 0.8 }],
          }
        : null,
    loading: false,
    error: null,
    refetch: vi.fn(),
  }));
  renderWithAdminProviders(
    <Routes>
      <Route path="/artists/:artistSlug" element={<Artist />} />
    </Routes>,
    { route: "/artists/camel" },
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Open stats test tab" }),
  );
  expect(mockStats).toHaveBeenLastCalledWith(
    expect.objectContaining({
      artistId: 7,
      artistEntityUid: "artist-7",
      catalogueAlbums: albums,
      totalTracks: 20,
      genreProfile: [{ name: "Rock", weight: 0.8 }],
    }),
  );
});

function mockFacetArtist() {
  const refetch = vi.fn();
  mockUseApi.mockImplementation((url: string | null) => ({
    data:
      url === "/api/artist-slugs/artist"
        ? {
            id: 7,
            entity_uid: "artist-uid",
            slug: "artist",
            name: "Artist",
            albums: [],
          }
        : null,
    loading: false,
    error: null,
    refetch,
  }));
  mockApi.mockImplementation(async (url: string) =>
    url.endsWith("/facets/infer") ? { task_id: "facet-task" } : {},
  );
  return refetch;
}

const inferredFacets = [
  {
    type: "scene",
    value: "east bay punk",
    confidence: "high",
    rationale: "Closely associated with the East Bay punk scene.",
  },
];
// Results from before the catalog carry no origin: their values are AI's.
const approvedInferredFacets = inferredFacets.map((facet) => ({
  ...facet,
  origin: "ai",
}));

type FacetTask = Awaited<ReturnType<typeof waitForTask>>;

async function startFacetInference() {
  renderWithAdminProviders(
    <Routes>
      <Route path="/artists/:artistSlug" element={<Artist />} />
    </Routes>,
    { route: "/artists/artist" },
  );
  await waitFor(() => expect(mockHero).toHaveBeenCalled());
  const { onInferFacets } = mockHero.mock.lastCall![0] as {
    onInferFacets: () => void;
  };
  act(() => onInferFacets());
}

const heroInferring = () =>
  (mockHero.mock.lastCall![0] as { inferringFacets: boolean }).inferringFacets;

describe("facet inference wait", () => {
  it("opens the review dialog at once with the 64 px orb, then shows the proposal", async () => {
    mockFacetArtist();
    let finish!: (task: FacetTask) => void;
    mockWaitForTask.mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    await startFacetInference();

    const orb = await screen.findByRole("img", {
      name: "Inferring facets for Artist",
    });
    expect(orb.closest('[data-admin-ux="ai-thinking-orb"]')).toHaveAttribute(
      "data-ai-orb-state",
      "searching",
    );
    expect(orb).toHaveAttribute("width", "64");
    expect(
      screen.getByText(
        "Reading the catalog. The model runs only if you refine.",
      ),
    ).toBeVisible();
    expect(heroInferring()).toBe(true);

    await act(async () =>
      finish({
        status: "completed",
        result: { facets: inferredFacets, summary: "" },
      } as FacetTask),
    );
    expect(screen.queryByRole("img", { name: /Inferring facets/ })).toBeNull();
    expect(screen.getByText("east bay punk")).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Approve facets" }),
    ).toBeEnabled();
    expect(heroInferring()).toBe(false);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("shows a failed inference inside the dialog and in a toast", async () => {
    mockFacetArtist();
    mockWaitForTask.mockResolvedValue({
      status: "failed",
      error: "Provider request could not be completed",
    } as FacetTask);
    await startFacetInference();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Provider request could not be completed",
    );
    expect(toast.error).toHaveBeenCalledWith(
      "Provider request could not be completed",
    );
    expect(screen.queryByRole("img", { name: /Inferring facets/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Approve facets" })).toBeNull();
  });

  it("does not reopen after being closed while waiting; a toast offers the review", async () => {
    mockFacetArtist();
    let finish!: (task: FacetTask) => void;
    mockWaitForTask.mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    await startFacetInference();
    await screen.findByRole("img", { name: "Inferring facets for Artist" });

    await userEvent.click(
      screen
        .getAllByRole("button", { name: "Close" })
        .find((button) => button.dataset.variant === "outline")!,
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // The task keeps running; the header action keeps its orb.
    expect(heroInferring()).toBe(true);

    await act(async () =>
      finish({
        status: "completed",
        result: { facets: inferredFacets, summary: "" },
      } as FacetTask),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(heroInferring()).toBe(false);
    expect(toast.success).toHaveBeenCalledWith(
      "Facet proposal ready for Artist",
      expect.objectContaining({
        action: expect.objectContaining({ label: "Review" }),
      }),
    );

    const [, options] = vi.mocked(toast.success).mock.lastCall! as unknown as [
      string,
      { action: { onClick: () => void } },
    ];
    act(() => options.action.onClick());
    expect(
      await screen.findByRole("dialog", { name: "Review facets for Artist" }),
    ).toBeVisible();
    expect(screen.getByText("east bay punk")).toBeVisible();
    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(
        "/api/artists/by-entity/artist-uid/facets/approve",
        "POST",
        { facets: approvedInferredFacets, task_id: "facet-task" },
      ),
    );
  });
});

it("approves an inferred facet proposal with the task that produced it", async () => {
  const refetch = vi.fn();
  mockUseApi.mockImplementation((url: string | null) => ({
    data:
      url === "/api/artist-slugs/artist"
        ? {
            id: 7,
            entity_uid: "artist-uid",
            slug: "artist",
            name: "Artist",
            albums: [],
          }
        : null,
    loading: false,
    error: null,
    refetch,
  }));
  const facets = [
    {
      type: "scene",
      value: "east bay punk",
      confidence: "high",
      rationale: "Closely associated with the East Bay punk scene.",
    },
  ];
  mockApi.mockImplementation(async (url: string) =>
    url.endsWith("/facets/infer") ? { task_id: "facet-task" } : {},
  );
  mockWaitForTask.mockResolvedValue({
    status: "completed",
    result: { facets, summary: "", abstained: false, model: "test-model" },
  } as Awaited<ReturnType<typeof waitForTask>>);

  renderWithAdminProviders(
    <Routes>
      <Route path="/artists/:artistSlug" element={<Artist />} />
    </Routes>,
    { route: "/artists/artist" },
  );
  await waitFor(() => expect(mockHero).toHaveBeenCalled());
  const { onInferFacets } = mockHero.mock.lastCall![0] as {
    onInferFacets: () => void;
  };
  act(() => onInferFacets());

  const approve = await screen.findByRole("button", { name: "Approve facets" });
  await userEvent.click(approve);

  await waitFor(() =>
    expect(mockApi).toHaveBeenCalledWith(
      "/api/artists/by-entity/artist-uid/facets/approve",
      "POST",
      {
        facets: facets.map((facet) => ({ ...facet, origin: "ai" })),
        task_id: "facet-task",
      },
    ),
  );
  expect(mockWaitForTask).toHaveBeenCalledWith("facet-task", 180000);
});

const catalogResult = {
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
    ],
    covered: ["origin"],
    missing: ["scene", "era"],
  },
  refine: null,
};

const refinedResult = {
  ...catalogResult,
  facets: [
    ...catalogResult.facets,
    {
      type: "scene",
      value: "basque rock",
      confidence: "medium",
      rationale: "Part of the Basque radical rock movement.",
      origin: "ai",
      unsupported: false,
    },
  ],
  model: "test-model",
  refine: ["scene", "era"],
};

describe("catalog-first facet review", () => {
  it("refines only on request and approves with the refine task and exact origins", async () => {
    mockFacetArtist();
    mockApi.mockImplementation(async (url: string, _method, body) => {
      if (!url.endsWith("/facets/infer")) return {};
      return body ? { task_id: "refine-task" } : { task_id: "facet-task" };
    });
    mockWaitForTask.mockImplementation(
      async (taskId: string) =>
        ({
          status: "completed",
          result: taskId === "refine-task" ? refinedResult : catalogResult,
        }) as FacetTask,
    );
    await startFacetInference();

    const refine = await screen.findByRole("button", {
      name: "Refine with AI",
    });
    // The catalog answered: nothing has asked the AI yet.
    const inferCalls = () =>
      mockApi.mock.calls.filter(([url]) => url.endsWith("/facets/infer"));
    expect(inferCalls()).toHaveLength(1);
    expect(mockApi).toHaveBeenCalledWith(
      "/api/artists/by-entity/artist-uid/facets/infer",
      "POST",
    );

    await userEvent.click(refine);
    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(
        "/api/artists/by-entity/artist-uid/facets/infer",
        "POST",
        { refine: ["scene", "era"] },
      ),
    );
    expect(inferCalls()).toHaveLength(2);
    expect(await screen.findByText("basque rock")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Refine with AI" })).toBeNull();

    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(
        "/api/artists/by-entity/artist-uid/facets/approve",
        "POST",
        {
          facets: [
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
          ],
          task_id: "refine-task",
        },
      ),
    );
  });

  it("keeps the catalog proposal when a refinement fails", async () => {
    mockFacetArtist();
    mockApi.mockImplementation(async (url: string, _method, body) => {
      if (!url.endsWith("/facets/infer")) return {};
      return body ? { task_id: "refine-task" } : { task_id: "facet-task" };
    });
    mockWaitForTask.mockImplementation(async (taskId: string) =>
      taskId === "refine-task"
        ? ({ status: "failed", error: "Provider unavailable" } as FacetTask)
        : ({ status: "completed", result: catalogResult } as FacetTask),
    );
    await startFacetInference();
    await userEvent.click(
      await screen.findByRole("button", { name: "Refine with AI" }),
    );
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith("Provider unavailable"),
    );
    expect(await screen.findByText("irun")).toBeVisible();
    await userEvent.click(
      screen.getByRole("button", { name: "Approve facets" }),
    );
    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(
        "/api/artists/by-entity/artist-uid/facets/approve",
        "POST",
        expect.objectContaining({ task_id: "facet-task" }),
      ),
    );
  });

  it("shows a refused approval inside the dialog", async () => {
    mockFacetArtist();
    const refused = Object.assign(
      new Error(
        JSON.stringify({
          detail:
            "origin 'irun' is not a catalog value of the reviewed proposal",
        }),
      ),
      { status: 422 },
    );
    mockApi.mockImplementation(async (url: string) => {
      if (url.endsWith("/facets/infer")) return { task_id: "facet-task" };
      if (url.endsWith("/facets/approve")) throw refused;
      return {};
    });
    mockWaitForTask.mockResolvedValue({
      status: "completed",
      result: catalogResult,
    } as FacetTask);
    await startFacetInference();
    await userEvent.click(
      await screen.findByRole("button", { name: "Approve facets" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "origin 'irun' is not a catalog value of the reviewed proposal",
    );
    expect(
      screen.getByRole("dialog", { name: "Review facets for Artist" }),
    ).toBeVisible();
  });
});

it("removes a scene through the artist entity picker", async () => {
  const refetch = vi.fn();
  mockUseApi.mockImplementation((url: string | null) => ({
    data: url === "/api/artist-slugs/artist"
      ? { id: 7, slug: "artist", name: "Artist", albums: [],
          scenes: [{ slug: "east-bay-punk", name: "East Bay Punk", source: "seed", kind: "region" }] }
      : null,
    loading: false, error: null, refetch,
  }));
  mockApi.mockResolvedValue({});
  renderWithAdminProviders(
    <Routes><Route path="/artists/:artistSlug" element={<Artist />} /></Routes>,
    { route: "/artists/artist" },
  );
  await waitFor(() => expect(mockHero).toHaveBeenCalled());
  const { onEditScenes } = mockHero.mock.lastCall![0] as { onEditScenes: () => void };
  act(() => onEditScenes());
  await userEvent.click(await screen.findByRole("button", { name: "Remove East Bay Punk" }));
  await waitFor(() => {
    expect(mockApi).toHaveBeenCalledWith("/api/scenes/east-bay-punk/artists/7", "DELETE");
    expect(refetch).toHaveBeenCalled();
  });
});
it("leads the hero facet row with the artist's scenes and labels, each linking to its page", async () => {
  mockUseApi.mockImplementation((url: string | null) => ({
    data: url === "/api/artist-slugs/artist"
      ? { id: 7, slug: "artist", name: "Artist", albums: [],
          scenes: [{ slug: "east-bay-punk", name: "East Bay Punk", source: "seed", kind: "region" }],
          labels: [{ slug: "epitaph", name: "Epitaph", source: "seed" }],
          facet_profile: [{ dimension: "origin", slug: "us", name: "US" }] }
      : null,
    loading: false, error: null, refetch: vi.fn(),
  }));
  renderWithAdminProviders(
    <Routes><Route path="/artists/:artistSlug" element={<Artist />} /></Routes>,
    { route: "/artists/artist" },
  );
  await waitFor(() => expect(mockHero).toHaveBeenCalled());
  const { facetProfile } = mockHero.mock.lastCall![0] as {
    facetProfile: { dimension: string; slug: string; href?: string }[];
  };
  expect(facetProfile.map((item) => `${item.dimension}:${item.slug}`)).toEqual([
    "scene:east-bay-punk", "label:epitaph", "origin:us",
  ]);
  expect(facetProfile[0]?.href).toBe("/genres?view=scenes&scene=east-bay-punk");
  expect(facetProfile[1]?.href).toBe("/genres?view=labels&label=epitaph");
  expect(facetProfile[2]?.href).toBeUndefined();
});
it("shows each scene and label once when facet_profile already carries them", async () => {
  mockUseApi.mockImplementation((url: string | null) => ({
    data: url === "/api/artist-slugs/artist"
      ? { id: 7, slug: "artist", name: "Artist", albums: [],
          scenes: [{ slug: "east-bay-punk", name: "east bay punk", source: "seed", kind: "region" }],
          labels: [
            { slug: "epitaph", name: "epitaph", source: "seed" },
            { slug: "lookout-records", name: "lookout! records", source: "seed" },
          ],
          facet_profile: [
            { dimension: "scene", slug: "east-bay-punk", name: "east bay punk" },
            { dimension: "label", slug: "epitaph", name: "Epitaph" },
            { dimension: "label", slug: "lookout-records", name: "Lookout! Records" },
            { dimension: "origin", slug: "us", name: "US" },
          ] }
      : null,
    loading: false, error: null, refetch: vi.fn(),
  }));
  renderWithAdminProviders(
    <Routes><Route path="/artists/:artistSlug" element={<Artist />} /></Routes>,
    { route: "/artists/artist" },
  );
  await waitFor(() => expect(mockHero).toHaveBeenCalled());
  const { facetProfile } = mockHero.mock.lastCall![0] as {
    facetProfile: { dimension: string; slug: string; href?: string }[];
  };
  expect(facetProfile.map((item) => `${item.dimension}:${item.slug}`)).toEqual([
    "scene:east-bay-punk", "label:epitaph", "label:lookout-records", "origin:us",
  ]);
  expect(facetProfile.slice(0, 3).every((item) => item.href)).toBe(true);
});
it("sends new_entity when approving a new scene", async () => {
  const refetch = vi.fn();
  mockUseApi.mockImplementation((url: string | null) => ({
    data:
      url === "/api/artist-slugs/artist"
        ? {
            id: 7,
            entity_uid: "artist-uid",
            slug: "artist",
            name: "Artist",
            albums: [],
          }
        : null,
    loading: false,
    error: null,
    refetch,
  }));
  const facets = [
    {
      type: "scene",
      value: "east bay punk",
      new_entity: { name: "East Bay Punk", kind: "region", place: "East Bay", evidence: "Shows in the East Bay" },
      confidence: "high",
      rationale: "Closely associated with the East Bay punk scene.",
    },
  ];
  mockApi.mockImplementation(async (url: string) =>
    url.endsWith("/facets/infer") ? { task_id: "facet-task" } : {},
  );
  mockWaitForTask.mockResolvedValue({
    status: "completed",
    result: { facets, summary: "", abstained: false, model: "test-model" },
  } as Awaited<ReturnType<typeof waitForTask>>);

  renderWithAdminProviders(
    <Routes>
      <Route path="/artists/:artistSlug" element={<Artist />} />
    </Routes>,
    { route: "/artists/artist" },
  );
  await waitFor(() => expect(mockHero).toHaveBeenCalled());
  const { onInferFacets } = mockHero.mock.lastCall![0] as {
    onInferFacets: () => void;
  };
  act(() => onInferFacets());

  const approve = await screen.findByRole("button", { name: "Approve facets" });
  await userEvent.click(screen.getByRole("switch", { name: "Keep scene east bay punk" }));
  await userEvent.click(approve);

  await waitFor(() =>
    expect(mockApi).toHaveBeenCalledWith(
      "/api/artists/by-entity/artist-uid/facets/approve",
      "POST",
      {
        facets: facets.map((facet) => ({ ...facet, origin: "ai" })),
        task_id: "facet-task",
      },
    ),
  );
  expect(mockWaitForTask).toHaveBeenCalledWith("facet-task", 180000);
});

function Where() {
  const location = useLocation();
  return <div data-testid="where">{location.pathname + location.search}</div>;
}

function renderArtistWithMbid(
  mbid: string | null,
  id: number | null = 7,
) {
  mockUseApi.mockImplementation((url: string | null) => ({
    data:
      url === "/api/artist-slugs/camel"
        ? { id, name: "Camel", slug: "camel", albums: [], mbid }
        : null,
    loading: false,
    error: null,
    refetch: vi.fn(),
  }));
  return renderWithAdminProviders(
    <Routes>
      <Route path="/artists/:artistSlug" element={<Artist />} />
      <Route path="*" element={<Where />} />
    </Routes>,
    { route: "/artists/camel" },
  );
}

it("navigates to the discography when the artist has an MBID", async () => {
  await act(async () => {
    renderArtistWithMbid("abc-mbid");
  });
  expect(mockHero).toHaveBeenLastCalledWith(
    expect.objectContaining({ canSearchSoulseekDiscography: true }),
  );
  await act(async () => {
    mockHero.mock.lastCall![0].onSearchSoulseekDiscography();
  });
  expect(screen.getByTestId("where")).toHaveTextContent(
    "/download/discography/new?mbid=abc-mbid&artist=Camel&artistId=7",
  );
});

it("asks to confirm the MusicBrainz artist when the MBID is missing", async () => {
  const user = userEvent.setup();
  await act(async () => {
    renderArtistWithMbid(null);
  });
  await act(async () => {
    mockHero.mock.lastCall![0].onSearchSoulseekDiscography();
  });
  await user.click(
    screen.getByRole("button", { name: "Confirm MusicBrainz artist" }),
  );
  expect(screen.getByTestId("where")).toHaveTextContent(
    "/download/discography/new?mbid=chosen-mbid&artist=Camel&artistId=7",
  );
});

it("hides the discography action when the artist has neither an MBID nor an id", async () => {
  await act(async () => {
    renderArtistWithMbid(null, null);
  });
  expect(mockHero).toHaveBeenLastCalledWith(
    expect.objectContaining({ canSearchSoulseekDiscography: false }),
  );
});

it("offers the discography action with an MBID even when the artist has no id", async () => {
  await act(async () => {
    renderArtistWithMbid("abc-mbid", null);
  });
  expect(mockHero).toHaveBeenLastCalledWith(
    expect.objectContaining({ canSearchSoulseekDiscography: true }),
  );
});

it("offers the discography action with an id even when the artist has no MBID", async () => {
  await act(async () => {
    renderArtistWithMbid(null, 7);
  });
  expect(mockHero).toHaveBeenLastCalledWith(
    expect.objectContaining({ canSearchSoulseekDiscography: true }),
  );
});
