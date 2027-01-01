import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { toast } from "sonner";

import { OpsPageHero } from "@/components/admin/ops-surfaces";
import { DiscographyBatchReview } from "@/components/acquisition/discography/DiscographyBatchReview";
import { DiscographySelectionList } from "@/components/acquisition/discography/DiscographySelectionList";
import {
  BATCH_STATUS_LABEL,
  isActiveBatchStatus,
  isDownloadSettled,
  isSearchSettled,
  MB_OUTAGE_COPY,
  parseApiError,
} from "@/components/acquisition/discography/discographyStatus";
import type {
  DiscographyBatch,
  DiscographyBatchCreateRequest,
  DiscographyBatchCreateResponse,
  DiscographyDownloadRequest,
  DiscographyItem,
  DiscographyReleaseGroup,
  DiscographyView,
  TaskEnqueueResponse,
} from "@/components/acquisition/discography/discographyTypes";
import { useApi } from "@/hooks/use-api";
import { useTaskEvents } from "@/hooks/use-task-events";
import { api } from "@/lib/api";
import { ConfirmDialog } from "@crate/ui/composites/ConfirmDialog";
import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { ActionGroup } from "@crate/ui/primitives/ActionGroup";
import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { ProgressHairline } from "@crate/ui/primitives/ProgressHairline";
import { Button } from "@crate/ui/shadcn/button";

const DISCOGRAPHY_API = "/api/acquisition/discography";
const TERMINAL_TASK_STATUSES = new Set(["completed", "failed", "cancelled"]);

function BackLink() {
  return (
    <Link
      to="/download"
      className="link-accent inline-flex min-h-11 items-center text-sm"
    >
      Back to Acquisition
    </Link>
  );
}

export function SoulseekDiscography() {
  const { batchId } = useParams();
  return batchId ? <BatchScreen batchId={batchId} /> : <NewBatchScreen />;
}

type SelectionState =
  | { kind: "loading" }
  | { kind: "unavailable" }
  | { kind: "error"; message: string }
  | { kind: "ready"; view: DiscographyView };

function NewBatchScreen() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const mbid = params.get("mbid") ?? "";
  const artist = params.get("artist") ?? "";
  const artistIdParam = params.get("artistId");
  const artistId = artistIdParam ? Number(artistIdParam) : null;

  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<SelectionState>({ kind: "loading" });
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const [upgrades, setUpgrades] = useState<Record<string, boolean>>({});
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (!mbid) return;
    let cancelled = false;
    setState({ kind: "loading" });
    api<DiscographyView>(
      `/api/acquisition/musicbrainz/artists/${encodeURIComponent(mbid)}/discography?artist_name=${encodeURIComponent(artist)}`,
    )
      .then((view) => {
        if (!cancelled) setState({ kind: "ready", view });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        const parsed = parseApiError(error);
        setState(
          parsed.status === 503
            ? { kind: "unavailable" }
            : { kind: "error", message: parsed.detail || "Request failed" },
        );
      });
    return () => {
      cancelled = true;
    };
  }, [mbid, artist, attempt]);

  const groups = state.kind === "ready" ? state.view.release_groups : [];
  const maxAlbums = state.kind === "ready" ? state.view.max_albums : null;
  // The default selection never exceeds the batch limit: the first groups win.
  const defaultSelected = useMemo(() => {
    const defaults = groups.filter(
      (group) => !group.in_library && group.default_selected,
    );
    return new Set(
      (maxAlbums == null ? defaults : defaults.slice(0, maxAlbums)).map(
        (group) => group.release_group_mbid,
      ),
    );
  }, [groups, maxAlbums]);
  const isUpgrade = (group: DiscographyReleaseGroup) =>
    upgrades[group.release_group_mbid] ?? false;
  // An owned album is only searched with "Search better quality" on.
  const isSelected = (group: DiscographyReleaseGroup) =>
    group.in_library
      ? isUpgrade(group)
      : (toggled[group.release_group_mbid] ??
        defaultSelected.has(group.release_group_mbid));
  const selected = groups.filter(isSelected);
  const overLimit = maxAlbums != null && selected.length > maxAlbums;

  async function createBatch() {
    if (creating || selected.length === 0 || overLimit) return;
    setCreating(true);
    const body: DiscographyBatchCreateRequest = {
      artist_mbid: mbid,
      artist_name:
        artist || (state.kind === "ready" ? state.view.artist_name : ""),
      library_artist_id:
        artistId != null && Number.isFinite(artistId) ? artistId : null,
      items: selected.map((group) => ({
        release_group_mbid: group.release_group_mbid,
        upgrade: group.in_library && isUpgrade(group),
      })),
    };
    try {
      const created = await api<DiscographyBatchCreateResponse>(
        DISCOGRAPHY_API,
        "POST",
        body,
      );
      navigate(`/download/discography/${created.batch_id}`);
    } catch (error) {
      const parsed = parseApiError(error);
      if (parsed.status === 409 && parsed.batchId) {
        toast.info("This artist already has an active batch");
        navigate(`/download/discography/${parsed.batchId}`);
        return;
      }
      toast.error(
        parsed.status === 503
          ? MB_OUTAGE_COPY
          : parsed.detail || "Could not create the batch",
      );
      setCreating(false);
    }
  }

  return (
    <div className="space-y-6">
      <BackLink />
      <OpsPageHero title="Soulseek discography" description={artist} />
      {!mbid ? (
        <ErrorState message="Choose an artist from MusicBrainz in Acquisition first." />
      ) : state.kind === "loading" ? (
        <LoadingState label="Loading discography" />
      ) : state.kind === "unavailable" ? (
        <ErrorState
          message={MB_OUTAGE_COPY}
          onRetry={() => setAttempt((n) => n + 1)}
        />
      ) : state.kind === "error" ? (
        <ErrorState
          message={state.message}
          onRetry={() => setAttempt((n) => n + 1)}
        />
      ) : groups.length === 0 ? (
        <ErrorState
          kind="notFound"
          message="MusicBrainz lists no albums for this artist."
          onRetry={() => setAttempt((n) => n + 1)}
        />
      ) : (
        <>
          <DiscographySelectionList
            groups={groups}
            isSelected={isSelected}
            isUpgrade={isUpgrade}
            onToggle={(group, checked) =>
              setToggled((prev) => ({
                ...prev,
                [group.release_group_mbid]: checked,
              }))
            }
            onUpgrade={(group, enabled) => {
              setUpgrades((prev) => ({
                ...prev,
                [group.release_group_mbid]: enabled,
              }));
            }}
          />
          {maxAlbums != null ? (
            <div className="space-y-1">
              <MonoLabel as="p">{`${selected.length} / ${maxAlbums} selected`}</MonoLabel>
              {overLimit ? (
                <p
                  id="discography-over-limit"
                  role="alert"
                  className="m-0 text-sm text-state-warning-text"
                >
                  {`A batch holds at most ${maxAlbums} albums. Deselect ${selected.length - maxAlbums} to continue.`}
                </p>
              ) : null}
            </div>
          ) : null}
          <ActionGroup label="Batch actions">
            <Button
              disabled={selected.length === 0 || overLimit}
              aria-describedby={
                overLimit ? "discography-over-limit" : undefined
              }
              loading={creating}
              onClick={() => void createBatch()}
            >
              Search {selected.length} albums on Soulseek
            </Button>
          </ActionGroup>
        </>
      )}
    </div>
  );
}

const BATCH_REFRESH_INTERVAL_MS = 5_000;

interface TaskDetail {
  id: string;
  status: string;
}

function BatchScreen({ batchId }: { batchId: string }) {
  const batchState = useApi<DiscographyBatch>(
    `${DISCOGRAPHY_API}/${encodeURIComponent(batchId)}`,
  );
  const { data: batch, refetch: refetchBatch } = batchState;
  const taskId = batch?.task_id ?? null;
  const active = batch ? isActiveBatchStatus(batch.status) : false;
  const taskState = useApi<TaskDetail>(
    active && taskId ? `/api/tasks/${encodeURIComponent(taskId)}` : null,
  );
  const { refetch: refetchTask } = taskState;

  const { events, done } = useTaskEvents(taskId);
  const latestEvent = events[events.length - 1] ?? null;
  const doneStatus = done?.status ?? null;
  useEffect(() => {
    if (!latestEvent && !doneStatus) return;
    refetchBatch();
    refetchTask();
  }, [latestEvent, doneStatus, refetchBatch, refetchTask]);

  // The driver task only writes progress to the database and emits no task
  // events while it searches or waits between runs, so poll while active.
  useEffect(() => {
    if (!active) return;
    const refreshIfVisible = () => {
      if (document.visibilityState !== "visible") return;
      refetchBatch();
      refetchTask();
    };
    const timer = window.setInterval(
      refreshIfVisible,
      BATCH_REFRESH_INTERVAL_MS,
    );
    document.addEventListener("visibilitychange", refreshIfVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshIfVisible);
    };
  }, [active, refetchBatch, refetchTask]);

  const [checked, setChecked] = useState<Record<number, boolean>>({});
  const [picked, setPicked] = useState<Record<number, number>>({});
  const [downloading, setDownloading] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [confirmingCancel, setConfirmingCancel] = useState(false);

  const isChecked = useCallback(
    (item: DiscographyItem) =>
      checked[item.id] ??
      // An incomplete candidate is never preselected; the admin may still pick it.
      (item.status === "found" &&
        !item.candidates[picked[item.id] ?? item.selected_candidate ?? 0]
          ?.cannot_complete),
    [checked, picked],
  );
  const candidateIndex = useCallback(
    (item: DiscographyItem) => picked[item.id] ?? item.selected_candidate ?? 0,
    [picked],
  );

  const selections = useMemo(
    () =>
      (batch?.items ?? [])
        .filter(
          (item) =>
            (item.status === "found" || item.status === "doubtful") &&
            item.candidates.length > 0 &&
            isChecked(item),
        )
        .map((item) => ({
          item_id: item.id,
          candidate_index: candidateIndex(item),
        })),
    [batch, isChecked, candidateIndex],
  );

  if (batchState.error && !batch) {
    return (
      <div className="space-y-6">
        <BackLink />
        <OpsPageHero title="Soulseek discography" description="" />
        <ErrorState
          message={parseApiError(new Error(batchState.error)).detail}
          onRetry={refetchBatch}
        />
      </div>
    );
  }
  if (!batch) {
    return (
      <div className="space-y-6">
        <BackLink />
        <OpsPageHero title="Soulseek discography" description="" />
        <LoadingState label="Loading batch" />
      </div>
    );
  }

  const taskStatus =
    taskState.data && taskState.data.id === taskId
      ? taskState.data.status
      : null;
  const stopped =
    active && taskStatus != null && TERMINAL_TASK_STATUSES.has(taskStatus);
  const items = batch.items;

  async function startDownloads() {
    if (downloading || selections.length === 0) return;
    setDownloading(true);
    const body: DiscographyDownloadRequest = { selections };
    try {
      await api<TaskEnqueueResponse>(
        `${DISCOGRAPHY_API}/${batchId}/download`,
        "POST",
        body,
      );
      toast.success("Downloads started");
    } catch (error) {
      toast.error(
        parseApiError(error).detail || "Could not start the downloads",
      );
    } finally {
      setDownloading(false);
      refetchBatch();
    }
  }

  async function resume() {
    if (resuming) return;
    setResuming(true);
    try {
      await api<TaskEnqueueResponse>(
        `${DISCOGRAPHY_API}/${batchId}/resume`,
        "POST",
      );
      toast.success("Batch resumed");
    } catch (error) {
      toast.error(parseApiError(error).detail || "Could not resume the batch");
    } finally {
      setResuming(false);
      refetchBatch();
      refetchTask();
    }
  }

  async function cancelBatch() {
    try {
      await api<DiscographyBatch>(
        `${DISCOGRAPHY_API}/${batchId}/cancel`,
        "POST",
      );
      toast.success("Batch cancelled");
    } finally {
      // A conflict means the batch moved on: show its real state either way.
      refetchBatch();
      refetchTask();
    }
  }

  const downloads = items.filter((item) =>
    ["queued", "downloading", "completed", "failed"].includes(item.status),
  );
  const progress =
    batch.status === "searching"
      ? {
          label: "Search progress",
          done: items.filter((item) => isSearchSettled(item.status)).length,
          total: items.length,
          noun: "searched",
        }
      : batch.status === "downloading"
        ? {
            label: "Download progress",
            done: downloads.filter((item) => isDownloadSettled(item.status))
              .length,
            total: downloads.length,
            noun: "finished",
          }
        : null;

  return (
    <div className="space-y-6">
      <BackLink />
      <OpsPageHero
        title="Soulseek discography"
        description={batch.artist_name}
      />
      {stopped ? (
        <ErrorState
          message="This batch stopped before finishing."
          action={
            <Button
              variant="outline"
              size="sm"
              loading={resuming}
              onClick={() => void resume()}
            >
              Resume
            </Button>
          }
        />
      ) : null}
      {batch.status === "cancelled" || batch.status === "interrupted" ? (
        <MonoLabel as="p">
          {`This batch was ${BATCH_STATUS_LABEL[batch.status].toLowerCase()}.`}
        </MonoLabel>
      ) : null}
      {batch.error ? (
        <p className="m-0 text-sm text-state-warning-text">{batch.error}</p>
      ) : null}
      {progress && progress.total > 0 ? (
        <div className="space-y-2">
          <MonoLabel as="p">{`${progress.done} of ${progress.total} albums ${progress.noun}`}</MonoLabel>
          <ProgressHairline
            label={progress.label}
            value={progress.done / progress.total}
            valueText={`${progress.done} of ${progress.total} albums ${progress.noun}`}
          />
        </div>
      ) : null}
      <DiscographyBatchReview
        items={items}
        interactive={batch.status === "review"}
        isChecked={isChecked}
        candidateIndex={candidateIndex}
        onToggle={(item, value) =>
          setChecked((prev) => ({ ...prev, [item.id]: value }))
        }
        onCandidate={(item, index) =>
          setPicked((prev) => ({ ...prev, [item.id]: index }))
        }
      />
      {active || batch.status === "review" ? (
        <ActionGroup label="Batch actions">
          {batch.status === "review" ? (
            <Button
              disabled={selections.length === 0}
              loading={downloading}
              onClick={() => void startDownloads()}
            >
              Download {selections.length} albums
            </Button>
          ) : null}
          <Button variant="outline" onClick={() => setConfirmingCancel(true)}>
            Cancel batch
          </Button>
        </ActionGroup>
      ) : null}
      <ConfirmDialog
        open={confirmingCancel}
        onOpenChange={setConfirmingCancel}
        title="Cancel this batch?"
        description="Albums already downloading will finish; the rest are skipped."
        confirmLabel="Cancel batch"
        cancelLabel="Keep batch"
        tone="danger"
        onConfirm={cancelBatch}
        onError={(error) =>
          toast.error(
            parseApiError(error).detail || "Could not cancel the batch",
          )
        }
      />
    </div>
  );
}
