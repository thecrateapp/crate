import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { lazy, Suspense } from "react";
import { BrowserRouter, Routes, Route, Navigate } from "react-router";
import { Toaster } from "sonner";
import { toasterConfig } from "@crate/ui/lib/toaster-config";
import { TooltipProvider } from "@crate/ui/shadcn/tooltip";
import { AuthProvider, useAuth } from "@/contexts/AuthContext";
import { LLMStatusProvider } from "@/hooks/use-llm";
import { OpsSnapshotProvider } from "@/contexts/OpsSnapshotContext";
import {
  CapabilityRoute,
  ProtectedRoute,
} from "@/components/auth/ProtectedRoute";
import { Shell } from "@/components/layout/Shell";

const Dashboard = lazy(() =>
  import("@/pages/Dashboard").then((m) => ({ default: m.Dashboard })),
);
const Browse = lazy(() =>
  import("@/pages/Browse").then((m) => ({ default: m.Browse })),
);
const Artist = lazy(() =>
  import("@/pages/Artist").then((m) => ({ default: m.Artist })),
);
const Album = lazy(() =>
  import("@/pages/Album").then((m) => ({ default: m.Album })),
);
const Health = lazy(() =>
  import("@/pages/Health").then((m) => ({ default: m.Health })),
);
const Insights = lazy(() =>
  import("@/pages/Insights").then((m) => ({ default: m.Insights })),
);
const Tasks = lazy(() =>
  import("@/pages/Tasks").then((m) => ({ default: m.Tasks })),
);
const Trash = lazy(() =>
  import("@/pages/Trash").then((m) => ({ default: m.Trash })),
);
const Contributions = lazy(() =>
  import("@/pages/Contributions").then((m) => ({ default: m.Contributions })),
);
const Imports = lazy(() =>
  import("@/pages/Imports").then((m) => ({ default: m.Imports })),
);
const Playlists = lazy(() =>
  import("@/pages/Playlists").then((m) => ({ default: m.Playlists })),
);
const Stack = lazy(() =>
  import("@/pages/Stack").then((m) => ({ default: m.Stack })),
);
const Genres = lazy(() =>
  import("@/pages/Genres").then((m) => ({ default: m.Genres })),
);
const Login = lazy(() =>
  import("@/pages/Login").then((m) => ({ default: m.Login })),
);
const Users = lazy(() =>
  import("@/pages/Users").then((m) => ({ default: m.Users })),
);
const Roles = lazy(() =>
  import("@/pages/Roles").then((m) => ({ default: m.Roles })),
);
const AgentConnections = lazy(() =>
  import("@/pages/agents/AgentConnections").then((m) => ({
    default: m.AgentConnections,
  })),
);
const AgentPlanDetail = lazy(() =>
  import("@/pages/agents/AgentPlanDetail").then((m) => ({
    default: m.AgentPlanDetail,
  })),
);
const AgentApprovals = lazy(() =>
  import("@/pages/agents/AgentApprovals").then((m) => ({
    default: m.AgentApprovals,
  })),
);
const Agents = lazy(() =>
  import("@/pages/agents/Agents").then((m) => ({ default: m.Agents })),
);
const AgentsIndex = lazy(() =>
  import("@/pages/agents/Agents").then((m) => ({ default: m.AgentsIndex })),
);
const LegacyPlanRedirect = lazy(() =>
  import("@/pages/agents/Agents").then((m) => ({
    default: m.LegacyPlanRedirect,
  })),
);
const DownloadPage = lazy(() =>
  import("@/pages/Download").then((m) => ({ default: m.DownloadPage })),
);
const SoulseekDiscography = lazy(() =>
  import("@/pages/SoulseekDiscography").then((m) => ({
    default: m.SoulseekDiscography,
  })),
);
const AiModels = lazy(() =>
  import("@/pages/AiModels").then((m) => ({ default: m.AiModels })),
);
const Settings = lazy(() =>
  import("@/pages/Settings").then((m) => ({ default: m.Settings })),
);
const I18nReview = lazy(() =>
  import("@/pages/I18nReview").then((m) => ({ default: m.I18nReview })),
);
const Discover = lazy(() =>
  import("@/pages/Discover").then((m) => ({ default: m.Discover })),
);
const NewReleases = lazy(() =>
  import("@/pages/NewReleases").then((m) => ({ default: m.NewReleases })),
);
const Upcoming = lazy(() =>
  import("@/pages/Upcoming").then((m) => ({ default: m.Upcoming })),
);
const Bandcamp = lazy(() =>
  import("@/pages/Bandcamp").then((m) => ({ default: m.Bandcamp })),
);
const Analysis = lazy(() =>
  import("@/pages/Analysis").then((m) => ({ default: m.Analysis })),
);
const SystemHealth = lazy(() =>
  import("@/pages/SystemHealth").then((m) => ({ default: m.SystemHealth })),
);
const Product = lazy(() =>
  import("@/pages/Product").then((m) => ({ default: m.Product })),
);
const PlaybackDelivery = lazy(() =>
  import("@/pages/PlaybackDelivery").then((m) => ({
    default: m.PlaybackDelivery,
  })),
);
const Logs = lazy(() =>
  import("@/pages/Logs").then((m) => ({ default: m.Logs })),
);
const Backups = lazy(() =>
  import("@/pages/Backups").then((m) => ({ default: m.Backups })),
);
const Errors = lazy(() =>
  import("@/pages/Errors").then((m) => ({ default: m.Errors })),
);
const ErrorDetail = lazy(() =>
  import("@/pages/ErrorDetail").then((m) => ({ default: m.ErrorDetail })),
);
const PlaylistEditor = lazy(() =>
  import("@/pages/PlaylistEditor").then((m) => ({ default: m.PlaylistEditor })),
);
const Federation = lazy(() =>
  import("@/pages/Federation").then((m) => ({ default: m.Federation })),
);
const GlobalCatalog = lazy(() =>
  import("@/pages/GlobalCatalog").then((m) => ({
    default: m.GlobalCatalog,
  })),
);
const CrateBrain = lazy(() =>
  import("@/pages/CrateBrain").then((m) => ({
    default: m.CrateBrain,
  })),
);
const CatalogFacetsRedirect = lazy(() =>
  import("@/pages/CrateBrain").then((m) => ({
    default: m.CatalogFacetsRedirect,
  })),
);

function ProfileRedirect() {
  const { user, loading, hasCapability } = useAuth();
  if (loading) return <LoadingState variant="route" />;
  if (!user) return <Navigate to="/login" replace />;
  if (!hasCapability("users.view")) return <Navigate to="/browse" replace />;
  return <Navigate to={`/users?inspect=${user.id}`} replace />;
}

function AdminIndex() {
  const { hasCapability } = useAuth();
  if (hasCapability("admin.access")) return <Dashboard />;
  if (hasCapability("ops.tasks.manage"))
    return <Navigate to="/tasks" replace />;
  if (hasCapability("ops.runtime.manage"))
    return <Navigate to="/stack" replace />;
  if (hasCapability("ops.logs.view")) return <Navigate to="/logs" replace />;
  if (hasCapability("ops.health.view"))
    return <Navigate to="/system" replace />;
  if (hasCapability("agents.integrations.manage"))
    return <Navigate to="/agents/connections" replace />;
  if (hasCapability("agents.plans.review"))
    return <Navigate to="/agents/approvals" replace />;
  if (hasCapability("library.view")) return <Navigate to="/browse" replace />;
  if (hasCapability("ai.config.read")) return <Navigate to="/ai" replace />;
  return (
    <ErrorState
      variant="page"
      kind="unavailable"
      title="No console landing page available"
      message="Your role can access the console, but this surface is not enabled yet."
    />
  );
}

function RequireCapabilities({
  anyOf,
  children,
}: {
  anyOf: readonly string[];
  children: React.ReactNode;
}) {
  return <CapabilityRoute anyOf={anyOf}>{children}</CapabilityRoute>;
}

const LIBRARY_VIEW = ["library.view"] as const;
const LIBRARY_REPAIR_RUN = ["library.repair.run"] as const;
const LIBRARY_TRACK_REMOVE = ["library.track.remove"] as const;
const OPS_HEALTH_VIEW = ["ops.health.view"] as const;
const OPS_LOGS_VIEW = ["ops.logs.view"] as const;
const OPS_ERRORS_VIEW = ["ops.errors.view"] as const;
const BACKUPS_MANAGE = ["system.backups.manage"] as const;
const OPS_TASKS_MANAGE = ["ops.tasks.manage"] as const;
const OPS_RUNTIME_MANAGE = ["ops.runtime.manage"] as const;
const SETTINGS_MANAGE = ["settings.manage"] as const;
const LIBRARY_ANALYSIS_MANAGE = ["library.analysis.manage"] as const;
const USERS_VIEW = ["users.view"] as const;
const ROLES_VIEW = ["roles.view"] as const;
const AGENT_INTEGRATIONS = ["agents.integrations.manage"] as const;
const AGENT_PLANS = ["agents.plans.review"] as const;
const AGENTS_SECTION = [
  "agents.plans.review",
  "agents.integrations.manage",
] as const;
const ADMIN_ACCESS = ["admin.access"] as const;
const RELEASE_CURATION = [
  "curation.releases.write",
  "library.tidal.manage",
] as const;
const ACQUISITION_MANAGE = [
  "library.import.manage",
  "library.tidal.manage",
] as const;
const CONTRIBUTION_REVIEW = ["library.import.manage"] as const;
const IMPORTS_MANAGE = ["library.import.manage"] as const;
const BANDCAMP_MANAGE = ["library.bandcamp.manage"] as const;
const UPCOMING_CURATION = [
  "curation.shows.write",
  "library.metadata.write",
] as const;
const SYSTEM_PLAYLISTS_WRITE = ["curation.playlists.write"] as const;
const FEDERATION_NODES_VIEW = ["federation.nodes.view"] as const;
const LIBRARY_METADATA_WRITE = ["library.metadata.write"] as const;
export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <TooltipProvider>
          <Suspense fallback={<LoadingState variant="route" />}>
            <Routes>
              <Route path="login" element={<Login />} />
              <Route
                element={
                  <ProtectedRoute>
                    <LLMStatusProvider>
                      <OpsSnapshotProvider>
                        <Shell />
                      </OpsSnapshotProvider>
                    </LLMStatusProvider>
                  </ProtectedRoute>
                }
              >
                <Route index element={<AdminIndex />} />
                <Route
                  path="agents"
                  element={
                    <RequireCapabilities anyOf={AGENTS_SECTION}>
                      <Agents />
                    </RequireCapabilities>
                  }
                >
                  <Route index element={<AgentsIndex />} />
                  <Route
                    path="approvals"
                    element={
                      <RequireCapabilities anyOf={AGENT_PLANS}>
                        <AgentApprovals />
                      </RequireCapabilities>
                    }
                  />
                  <Route
                    path="approvals/:planId"
                    element={
                      <RequireCapabilities anyOf={AGENT_PLANS}>
                        <AgentPlanDetail />
                      </RequireCapabilities>
                    }
                  />
                  <Route
                    path="connections"
                    element={
                      <RequireCapabilities anyOf={AGENT_INTEGRATIONS}>
                        <AgentConnections />
                      </RequireCapabilities>
                    }
                  />
                </Route>
                <Route
                  path="agent-plans/:planId?"
                  element={<LegacyPlanRedirect />}
                />
                <Route
                  path="agent-integrations"
                  element={<Navigate to="/agents/connections" replace />}
                />
                <Route
                  path="browse"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Browse />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="artists/:artistSlug/:albumSlug"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Album />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="artists/:artistSlug"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Artist />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="albums/:albumId/:slug"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Album />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="health"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_REPAIR_RUN}>
                      <Health />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="trash"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_TRACK_REMOVE}>
                      <Trash />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="download"
                  element={
                    <RequireCapabilities anyOf={ACQUISITION_MANAGE}>
                      <DownloadPage />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="download/discography/new"
                  element={
                    <RequireCapabilities anyOf={ACQUISITION_MANAGE}>
                      <SoulseekDiscography />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="download/discography/:batchId"
                  element={
                    <RequireCapabilities anyOf={ACQUISITION_MANAGE}>
                      <SoulseekDiscography />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="contributions"
                  element={
                    <RequireCapabilities anyOf={CONTRIBUTION_REVIEW}>
                      <Contributions />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="imports"
                  element={
                    <RequireCapabilities anyOf={IMPORTS_MANAGE}>
                      <Imports />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="insights"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Insights />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="analysis"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_ANALYSIS_MANAGE}>
                      <Analysis />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="system"
                  element={
                    <RequireCapabilities anyOf={OPS_HEALTH_VIEW}>
                      <SystemHealth />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="product"
                  element={
                    <RequireCapabilities anyOf={OPS_HEALTH_VIEW}>
                      <Product />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="playback"
                  element={
                    <RequireCapabilities anyOf={OPS_HEALTH_VIEW}>
                      <PlaybackDelivery />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="logs"
                  element={
                    <RequireCapabilities anyOf={OPS_LOGS_VIEW}>
                      <Logs />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="backups"
                  element={
                    <RequireCapabilities anyOf={BACKUPS_MANAGE}>
                      <Backups />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="errors"
                  element={
                    <RequireCapabilities anyOf={OPS_ERRORS_VIEW}>
                      <Errors />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="errors/:id"
                  element={
                    <RequireCapabilities anyOf={OPS_ERRORS_VIEW}>
                      <ErrorDetail />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="tasks"
                  element={
                    <RequireCapabilities anyOf={OPS_TASKS_MANAGE}>
                      <Tasks />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="playlists"
                  element={
                    <RequireCapabilities anyOf={SYSTEM_PLAYLISTS_WRITE}>
                      <Playlists />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="playlists/:playlistId"
                  element={
                    <RequireCapabilities anyOf={SYSTEM_PLAYLISTS_WRITE}>
                      <PlaylistEditor />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="stack"
                  element={
                    <RequireCapabilities anyOf={OPS_RUNTIME_MANAGE}>
                      <Stack />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="genres"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Genres />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="genres/:slug"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Genres />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="timeline"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Navigate to="/browse" replace />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="users"
                  element={
                    <RequireCapabilities anyOf={USERS_VIEW}>
                      <Users />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="roles"
                  element={
                    <RequireCapabilities anyOf={ROLES_VIEW}>
                      <Roles />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="discover"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_VIEW}>
                      <Discover />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="i18n"
                  element={
                    <RequireCapabilities anyOf={ADMIN_ACCESS}>
                      <I18nReview />
                    </RequireCapabilities>
                  }
                />
                {/* TEST_GAP: App's route table needs the full provider stack
                    (BrowserRouter, AuthProvider, the ops SSE stream), so this
                    one-line redirect is not unit-tested, like the redirects
                    above. /ai itself is gated by ai.config.read. */}
                <Route
                  path="ai-agents"
                  element={<Navigate to="/ai" replace />}
                />
                <Route
                  path="ai"
                  element={
                    <RequireCapabilities anyOf={["ai.config.read"]}>
                      <AiModels />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="settings"
                  element={
                    <RequireCapabilities anyOf={SETTINGS_MANAGE}>
                      <Settings />
                    </RequireCapabilities>
                  }
                />
                <Route path="profile" element={<ProfileRedirect />} />
                <Route
                  path="new-releases"
                  element={
                    <RequireCapabilities anyOf={RELEASE_CURATION}>
                      <NewReleases />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="upcoming"
                  element={
                    <RequireCapabilities anyOf={UPCOMING_CURATION}>
                      <Upcoming />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="bandcamp"
                  element={
                    <RequireCapabilities anyOf={BANDCAMP_MANAGE}>
                      <Bandcamp />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="federation"
                  element={
                    <RequireCapabilities anyOf={FEDERATION_NODES_VIEW}>
                      <Federation />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="global-catalog"
                  element={
                    <RequireCapabilities anyOf={FEDERATION_NODES_VIEW}>
                      <GlobalCatalog />
                    </RequireCapabilities>
                  }
                />
                <Route
                  path="brain"
                  element={
                    <RequireCapabilities anyOf={LIBRARY_METADATA_WRITE}>
                      <CrateBrain />
                    </RequireCapabilities>
                  }
                />
                {/* The page was "Catalog facets" before it became the Crate
                    Brain integration page; old links open its Artist facets
                    section (covered in CrateBrain.test.tsx). */}
                <Route
                  path="catalog-facets"
                  element={<CatalogFacetsRedirect />}
                />
              </Route>
            </Routes>
          </Suspense>
        </TooltipProvider>
        <Toaster {...toasterConfig} theme="dark" position="bottom-right" />
      </AuthProvider>
    </BrowserRouter>
  );
}
