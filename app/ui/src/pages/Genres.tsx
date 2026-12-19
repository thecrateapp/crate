import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { useState, useCallback } from "react";
import {
  Navigate,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router";
import { OpsPanel, OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import {
  PageHeaderActions,
  PageHeaderLayout,
} from "@/components/layout/PageHeader";
import { ActionIconButton } from "@crate/ui/primitives/ActionIconButton";
import { InstrumentPanel } from "@crate/ui/primitives/InstrumentPanel";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { ProgressHairline } from "@crate/ui/primitives/ProgressHairline";
import { Settings, SlidersHorizontal } from "@crate/ui/icons";
import { Button } from "@crate/ui/shadcn/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@crate/ui/shadcn/dropdown-menu";
import { TooltipHint } from "@crate/ui/shadcn/tooltip";
import { GridSkeleton } from "@/components/ui/grid-skeleton";
import { ConfirmDialog } from "@crate/ui/composites/ConfirmDialog";
import { GenreTaxonomyExplorer } from "@/components/genres/GenreTaxonomyExplorer";
import { GenreFacetsPane } from "@/components/genres/GenreFacetsPane";
import { EntityList } from "@/components/entities/EntityList";
import { GenreTaxonomyGrid } from "@/components/genres/GenreTaxonomyGrid";
import { GenreTagsPane } from "@/components/genres/GenreTagsPane";
import { RawTagFacetDialog } from "@/components/genres/RawTagFacetDialog";
import {
  requestRawTagProposal,
  type TaxonomyProposal,
} from "@/components/genres/raw-tag-proposal";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import { useTaskPoll } from "@/hooks/use-task-poll";
import {
  AI_BUSY_CONTROL_STYLE,
  AiThinkingOrb,
} from "@/components/ui/AiThinkingOrb";
import { useActionLLMStatus } from "@/hooks/use-llm";
import { ApiError, api } from "@/lib/api";
import { waitForTask } from "@/lib/tasks";
import { formatNumber } from "@/lib/utils";
import { LayoutGrid, Network } from "lucide-react";
import { toast } from "sonner";
import { SearchInput } from "@crate/ui/primitives/SearchInput";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@crate/ui/shadcn/tabs";

interface Genre {
  id: number;
  name: string;
  slug: string;
  artist_count: number;
  album_count: number;
  description?: string | null;
  external_description?: string | null;
  external_description_source?: string | null;
  musicbrainz_mbid?: string | null;
  wikidata_entity_id?: string | null;
  wikidata_url?: string | null;
  mapped?: boolean;
  canonical_slug?: string | null;
  canonical_name?: string | null;
  canonical_description?: string | null;
  top_level_slug?: string | null;
  top_level_name?: string | null;
  top_level_description?: string | null;
  cover_url?: string | null;
  eq_gains?: number[] | null;
  eq_reasoning?: string | null;
  eq_preset_resolved?: {
    gains: number[];
    source: "direct" | "inherited";
    slug: string;
    name: string;
  } | null;
}

interface InvalidTaxonomyNode {
  slug: string;
  name?: string | null;
  alias_count?: number;
  edge_count?: number;
  reason?: string | null;
}

interface InvalidTaxonomyStatus {
  invalid_count: number;
  alias_count: number;
  edge_count: number;
  items: InvalidTaxonomyNode[];
}

// The health snapshot can arrive partially (older API builds, or a projector
// refresh that has not filled every section yet), so each section is optional.
interface SoundIntelligenceHealth {
  eq?: {
    total_genres: number;
    sources: { source: string; count: number; percent: number }[];
  };
  taxonomy?: {
    node_count: number;
    top_level_count: number;
    orphan_count: number;
    missing_description_count: number;
    missing_direct_eq_count: number;
    unmapped_raw_count: number;
    edge_count: number;
    locked_edge_count: number;
    manual_edge_count: number;
    ai_edge_count: number;
    missing_effective_eq_count: number;
  };
  listening_priorities?: {
    slug: string;
    name: string;
    weighted_play_count: number;
    listening_share_90d_pct: number;
  }[];
}

interface FacetInventoryCount {
  total_count?: number;
  items: unknown[];
}

interface GenreDeleteResponse {
  ok: boolean;
  slug: string;
  name?: string | null;
  deleted_library_genres: number;
  deleted_taxonomy_nodes: number;
  removed_artist_assignments: number;
  removed_album_assignments: number;
  removed_raw_genres: string[];
}

interface UnmappedGenreProposal {
  genre: Genre;
  proposal: TaxonomyProposal;
}

type UnmappedGenreAction = "facet" | "enrich";

const TAXONOMY_ACTION_LABELS: Record<
  TaxonomyProposal["recommended_action"],
  string
> = {
  create_node: "Create taxonomy genre",
  alias_existing: "Map to an existing genre",
  delete_marginal: "Map to an existing genre",
  classify_facet: "Classify as a facet",
  classify_hybrid: "Split into genre and facets",
  needs_review: "Needs curator review",
};

const EQ_SOURCE_LABELS: Record<string, string> = {
  genre_taxonomy_preset: "Direct genre EQ",
  genre_taxonomy_inherited_preset: "Inherited genre EQ",
  no_genre_eq: "No genre preset",
};

function genreDeleteSummary(result: GenreDeleteResponse) {
  const assignmentCount =
    result.removed_artist_assignments + result.removed_album_assignments;
  if (assignmentCount === 0) return "Deleted genre metadata";
  return `Removed ${assignmentCount} genre assignment${
    assignmentCount === 1 ? "" : "s"
  }`;
}

// ── Task action helper ─────────────────────────────────────────

function useGenreTask(
  pollTask: ReturnType<typeof useTaskPoll>["pollTask"],
  afterSuccess?: () => void,
) {
  const [busy, setBusy] = useState<Record<string, boolean>>({});

  const run = useCallback(
    async (
      key: string,
      url: string,
      body: Record<string, unknown>,
      opts: {
        successMessage: (result: Record<string, unknown>) => string;
        errorMessage: string;
        pollInterval?: number;
        pollTimeout?: number;
      },
    ) => {
      if (busy[key]) return;
      setBusy((prev) => ({ ...prev, [key]: true }));
      try {
        const { task_id } = await api<{ task_id: string }>(url, "POST", body);
        pollTask(
          task_id,
          (result) => {
            setBusy((prev) => ({ ...prev, [key]: false }));
            afterSuccess?.();
            toast.success(opts.successMessage(result || {}));
          },
          (error) => {
            setBusy((prev) => ({ ...prev, [key]: false }));
            toast.error(error || opts.errorMessage);
          },
          opts.pollInterval ?? 3000,
          opts.pollTimeout ?? 30 * 60 * 1000,
        );
      } catch {
        setBusy((prev) => ({ ...prev, [key]: false }));
        toast.error(opts.errorMessage);
      }
    },
    [busy, pollTask, afterSuccess],
  );

  const isBusy = useCallback((key: string) => !!busy[key], [busy]);
  return { run, isBusy };
}

// ── Genre List ──────────────────────────────────────────────────

const GENRE_LIST_DESCRIPTION =
  "Taxonomy curation, raw tag cleanup and discovery of the graph that organizes the musical vocabulary of the library.";

export function Genres() {
  const { slug } = useParams<{ slug?: string }>();

  if (slug) {
    return (
      <Navigate to={`/genres?genre=${encodeURIComponent(slug)}`} replace />
    );
  }
  return <GenreList />;
}

function GenreList() {
  const { hasCapability } = useAuth();
  const canCurateGenres = hasCapability("curation.genres.write");
  const canCuratePlaylists = hasCapability("curation.playlists.write");
  const taxonomyProposalLLM = useActionLLMStatus("genres.taxonomy.propose");
  const {
    data: genres,
    loading,
    error,
    refetch,
  } = useApi<Genre[]>("/api/genres");
  const { data: invalidTaxonomy, refetch: refetchInvalidTaxonomy } =
    useApi<InvalidTaxonomyStatus>(
      canCurateGenres ? "/api/genres/taxonomy/invalid?limit=8" : null,
    );
  const { data: soundHealth, refetch: refetchSoundHealth } =
    useApi<SoundIntelligenceHealth>(
      canCurateGenres ? "/api/genres/sound-intelligence/health" : null,
    );
  const taxonomyHealth = soundHealth?.taxonomy ?? null;
  const eqHealth = soundHealth?.eq ?? null;
  const listeningPriorities = soundHealth?.listening_priorities ?? [];
  const { data: facetInventory, refetch: refetchFacetInventory } =
    useApi<FacetInventoryCount>("/api/genres/taxonomy/facets?limit=100");
  const { pollTask } = useTaskPoll();
  const [filter, setFilter] = useState("");
  const [indexing, setIndexing] = useState(false);
  const [viewMode, setViewMode] = useState<"grid" | "explorer">("explorer");
  const [hideEmpty, setHideEmpty] = useState(false);
  const [taxonomyMaintenanceOpen, setTaxonomyMaintenanceOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Genre | null>(null);
  const [unmappedActionBusy, setUnmappedActionBusy] = useState<
    Record<string, UnmappedGenreAction>
  >({});
  const [unmappedProposal, setUnmappedProposal] =
    useState<UnmappedGenreProposal | null>(null);
  const [facetTarget, setFacetTarget] = useState<Genre | null>(null);
  const [wheelUnavailable, setWheelUnavailable] = useState(false);
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [tagRefresh, setTagRefresh] = useState(0);
  const activeView = [
    "taxonomy",
    "facets",
    "tags",
    "scenes",
    "labels",
  ].includes(searchParams.get("view") ?? "taxonomy")
    ? searchParams.get("view") ?? "taxonomy"
    : "taxonomy";
  const selectedGenreSlug = searchParams.get("genre");

  const selectGenre = useCallback(
    (slug: string | null) => {
      setViewMode("explorer");
      const nextSearchParams = new URLSearchParams(searchParams);
      nextSearchParams.set("view", "taxonomy");
      if (slug) nextSearchParams.set("genre", slug);
      else nextSearchParams.delete("genre");
      navigate({ pathname: "/genres", search: nextSearchParams.toString() });
    },
    [navigate, searchParams],
  );

  const handleWheelUnavailable = useCallback(() => {
    setWheelUnavailable(true);
    setViewMode("grid");
  }, []);

  const afterSuccess = useCallback(() => {
    refetch();
    setTagRefresh((current) => current + 1);
    if (canCurateGenres) refetchInvalidTaxonomy();
    if (canCurateGenres) refetchSoundHealth();
    refetchFacetInventory();
  }, [
    canCurateGenres,
    refetch,
    refetchFacetInventory,
    refetchInvalidTaxonomy,
    refetchSoundHealth,
  ]);

  async function handleUnmappedAction(
    genre: Genre,
    action: UnmappedGenreAction,
  ) {
    setUnmappedActionBusy((current) => ({ ...current, [genre.slug]: action }));
    try {
      const proposal = await requestRawTagProposal(genre.slug, {
        forFacet: action === "facet",
      });
      setUnmappedProposal({ genre, proposal });
    } catch (error) {
      toast.error(
        error instanceof ApiError
          ? error.message
          : action === "facet"
            ? `Could not infer a facet for ${genre.name}`
            : `Failed to enrich ${genre.name} with AI`,
      );
      if (action === "facet") setFacetTarget(genre);
    } finally {
      setUnmappedActionBusy((current) => {
        const next = { ...current };
        delete next[genre.slug];
        return next;
      });
    }
  }

  function classifyRawTag(genre: Genre) {
    if (taxonomyProposalLLM?.available) {
      void handleUnmappedAction(genre, "facet");
    } else {
      setFacetTarget(genre);
    }
  }

  async function applyUnmappedProposal() {
    if (!unmappedProposal) return;
    const { genre, proposal } = unmappedProposal;
    await api(
      `/api/genres/taxonomy/${encodeURIComponent(genre.slug)}/proposal/apply`,
      "POST",
      {
        source_kind: "raw_genre",
        recommended_action: proposal.recommended_action,
        recommended_target_slug: proposal.recommended_target_slug,
        name: proposal.name,
        description: proposal.description,
        aliases: proposal.aliases,
        relations: proposal.relations,
        facets: proposal.facets.map(({ dimension, name }) => ({
          dimension,
          name,
        })),
        reasoning: proposal.reasoning,
      },
    );
    toast.success(
      proposal.recommended_action === "classify_facet"
        ? `${genre.name} classified as a facet`
        : proposal.recommended_action === "classify_hybrid"
          ? `${genre.name} split into genre and facets`
          : `${genre.name} taxonomy proposal applied`,
    );
    afterSuccess();
    setUnmappedProposal(null);
  }

  const { run, isBusy } = useGenreTask(pollTask, afterSuccess);

  async function reindex() {
    setIndexing(true);
    try {
      const { task_id } = await api<{ task_id: string }>(
        "/api/genres/index",
        "POST",
      );
      const task = await waitForTask(task_id, 30 * 60 * 1000);
      if (task.status === "completed") {
        afterSuccess();
        toast.success("Genres re-indexed");
      } else {
        toast.error(task.error || "Genre indexing failed");
      }
    } catch {
      toast.error("Failed to start indexing");
    } finally {
      setIndexing(false);
    }
  }

  async function deleteRawGenre() {
    if (!deleteTarget) return;
    try {
      const result = await api<GenreDeleteResponse>(
        `/api/genres/${encodeURIComponent(deleteTarget.slug)}`,
        "DELETE",
      );
      toast.success(genreDeleteSummary(result));
      setDeleteTarget(null);
      afterSuccess();
    } catch (error) {
      toast.error(
        error instanceof ApiError
          ? `Failed to delete genre: ${error.message}`
          : "Failed to delete genre",
      );
    }
  }

  const pageHeader = (
    <PageHeaderLayout
      as="header"
      actions={
        <PageHeaderActions label="Genre taxonomy maintenance">
          {canCurateGenres ? (
            <DropdownMenu
              open={taxonomyMaintenanceOpen}
              onOpenChange={setTaxonomyMaintenanceOpen}
            >
              <TooltipHint content="Taxonomy maintenance">
                <DropdownMenuTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon-lg"
                    className="shrink-0 rounded-full p-0"
                    aria-label="Taxonomy maintenance"
                  >
                    <Settings aria-hidden="true" />
                  </Button>
                </DropdownMenuTrigger>
              </TooltipHint>
              <DropdownMenuContent align="end" sideOffset={8} className="w-72">
                <DropdownMenuLabel>
                  <MonoLabel as="span">External sources</MonoLabel>
                </DropdownMenuLabel>
                <DropdownMenuGroup>
                  <DropdownMenuItem
                    disabled={isBusy("mb-sync")}
                    onSelect={() =>
                      void run(
                        "mb-sync",
                        "/api/genres/musicbrainz/sync",
                        { limit: 80 },
                        {
                          successMessage: (r) =>
                            `MusicBrainz sync: ${r.edges_synced ?? 0} edges, ${
                              r.matched_musicbrainz ?? 0
                            } matched`,
                          errorMessage: "MusicBrainz sync failed",
                          pollTimeout: 60 * 60 * 1000,
                        },
                      )
                    }
                  >
                    <MonoLabel as="span">
                      {isBusy("mb-sync")
                        ? "Syncing MusicBrainz…"
                        : "Sync MusicBrainz"}
                    </MonoLabel>
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    disabled={isBusy("enrich")}
                    onSelect={() =>
                      void run(
                        "enrich",
                        "/api/genres/descriptions/enrich",
                        { limit: 160 },
                        {
                          successMessage: (r) =>
                            `Enrichment: ${r.updated ?? 0} updated, ${
                              r.remaining_without_external ?? 0
                            } missing`,
                          errorMessage: "Description enrichment failed",
                          pollTimeout: 45 * 60 * 1000,
                        },
                      )
                    }
                  >
                    <MonoLabel as="span">
                      {isBusy("enrich")
                        ? "Enriching descriptions…"
                        : "Enrich descriptions"}
                    </MonoLabel>
                  </DropdownMenuItem>
                </DropdownMenuGroup>

                <DropdownMenuSeparator />
                <DropdownMenuLabel>
                  <MonoLabel as="span">Taxonomy curation</MonoLabel>
                </DropdownMenuLabel>
                <DropdownMenuGroup>
                  <DropdownMenuItem
                    disabled={isBusy("infer")}
                    style={isBusy("infer") ? AI_BUSY_CONTROL_STYLE : undefined}
                    onSelect={() =>
                      void run(
                        "infer",
                        "/api/genres/infer",
                        {
                          limit: 250,
                          aggressive: true,
                          include_external: true,
                        },
                        {
                          successMessage: (r) =>
                            `Inference: ${r.mapped ?? 0} mapped, ${
                              r.remaining_unmapped ?? 0
                            } unmapped`,
                          errorMessage: "Taxonomy inference failed",
                        },
                      )
                    }
                  >
                    {isBusy("infer") ? (
                      <AiThinkingOrb
                        actionId="genres.description.generate"
                        kind="taxonomy-inference"
                        label="Inferring taxonomy"
                        decorative
                        className="mr-2"
                      />
                    ) : null}
                    <MonoLabel as="span">
                      {isBusy("infer")
                        ? "Inferring taxonomy…"
                        : "Infer taxonomy"}
                    </MonoLabel>
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    disabled={isBusy("rebuild-proposal")}
                    style={
                      isBusy("rebuild-proposal")
                        ? AI_BUSY_CONTROL_STYLE
                        : undefined
                    }
                    onSelect={() =>
                      void run(
                        "rebuild-proposal",
                        "/api/genres/taxonomy/rebuild-proposal",
                        {
                          alias_limit: 120,
                          node_limit: 16,
                          aggressive: true,
                          include_external: true,
                        },
                        {
                          successMessage: (r) => {
                            const summary =
                              (r.summary as
                                | Record<string, unknown>
                                | undefined) || {};
                            return `Proposal: ${
                              summary.alias_proposals ?? 0
                            } aliases, ${summary.node_proposals ?? 0} nodes`;
                          },
                          errorMessage: "Taxonomy rebuild proposal failed",
                          pollTimeout: 60 * 60 * 1000,
                        },
                      )
                    }
                  >
                    {isBusy("rebuild-proposal") ? (
                      <AiThinkingOrb
                        actionId="genres.taxonomy.propose"
                        label="Building the taxonomy proposal"
                        decorative
                        className="mr-2"
                      />
                    ) : null}
                    <MonoLabel as="span">
                      {isBusy("rebuild-proposal")
                        ? "Building AI proposal…"
                        : "Build proposal with AI"}
                    </MonoLabel>
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    disabled={isBusy("cleanup-invalid")}
                    onSelect={() =>
                      void run(
                        "cleanup-invalid",
                        "/api/genres/taxonomy/cleanup-invalid",
                        {},
                        {
                          successMessage: (r) =>
                            `Cleanup: ${
                              r.deleted_count ?? 0
                            } invalid nodes removed`,
                          errorMessage: "Genre taxonomy cleanup failed",
                        },
                      )
                    }
                  >
                    <MonoLabel as="span">
                      {isBusy("cleanup-invalid")
                        ? "Cleaning invalid nodes…"
                        : "Clean invalid nodes"}
                    </MonoLabel>
                  </DropdownMenuItem>
                </DropdownMenuGroup>

                <DropdownMenuSeparator />
                <DropdownMenuLabel>
                  <MonoLabel as="span">Index</MonoLabel>
                </DropdownMenuLabel>
                <DropdownMenuGroup>
                  <DropdownMenuItem
                    disabled={indexing}
                    onSelect={() => void reindex()}
                  >
                    <MonoLabel as="span">
                      {indexing ? "Re-indexing genres…" : "Re-index genres"}
                    </MonoLabel>
                  </DropdownMenuItem>
                </DropdownMenuGroup>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </PageHeaderActions>
      }
    >
      <div>
        <h1 className="crate-page-title">Genres</h1>
        <p className="mt-3 max-w-3xl text-sm text-text-muted">
          {GENRE_LIST_DESCRIPTION}
        </p>
        <div
          className="mt-4 flex flex-wrap gap-2"
          aria-label="Genre taxonomy counts"
        >
          <InfoBadge>
            {taxonomyHealth ? formatNumber(taxonomyHealth.node_count) : "…"}{" "}
            taxonomy nodes
          </InfoBadge>
          <InfoBadge tone="accent">
            {facetInventory
              ? formatNumber(
                  facetInventory.total_count || facetInventory.items.length,
                )
              : "…"}{" "}
            facets
          </InfoBadge>
          <InfoBadge
            tone={taxonomyHealth?.unmapped_raw_count ? "warning" : "neutral"}
          >
            {taxonomyHealth
              ? formatNumber(taxonomyHealth.unmapped_raw_count)
              : "…"}{" "}
            unmapped tags
          </InfoBadge>
          <InfoBadge
            tone={
              invalidTaxonomy?.invalid_count
                ? "warning"
                : invalidTaxonomy
                  ? "success"
                  : "neutral"
            }
          >
            {invalidTaxonomy
              ? invalidTaxonomy.invalid_count > 0
                ? `${formatNumber(invalidTaxonomy.invalid_count)} invalid nodes`
                : "Taxonomy clean"
              : "Checking taxonomy"}
          </InfoBadge>
        </div>
      </div>
    </PageHeaderLayout>
  );

  return (
    <main className="min-w-0 space-y-8 pb-6">
      {pageHeader}
      {canCurateGenres && taxonomyHealth && eqHealth ? (
        <InstrumentPanel
          as="section"
          headingLevel={2}
          summary="Genre EQ coverage and taxonomy health"
          label={{
            children: "Sound intelligence",
            tone: "accent",
          }}
          description="Listening-led EQ priorities and effective preset coverage across the taxonomy."
          meta={`${formatNumber(eqHealth.total_genres)} taxonomy nodes`}
        >
          <div className="grid gap-8 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
            <section
              aria-label="Listening-led genre EQ priorities"
              className="min-w-0"
            >
              <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <MonoLabel as="h3" tone="accent" size="eyebrow">
                  Most listened without genre EQ
                </MonoLabel>
                <MonoLabel as="span" size="label">
                  Last 90 days
                </MonoLabel>
              </div>
              <p className="mb-3 mt-0 text-xs text-text-muted">
                No direct preset or preset inherited from a parent. Multi-genre
                listening is split evenly across its tags.
              </p>
              {listeningPriorities.length ? (
                <div className="space-y-1">
                  {listeningPriorities.map((priority) => (
                    <button
                      key={priority.slug}
                      type="button"
                      onClick={() => selectGenre(priority.slug)}
                      aria-label={`Review ${priority.name} genre`}
                      className="group w-full rounded-md px-2 py-2 text-left transition-colors hover:bg-[var(--hover-bg)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-action"
                    >
                      <span className="mb-1.5 flex items-baseline justify-between gap-4">
                        <MonoLabel
                          as="span"
                          size="label"
                          className="transition-colors group-hover:text-accent-action-hi"
                        >
                          {priority.name}
                        </MonoLabel>
                        <span className="shrink-0 text-xs tabular-nums text-text-muted transition-colors group-hover:text-accent-action-hi">
                          {priority.weighted_play_count.toFixed(1)} weighted
                          plays
                          <span className="ml-2 text-text-subtle">
                            {priority.listening_share_90d_pct}%
                          </span>
                        </span>
                      </span>
                      <ProgressHairline
                        label={`${priority.name} share of 90-day listening`}
                        value={priority.listening_share_90d_pct / 100}
                        valueText={`${priority.listening_share_90d_pct}%`}
                      />
                    </button>
                  ))}
                </div>
              ) : (
                <p className="m-0 rounded-md bg-surface-subtle px-3 py-3 text-sm text-text-muted">
                  No 90-day listening is recorded for genres without an
                  effective EQ preset.
                </p>
              )}
            </section>
            <section
              aria-label="Effective EQ source coverage"
              className="min-w-0"
            >
              <MonoLabel as="h3" tone="accent" size="eyebrow" className="mb-3">
                Genre EQ coverage
              </MonoLabel>
              <div className="space-y-1">
                {eqHealth.sources
                  .filter((source) => source.count > 0)
                  .map((source) => (
                    <div
                      key={source.source}
                      className="group -mx-2 grid gap-1 rounded-md px-2 py-2 transition-colors hover:bg-[var(--hover-bg)]"
                    >
                      <div className="flex items-baseline justify-between gap-4">
                        <MonoLabel
                          as="span"
                          size="label"
                          className="transition-colors group-hover:text-accent-action-hi"
                        >
                          {EQ_SOURCE_LABELS[source.source] ?? source.source}
                        </MonoLabel>
                        <MonoLabel
                          as="span"
                          size="label"
                          className="shrink-0 tabular-nums transition-colors group-hover:text-accent-action-hi"
                        >
                          {formatNumber(source.count)} · {source.percent}%
                        </MonoLabel>
                      </div>
                      <ProgressHairline
                        label={`${
                          EQ_SOURCE_LABELS[source.source] ?? source.source
                        } EQ coverage`}
                        value={source.percent / 100}
                        valueText={`${source.percent}%`}
                      />
                    </div>
                  ))}
              </div>
            </section>
            <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-5 border-t border-border-quiet pt-5 sm:grid-cols-4 xl:col-span-2">
              <div className="min-w-0">
                <MonoLabel as="dt" size="eyebrow">
                  Needs mapping
                </MonoLabel>
                <dd
                  className={`m-0 mt-2 font-mono text-2xl font-normal tabular-nums ${
                    taxonomyHealth.unmapped_raw_count > 0
                      ? "text-state-warning-text"
                      : "text-text-primary"
                  }`}
                >
                  {formatNumber(taxonomyHealth.unmapped_raw_count)}
                </dd>
                <p className="m-0 mt-1 text-xs text-text-muted">
                  Raw library tags outside the graph
                </p>
              </div>
              <div className="min-w-0">
                <MonoLabel as="dt" size="eyebrow">
                  Orphan nodes
                </MonoLabel>
                <dd
                  className={`m-0 mt-2 font-mono text-2xl font-normal tabular-nums ${
                    taxonomyHealth.orphan_count > 0
                      ? "text-state-warning-text"
                      : "text-text-primary"
                  }`}
                >
                  {formatNumber(taxonomyHealth.orphan_count)}
                </dd>
                <p className="m-0 mt-1 text-xs text-text-muted">
                  Nodes without a parent relation
                </p>
              </div>
              <div className="min-w-0">
                <MonoLabel as="dt" size="eyebrow">
                  No genre EQ
                </MonoLabel>
                <dd
                  className={`m-0 mt-2 font-mono text-2xl font-normal tabular-nums ${
                    taxonomyHealth.missing_effective_eq_count > 0
                      ? "text-state-warning-text"
                      : "text-text-primary"
                  }`}
                >
                  {formatNumber(taxonomyHealth.missing_effective_eq_count)}
                </dd>
                <p className="m-0 mt-1 text-xs text-text-muted">
                  Nodes without a direct or inherited preset
                </p>
              </div>
              <div className="min-w-0">
                <MonoLabel as="dt" size="eyebrow">
                  Missing copy
                </MonoLabel>
                <dd
                  className={`m-0 mt-2 font-mono text-2xl font-normal tabular-nums ${
                    taxonomyHealth.missing_description_count > 0
                      ? "text-state-warning-text"
                      : "text-text-primary"
                  }`}
                >
                  {formatNumber(taxonomyHealth.missing_description_count)}
                </dd>
                <p className="m-0 mt-1 text-xs text-text-muted">
                  Nodes without an editorial description
                </p>
              </div>
            </dl>
          </div>
        </InstrumentPanel>
      ) : null}
      <Tabs
        value={activeView}
        onValueChange={(value) => {
          const next = new URLSearchParams(searchParams);
          next.set("view", value);
          setSearchParams(next);
        }}
        className="min-w-0 gap-10"
      >
        <TabsList aria-label="Genre management sections">
          <TabsTrigger value="taxonomy">Taxonomy</TabsTrigger>
          <TabsTrigger value="facets">Facets</TabsTrigger>
          <TabsTrigger value="tags">Tags</TabsTrigger>
          <TabsTrigger value="scenes">Scenes</TabsTrigger>
          <TabsTrigger value="labels">Labels</TabsTrigger>
        </TabsList>
        <TabsContent value="taxonomy" className="space-y-8">
          {error && !genres ? (
            <OpsRefreshNotice
              message="Could not load the genre catalog. Try again."
              onRetry={refetch}
            />
          ) : loading && !genres ? (
            <GridSkeleton count={12} columns="grid-cols-4" />
          ) : null}

          {error && genres ? (
            <OpsRefreshNotice
              message="Could not refresh the genre catalog. Showing the last successful results."
              onRetry={refetch}
            />
          ) : null}

          <OpsPanel
            title="Genre taxonomy"
            titleTone="accent"
            description="Explore and curate canonical genres in the library taxonomy."
            action={
              <div
                role="group"
                aria-label="Genre taxonomy controls"
                className="inline-flex items-center gap-1"
              >
                <ActionIconButton
                  variant="row"
                  active={hideEmpty}
                  aria-pressed={hideEmpty}
                  aria-label={
                    hideEmpty ? "Show empty genres" : "Hide empty genres"
                  }
                  title={hideEmpty ? "Show empty genres" : "Hide empty genres"}
                  onClick={() => setHideEmpty(!hideEmpty)}
                >
                  <SlidersHorizontal aria-hidden="true" />
                </ActionIconButton>
                <ActionIconButton
                  variant="row"
                  active={viewMode === "grid"}
                  aria-pressed={viewMode === "grid"}
                  onClick={() => setViewMode("grid")}
                  title="Grid view"
                >
                  <LayoutGrid size={14} />
                </ActionIconButton>
                <ActionIconButton
                  variant="row"
                  active={viewMode === "explorer"}
                  aria-pressed={viewMode === "explorer"}
                  onClick={() => setViewMode("explorer")}
                  title="Tree and wheel view"
                >
                  <Network size={14} />
                </ActionIconButton>
              </div>
            }
          >
            <div className="flex flex-col gap-4">
              <div className="min-w-0">
                <SearchInput
                  label="Filter genres"
                  clearLabel="Clear filter"
                  containerClassName="min-w-0"
                  value={filter}
                  onValueChange={setFilter}
                  placeholder="Filter genres..."
                />
              </div>

              {wheelUnavailable ? (
                <div
                  className="flex flex-wrap items-center gap-2 text-sm text-text-muted"
                  role="status"
                >
                  <InfoBadge tone="warning">Wheel unavailable</InfoBadge>
                  <span>
                    Showing canonical genres in the grid until the taxonomy
                    wheel is available.
                  </span>
                </div>
              ) : null}

              {canCurateGenres && !!invalidTaxonomy?.invalid_count && (
                <div className="space-y-4 border-l-2 border-state-warning/60 pl-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      aria-hidden="true"
                      className="size-1.5 shrink-0 rounded-full bg-state-warning-text"
                    />
                    <MonoLabel as="h3" tone="accent" size="eyebrow">
                      Taxonomy cleanup recommended
                    </MonoLabel>
                    <InfoBadge tone="warning">
                      {invalidTaxonomy.invalid_count} invalid nodes
                    </InfoBadge>
                    <InfoBadge tone="warning">
                      {invalidTaxonomy.alias_count} aliases
                    </InfoBadge>
                    <InfoBadge tone="warning">
                      {invalidTaxonomy.edge_count} edges
                    </InfoBadge>
                  </div>
                  <p className="m-0 text-sm text-text-muted">
                    MusicBrainz syncs previously stored malformed taxonomy
                    nodes. You can remove them safely with the cleanup task.
                  </p>
                  <div className="grid grid-cols-1 gap-x-5 md:grid-cols-2 xl:grid-cols-4">
                    {invalidTaxonomy.items.map((item) => (
                      <div
                        key={`invalid-taxonomy-${item.slug}`}
                        className="min-w-0 border-b border-border-quiet py-2"
                      >
                        <div className="truncate text-sm font-medium text-text-primary">
                          {item.name || item.slug}
                        </div>
                        <div className="mt-0.5 truncate text-xs text-text-muted">
                          {item.reason?.replace(/-/g, " ") || "invalid node"}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {viewMode === "explorer" ? (
                <GenreTaxonomyExplorer
                  filter={filter}
                  hideEmpty={hideEmpty}
                  canCurate={canCurateGenres}
                  canCreatePlaylists={canCuratePlaylists}
                  onChanged={afterSuccess}
                  onUnsupported={handleWheelUnavailable}
                  selectedSlug={selectedGenreSlug}
                  onSelectGenre={selectGenre}
                />
              ) : (
                <GenreTaxonomyGrid
                  filter={filter}
                  hideEmpty={hideEmpty}
                  onSelectGenre={(slug) => selectGenre(slug)}
                />
              )}
            </div>
          </OpsPanel>
        </TabsContent>
        <TabsContent value="facets">
          <GenreFacetsPane
            canCurate={canCurateGenres}
            onInventoryChanged={refetchFacetInventory}
          />
        </TabsContent>
        <TabsContent value="tags">
          <GenreTagsPane
            canCurate={canCurateGenres}
            canSuggest={taxonomyProposalLLM?.available === true}
            busy={unmappedActionBusy}
            onChanged={afterSuccess}
            onClassify={(tag) => classifyRawTag(tag as Genre)}
            onInfer={(tag) => void handleUnmappedAction(tag as Genre, "enrich")}
            onDelete={(tag) => setDeleteTarget(tag as Genre)}
            key={tagRefresh}
          />
        </TabsContent>
        <TabsContent value="scenes">
          <EntityList kind="scene" />
        </TabsContent>
        <TabsContent value="labels">
          <EntityList kind="label" />
        </TabsContent>
      </Tabs>

      <ConfirmDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title={`Delete ${deleteTarget?.name ?? "genre"}?`}
        description="This removes this raw genre from every artist and album that currently uses it. This cannot be undone."
        confirmLabel="Delete Genre"
        tone="danger"
        onConfirm={() => {
          void deleteRawGenre();
        }}
        eyebrow="Confirm action"
        consequence={`${
          deleteTarget?.name ?? "Genre"
        } · removes raw genre assignments from artists and albums`}
      />

      {facetTarget && (
        <RawTagFacetDialog
          key={facetTarget.slug}
          genre={facetTarget}
          onClose={() => setFacetTarget(null)}
          onSaved={() => {
            setFacetTarget(null);
            afterSuccess();
          }}
        />
      )}

      <ConfirmDialog
        open={unmappedProposal !== null}
        onOpenChange={(open) => {
          if (!open) setUnmappedProposal(null);
        }}
        title={`AI proposal · ${unmappedProposal?.genre.name ?? "genre"}`}
        description="Review how AI classified this unmapped tag before applying any taxonomy changes."
        eyebrow="Genre enrichment"
        size="md"
        body={
          unmappedProposal ? (
            <div className="space-y-4 text-sm text-text-secondary">
              <div>
                <MonoLabel as="div" tone="accent" size="eyebrow">
                  Recommended action
                </MonoLabel>
                <p className="mb-0 mt-1 font-medium text-text-primary">
                  {
                    TAXONOMY_ACTION_LABELS[
                      unmappedProposal.proposal.recommended_action
                    ]
                  }
                </p>
              </div>
              {unmappedProposal.proposal.recommended_target_slug ? (
                <div>
                  <MonoLabel as="div" size="label">
                    Suggested genre
                  </MonoLabel>
                  <p className="mb-0 mt-1">
                    {unmappedProposal.proposal.recommended_target_slug}
                  </p>
                </div>
              ) : null}
              {unmappedProposal.proposal.description ? (
                <div>
                  <MonoLabel as="div" size="label">
                    Description
                  </MonoLabel>
                  <p className="mb-0 mt-1">
                    {unmappedProposal.proposal.description}
                  </p>
                </div>
              ) : null}
              {unmappedProposal.proposal.facets.length > 0 ? (
                <div>
                  <MonoLabel as="div" size="label">
                    Facet suggestions
                  </MonoLabel>
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {unmappedProposal.proposal.facets.map((facet) => (
                      <InfoBadge
                        key={`${facet.dimension}:${facet.slug}`}
                        title={`${facet.dimension}: ${facet.name}`}
                      >
                        {facet.dimension} · {facet.name}
                      </InfoBadge>
                    ))}
                  </div>
                </div>
              ) : null}
              {unmappedProposal.proposal.aliases.length > 0 ? (
                <div>
                  <MonoLabel as="div" size="label">
                    Aliases
                  </MonoLabel>
                  <p className="mb-0 mt-1">
                    {unmappedProposal.proposal.aliases.join(" · ")}
                  </p>
                </div>
              ) : null}
              {unmappedProposal.proposal.relations.length > 0 ? (
                <div>
                  <MonoLabel as="div" size="label">
                    Suggested relationships
                  </MonoLabel>
                  <p className="mb-0 mt-1">
                    {unmappedProposal.proposal.relations
                      .map(
                        (relation) =>
                          `${
                            relation.relation_type
                          }: ${relation.target_slugs.join(", ")}`,
                      )
                      .join(" · ")}
                  </p>
                </div>
              ) : null}
              {unmappedProposal.proposal.reasoning ? (
                <div>
                  <MonoLabel as="div" size="label">
                    Reasoning
                  </MonoLabel>
                  <p className="mb-0 mt-1">
                    {unmappedProposal.proposal.reasoning}
                  </p>
                </div>
              ) : null}
              {unmappedProposal.proposal.recommended_action ===
              "needs_review" ? (
                <div className="flex flex-wrap items-center gap-2">
                  <InfoBadge tone="warning">
                    AI could not make a safe recommendation. The tag remains
                    unmapped.
                  </InfoBadge>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setFacetTarget(unmappedProposal.genre);
                      setUnmappedProposal(null);
                    }}
                  >
                    Enter facet manually
                  </Button>
                </div>
              ) : null}
            </div>
          ) : null
        }
        confirmLabel={
          unmappedProposal?.proposal.recommended_action === "needs_review"
            ? "Close"
            : "Apply proposal"
        }
        onConfirm={
          unmappedProposal?.proposal.recommended_action === "needs_review"
            ? () => setUnmappedProposal(null)
            : applyUnmappedProposal
        }
        onError={(error) =>
          toast.error(
            error instanceof ApiError
              ? error.message
              : "Failed to apply genre proposal",
          )
        }
        ariaLabel="Review AI genre proposal"
      />
    </main>
  );
}
