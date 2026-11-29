import {
  PageHeaderAction,
  PageHeaderActions,
  PageHeaderLayout,
} from "@/components/layout/PageHeader";
import {
  RefreshCw as HeaderRefreshCw,
  Wrench as HeaderWrench,
  Loader2,
} from "lucide-react";
import { useEffect, useReducer, useRef, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { getDashboardModel } from "@/components/admin/dashboard-model";
import { getOverviewModel } from "@/components/admin/overview/overview-model";
import { OverviewProblems } from "@/components/admin/overview/OverviewProblems";
import { OverviewDot } from "@/components/admin/overview/OverviewStateMark";
import { OverviewSubsystems } from "@/components/admin/overview/OverviewSubsystems";
import { useAuth } from "@/contexts/AuthContext";
import { useOpsSnapshot } from "@/contexts/OpsSnapshotContext";
import { api } from "@/lib/api";
import { waitForTask } from "@/lib/tasks";
import { InstrumentPanel } from "@crate/ui/primitives/InstrumentPanel";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { ProgressHairline } from "@crate/ui/primitives/ProgressHairline";
import { AppModal, ModalBody } from "@crate/ui/primitives/AppModal";
import { ConfirmDialog } from "@crate/ui/composites/ConfirmDialog";
import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { Button } from "@crate/ui/shadcn/button";
import { EmptyState } from "@crate/ui/domain/lists/EmptyState";

function ReportTime({ value }: { value: string | null }) {
  return value ? (
    <time dateTime={value}>{new Date(value).toLocaleString()}</time>
  ) : (
    <span>Time unavailable</span>
  );
}
const VISIBLE_TASKS = 3;

export function Dashboard() {
  const {
    data: opsSnapshot,
    loading: loadingSnapshot,
    error: snapshotError,
    refresh,
  } = useOpsSnapshot();
  const { isAdmin, hasCapability } = useAuth();
  const [maintenanceOpen, setMaintenanceOpen] = useState(false);
  const [maintenanceBusy, setMaintenanceBusy] = useState(false);
  const maintenanceBusyRef = useRef(false);
  const maintenanceController = useRef<AbortController | null>(null);
  useEffect(() => () => maintenanceController.current?.abort(), []);
  const [showWipeConfirm, setShowWipeConfirm] = useState(false);
  const [showRebuildConfirm, setShowRebuildConfirm] = useState(false);
  const [, expireReport] = useReducer((version: number) => version + 1, 0);
  const expiry = opsSnapshot?.snapshot?.stale_after;
  // Expire the displayed report at the producer's deadline, without polling or another stream.
  useEffect(() => {
    const deadline = expiry ? Date.parse(expiry) : NaN;
    if (!Number.isFinite(deadline) || deadline <= Date.now()) return;
    let timer: ReturnType<typeof setTimeout>;
    function schedule() {
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        expireReport();
        return;
      }
      timer = setTimeout(schedule, Math.min(remaining + 1, 2147483647));
    }
    schedule();
    return () => clearTimeout(timer);
  }, [expiry]);
  if (!opsSnapshot)
    return loadingSnapshot ? (
      <LoadingState label="Loading dashboard" />
    ) : (
      <ErrorState
        message={
          snapshotError
            ? "Failed to load dashboard"
            : "No dashboard report available"
        }
        onRetry={() => void refresh(true)}
      />
    );
  const now = Date.now();
  const model = getDashboardModel(opsSnapshot, snapshotError, now);
  const overview = getOverviewModel(opsSnapshot.overview, model.freshness, now);
  const muted = model.freshness !== "current";
  const canTasks = hasCapability("ops.tasks.manage"),
    canAnalysis = hasCapability("library.analysis.manage");
  const canSync = hasCapability("library.import.manage"),
    canMaintain = isAdmin && hasCapability("library.maintenance.manage");
  async function runMaintenanceTask(
    path: string,
    queued: string,
    completed: string,
    failure: string,
    body?: Record<string, unknown>,
  ) {
    if (maintenanceBusyRef.current) return;
    maintenanceBusyRef.current = true;
    setMaintenanceBusy(true);
    const controller = new AbortController();
    maintenanceController.current = controller;
    try {
      let response: { task_id: string };
      try {
        response = body
          ? await api<{ task_id: string }>(path, "POST", body)
          : await api<{ task_id: string }>(path, "POST");
      } catch {
        throw new Error(failure);
      }
      toast.success(queued);
      const task = await waitForTask(
        response.task_id,
        10 * 60 * 1000,
        controller.signal,
      );
      if (task.status !== "completed")
        throw new Error(task.error || `Library task ${task.status}`);
      toast.success(completed);
      await refresh(true);
    } finally {
      maintenanceBusyRef.current = false;
      maintenanceController.current = null;
      setMaintenanceBusy(false);
    }
  }
  async function triggerLibrarySync() {
    try {
      await runMaintenanceTask(
        "/api/tasks/sync-library",
        "Library sync started",
        "Library sync complete",
        "Sync already running or failed",
      );
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError"))
        toast.error(
          error instanceof Error ? error.message : "Library sync failed",
        );
    }
  }
  return (
    <div className="grid min-w-0 gap-8 pb-6">
      <PageHeaderLayout
        as="header"
        actions={
          <PageHeaderActions>
            <PageHeaderAction
              label="Refresh"
              onClick={() => void refresh(true)}
            >
              <HeaderRefreshCw
                data-admin-ux="header-refresh"
                aria-hidden="true"
              />
            </PageHeaderAction>
            {canSync || canMaintain ? (
              <PageHeaderAction
                label="Maintenance"
                onClick={() => setMaintenanceOpen(true)}
              >
                <HeaderWrench
                  data-admin-ux="header-maintenance"
                  aria-hidden="true"
                />
              </PageHeaderAction>
            ) : null}
          </PageHeaderActions>
        }
      >
        <div>
          <h1 className="crate-page-title">Dashboard</h1>
          <p
            role="status"
            aria-live="polite"
            className="mt-3 flex items-baseline gap-2 text-base font-medium text-text-primary"
          >
            <OverviewDot tone={overview.tone} />
            <span>{overview.sentence}</span>
          </p>
          {overview.scope ? (
            <p className="mt-1 font-mono text-label font-normal tabular-nums text-text-muted">
              {overview.scope}
            </p>
          ) : null}
        </div>
      </PageHeaderLayout>
      <OverviewProblems
        problems={overview.problems}
        allProblems={overview.allProblems}
        moreCount={overview.moreCount}
        silenced={overview.silenced}
        now={now}
        muted={muted}
        onChange={() => void refresh(true)}
      />
      <OverviewSubsystems subsystems={overview.subsystems} muted={muted} />
      <InstrumentPanel
        as="section"
        headingLevel={2}
        summary="Work in progress"
        label={{ accent: "03", children: "Work in progress" }}
        meta={`${model.freshness !== "current" ? "Last report · " : ""}${model.running ?? "—"} running · ${model.waiting ?? "—"} waiting`}
      >
        {model.running === null || model.waiting === null ? (
          <p className="mb-4 text-sm text-text-muted">
            Task queue totals unavailable.
          </p>
        ) : null}
        {model.work.length > 0 ? (
          <ul className="divide-y divide-border-quiet border-y border-border-quiet">
            {model.work.slice(0, VISIBLE_TASKS).map((task) => (
              <li key={task.id} className="grid min-w-0 gap-3 py-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    {task.status === "running" ? (
                      <Loader2
                        size={14}
                        aria-hidden="true"
                        data-admin-ux="dashboard-running-task"
                        className="shrink-0 animate-spin text-accent-action-hi"
                      />
                    ) : null}
                    {canTasks ? (
                      <Link
                        to={`/tasks?task=${encodeURIComponent(task.id)}`}
                        className="inline-flex min-h-11 min-w-0 items-center break-words text-sm font-medium underline decoration-border-quiet underline-offset-4 hover:decoration-accent-action-hi"
                      >
                        {task.label}
                      </Link>
                    ) : (
                      <span className="min-w-0 break-words text-sm font-medium">
                        {task.label}
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-label font-normal text-text-muted">
                    {task.status}
                  </span>
                </div>
                <p className="m-0 break-words text-sm text-text-muted">
                  {task.detail}
                </p>
                {task.percent !== null ? (
                  <div className="crate-form-field">
                    <MonoLabel as="div">
                      Reported progress · {task.quantity ?? `${task.percent}%`}
                    </MonoLabel>
                    <ProgressHairline
                      label={`Reported progress: ${task.label}`}
                      value={task.percent / 100}
                      valueText={
                        task.quantity
                          ? `${task.quantity} (${task.percent}%)`
                          : `${task.percent}%`
                      }
                    />
                  </div>
                ) : null}
                <div className="font-mono text-label font-normal tabular-nums text-text-subtle">
                  Updated <ReportTime value={task.updatedAt} />
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState title="No task rows reported" />
        )}
        {model.work.length > VISIBLE_TASKS ? (
          <p className="mt-3 text-sm text-text-muted">
            Showing {VISIBLE_TASKS} of {model.work.length} reported tasks.
          </p>
        ) : null}
        {model.analysisReported && model.analysisFreshness !== "current" ? (
          <p className="mt-4 text-sm text-text-muted">
            {model.analysisFreshness === "stale"
              ? "Background analysis report out of date."
              : "Background analysis report freshness unknown."}
          </p>
        ) : null}
        {model.daemons.length > 0 ? (
          <ul
            aria-label="Background analysis activity"
            className="mt-4 grid gap-2"
          >
            {model.daemons.map((item) => (
              <li
                key={item.label}
                className="flex flex-wrap justify-between gap-2 text-sm"
              >
                <span>{item.label}</span>
                <span className="font-mono text-label font-normal tabular-nums text-text-muted">
                  {item.active}{" "}
                  {model.analysisFreshness === "current"
                    ? "reported active"
                    : "last reported active"}
                </span>
              </li>
            ))}
          </ul>
        ) : !model.analysisReported ? (
          <p className="mt-4 text-sm text-text-muted">
            Background analysis activity unavailable.
          </p>
        ) : null}
        <div className="mt-5 grid gap-3 border-t border-border-quiet pt-4">
          {[
            { label: "Last completed", task: model.lastCompleted },
            { label: "Last recorded failure", task: model.lastFailed },
          ].map(({ label, task }) =>
            task ? (
              <div
                key={label}
                className="flex flex-wrap items-baseline justify-between gap-2 text-sm"
              >
                <span className="text-text-muted">
                  {label} · {task.label}
                </span>
                <span className="font-mono text-label font-normal tabular-nums text-text-subtle">
                  <ReportTime value={task.updatedAt} />
                </span>
              </div>
            ) : null,
          )}
          <div className="flex flex-wrap gap-2">
            {canTasks ? (
              <Button asChild variant="ghost">
                <Link to="/tasks">All tasks</Link>
              </Button>
            ) : null}
            {canAnalysis ? (
              <Button asChild variant="ghost">
                <Link to="/analysis">Analysis details</Link>
              </Button>
            ) : null}
          </div>
        </div>
      </InstrumentPanel>
      <InstrumentPanel
        as="section"
        headingLevel={2}
        summary="Pulse"
        label={{ accent: "04", children: "Pulse" }}
      >
        <p className="m-0 break-words font-mono text-label font-normal tabular-nums text-text-muted">
          {overview.pulse ?? "Usage pulse not reported."}
        </p>
      </InstrumentPanel>
      <AppModal
        open={maintenanceOpen && (canSync || canMaintain)}
        onClose={() => setMaintenanceOpen(false)}
        title="Library maintenance"
        eyebrow="Maintenance"
        description="Library operations. Rebuild and wipe require typed confirmation."
        closeLabel="Close maintenance"
        closeOnEscape={
          !showWipeConfirm && !showRebuildConfirm && !maintenanceBusy
        }
        closeOnOverlay={
          !showWipeConfirm && !showRebuildConfirm && !maintenanceBusy
        }
        closeDisabled={showWipeConfirm || showRebuildConfirm || maintenanceBusy}
        size="sm"
      >
        <ModalBody className="grid gap-6 px-6 py-5">
          {canSync ? (
            <Button
              variant="outline"
              disabled={maintenanceBusy}
              aria-busy={maintenanceBusy}
              onClick={() => void triggerLibrarySync()}
            >
              Sync library
            </Button>
          ) : null}
          {canMaintain ? (
            <div className="grid gap-3 border-t border-border-quiet pt-5">
              <MonoLabel>Database maintenance</MonoLabel>
              <Button
                variant="outline"
                disabled={maintenanceBusy}
                onClick={() => setShowRebuildConfirm(true)}
              >
                Rebuild library
              </Button>
              <Button
                variant="outline"
                disabled={maintenanceBusy}
                onClick={() => setShowWipeConfirm(true)}
              >
                Wipe database
              </Button>
            </div>
          ) : null}
        </ModalBody>
      </AppModal>
      <ConfirmDialog
        open={showRebuildConfirm}
        onOpenChange={setShowRebuildConfirm}
        title="Rebuild Library"
        description="This will wipe the entire library database and rebuild from scratch. This includes: wipe DB, health check, repair, full sync, and re-enrichment. This may take a while."
        confirmLabel="Rebuild Library"
        tone="danger"
        onConfirm={() =>
          runMaintenanceTask(
            "/api/manage/rebuild",
            "Library rebuild started",
            "Library rebuild complete",
            "Failed to start rebuild",
          )
        }
        onError={(error) =>
          toast.error(
            error instanceof Error ? error.message : "Library rebuild failed",
          )
        }
        eyebrow="Confirm action"
        consequence="Resets library database · health check · repair · full sync · re-enrichment"
        confirmation={{ value: "REBUILD", label: "Type REBUILD to confirm" }}
      />

      <ConfirmDialog
        open={showWipeConfirm}
        onOpenChange={setShowWipeConfirm}
        title="Wipe Library Database"
        description="This will permanently delete ALL library data (artists, albums, tracks) from the database. Files on disk will NOT be affected. This action cannot be undone."
        confirmLabel="Wipe Database"
        tone="danger"
        onConfirm={() =>
          runMaintenanceTask(
            "/api/manage/wipe",
            "Library database wipe queued",
            "Library database wiped",
            "Failed to wipe database",
            { rebuild: false },
          )
        }
        onError={(error) =>
          toast.error(
            error instanceof Error ? error.message : "Library wipe failed",
          )
        }
        eyebrow="Confirm action"
        consequence="Database only · files remain on disk"
        confirmation={{ value: "WIPE", label: "Type WIPE to confirm" }}
      />
    </div>
  );
}
