import { useEffect, useId, useState } from "react";

import { OpsSurface } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import { cn, formatBytes } from "@/lib/utils";
import { ChevronRight } from "@crate/ui/icons";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { ProgressHairline } from "@crate/ui/primitives/ProgressHairline";

import {
  FILE_STATE_INFO,
  abandonedPeersOf,
  abandonReasonLabel,
  disclosureLabel,
  downloadStatusOf,
  formatCandidate,
  itemStatusInfo,
  peerPosition,
} from "./discographyStatus";
import type {
  DiscographyAbandonedPeer,
  DiscographyItem,
  DiscographyItemProgress,
  DiscographyItemTransfers,
} from "./discographyTypes";

const DETAIL_REFRESH_INTERVAL_MS = 5_000;

function formatSpeed(bytesPerSecond: number): string {
  return `${formatBytes(bytesPerSecond)}/s`;
}

function progressRatio(progress: DiscographyItemProgress): number | undefined {
  if (progress.bytes_total > 0)
    return progress.bytes_done / progress.bytes_total;
  if (progress.files_total > 0)
    return progress.files_done / progress.files_total;
  return undefined;
}

/**
 * Albums of a batch outside review: one card per album, in the Acquisition
 * queue pattern, with live slskd progress and an expandable transfer detail.
 */
export function DiscographyDownloadList({
  batchId,
  items,
}: {
  batchId: string;
  items: DiscographyItem[];
}) {
  return (
    <ol aria-label="Albums" className="m-0 grid list-none gap-3 p-0">
      {items.map((item) => (
        <li key={item.id}>
          <DownloadRow batchId={batchId} item={item} />
        </li>
      ))}
    </ol>
  );
}

function DownloadRow({
  batchId,
  item,
}: {
  batchId: string;
  item: DiscographyItem;
}) {
  const [open, setOpen] = useState(false);
  const titleId = useId();
  const detailId = useId();
  const status = itemStatusInfo(item.status);
  const download =
    item.status === "downloading" ? downloadStatusOf(item) : null;
  const progress = item.progress ?? null;
  const peer = peerPosition(progress ?? download);
  const searching = download?.phase === "searching";
  const live = item.status === "downloading";
  const history = abandonedPeersOf(item);
  // A running download has transfers to inspect; a finished album keeps the
  // peers it abandoned.
  const expandable = live || history.length > 0;
  const shown =
    item.candidates[item.selected_candidate ?? 0] ?? item.candidates[0];

  return (
    <OpsSurface
      as="article"
      aria-labelledby={titleId}
      className="grid gap-3 px-3 py-3 sm:px-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="grid min-w-0 flex-1 gap-1">
          <div
            id={titleId}
            className="text-sm font-semibold text-text-primary wrap-anywhere"
          >
            {item.title}
          </div>
          {download ? (
            <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-text-muted">
              {searching ? (
                <span>Searching Soulseek for new peers</span>
              ) : download.username ? (
                <span className="wrap-anywhere">{download.username}</span>
              ) : null}
              {!searching && download.quality ? (
                <span className="font-mono text-text-subtle">
                  {download.quality}
                </span>
              ) : null}
              {!searching && peer ? (
                <span className="font-mono tabular-nums">{peer}</span>
              ) : null}
              {progress && progress.speed > 0 ? (
                <span className="font-mono tabular-nums">
                  {formatSpeed(progress.speed)}
                </span>
              ) : null}
            </div>
          ) : shown ? (
            <MonoLabel as="p">{formatCandidate(shown)}</MonoLabel>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <InfoBadge tone={status.tone}>{status.label}</InfoBadge>
          {expandable ? (
            <button
              type="button"
              aria-expanded={open}
              aria-controls={detailId}
              aria-label={disclosureLabel(open, item.title)}
              title={disclosureLabel(open, item.title)}
              onClick={() => setOpen((value) => !value)}
              className="flex size-8 items-center justify-center rounded-md text-text-muted pointer-coarse:size-11 hover:text-text-primary"
            >
              <ChevronRight
                data-admin-ux="discography-row-disclosure"
                aria-hidden="true"
                className={cn(
                  "transition-transform duration-200 motion-reduce:transition-none",
                  open && "rotate-90",
                )}
              />
            </button>
          ) : null}
        </div>
      </div>
      {progress ? (
        <div className="grid gap-2">
          <ProgressHairline
            label={`${item.title} download progress`}
            value={progressRatio(progress)}
            valueText={`${progress.files_done} of ${progress.files_total} files, ${formatBytes(progress.bytes_done)} of ${formatBytes(progress.bytes_total)}`}
          />
          <div className="flex flex-wrap justify-between gap-x-4 gap-y-1 font-mono text-xs tabular-nums text-text-subtle">
            <span>{`${progress.files_done} of ${progress.files_total} files`}</span>
            <span>{`${formatBytes(progress.bytes_done)} of ${formatBytes(progress.bytes_total)}`}</span>
          </div>
        </div>
      ) : null}
      {item.error ? (
        <p className="m-0 text-xs text-state-warning-text">{item.error}</p>
      ) : null}
      {expandable && open ? (
        <div id={detailId}>
          {live ? (
            <TransferDetail batchId={batchId} itemId={item.id} />
          ) : (
            <div className="grid gap-4 border-t border-border-quiet pt-3">
              <AbandonedPeers peers={history} />
            </div>
          )}
        </div>
      ) : null}
    </OpsSurface>
  );
}

/** Mounted only while a row is expanded: the detail is fetched on demand. */
function TransferDetail({
  batchId,
  itemId,
}: {
  batchId: string;
  itemId: number;
}) {
  const { data, error, refetch } = useApi<DiscographyItemTransfers>(
    `/api/acquisition/discography/${encodeURIComponent(batchId)}/items/${itemId}/transfers`,
  );

  useEffect(() => {
    const refreshIfVisible = () => {
      if (document.visibilityState === "visible") refetch();
    };
    const timer = window.setInterval(
      refreshIfVisible,
      DETAIL_REFRESH_INTERVAL_MS,
    );
    return () => window.clearInterval(timer);
  }, [refetch]);

  if (!data) {
    return error ? (
      <p role="alert" className="m-0 text-xs text-state-warning-text">
        Could not load the transfers of this album.
      </p>
    ) : (
      <MonoLabel as="p" role="status">
        Loading transfers
      </MonoLabel>
    );
  }

  const peer = peerPosition(data);
  return (
    <div className="grid gap-4 border-t border-border-quiet pt-3">
      {data.live ? (
        <dl className="m-0 grid grid-cols-1 gap-2 sm:grid-cols-3">
          <div className="crate-form-field">
            <MonoLabel as="dt">Current peer</MonoLabel>
            <dd className="m-0 text-sm text-text-primary wrap-anywhere">
              {data.username}
            </dd>
          </div>
          <div className="crate-form-field">
            <MonoLabel as="dt">Quality</MonoLabel>
            <dd className="m-0 font-mono text-sm text-text-primary">
              {data.quality || "Unknown"}
            </dd>
          </div>
          <div className="crate-form-field">
            <MonoLabel as="dt">Attempt</MonoLabel>
            <dd className="m-0 font-mono text-sm tabular-nums text-text-primary">
              {peer ?? "Unknown"}
              {data.last_resort ? " · last resort" : ""}
            </dd>
          </div>
        </dl>
      ) : data.phase === "searching" ? (
        <MonoLabel as="p">Searching Soulseek for new peers</MonoLabel>
      ) : (
        <MonoLabel as="p">No transfer is running for this album</MonoLabel>
      )}
      {data.slskd_available === false ? (
        <p role="status" className="m-0 text-xs text-state-warning-text">
          Soulseek is not responding. File progress is unavailable.
        </p>
      ) : null}
      {data.files.length > 0 ? (
        <section className="grid gap-2">
          <MonoLabel as="h3">Files</MonoLabel>
          <HairlineList label="Files">
            {data.files.map((file) => {
              const state = FILE_STATE_INFO[file.state];
              return (
                <HairlineRow
                  key={file.path}
                  truncate={false}
                  muted={file.state === "pending" || file.state === "queued"}
                  trailing={
                    <span className="inline-flex items-center gap-2">
                      {file.state === "downloading" ? (
                        <span className="font-mono tabular-nums text-text-subtle">
                          {`${Math.round(file.percent)}%`}
                        </span>
                      ) : null}
                      <InfoBadge tone={state.tone}>{state.label}</InfoBadge>
                    </span>
                  }
                >
                  {file.filename}
                </HairlineRow>
              );
            })}
          </HairlineList>
        </section>
      ) : null}
      <AbandonedPeers peers={data.abandoned} />
    </div>
  );
}

function AbandonedPeers({ peers }: { peers: DiscographyAbandonedPeer[] }) {
  if (peers.length === 0) return null;
  return (
    <section className="grid gap-2">
      <MonoLabel as="h3">Abandoned peers</MonoLabel>
      <HairlineList label="Abandoned peers">
        {peers.map((entry, index) => (
          <HairlineRow
            key={`${entry.attempt ?? index}-${entry.username}`}
            index={entry.attempt ?? index + 1}
            truncate={false}
            trailing={
              <MonoLabel as="span">
                {abandonReasonLabel(entry.reason)}
              </MonoLabel>
            }
          >
            {entry.username}
          </HairlineRow>
        ))}
      </HairlineList>
    </section>
  );
}
