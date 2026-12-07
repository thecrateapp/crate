import { Link } from "react-router";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { Button } from "@crate/ui/shadcn/button";
import { OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { CRATE_BRAIN_PATH } from "@/lib/crate-brain";
import type { RegistryStatus } from "@/lib/catalog-registry";

const ERROR_TEXT: Record<string, string> = {
  timeout: "The catalog did not answer in time.",
  connection: "The catalog could not be reached.",
  http_status: "The catalog answered with an error.",
  too_large: "The catalog sent more than Crate reads.",
  bad_response: "The catalog sent an unexpected answer.",
};

function syncedAt(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/**
 * Which catalog the tab shows and how fresh it is. The sync itself is a
 * background task: this only queues it and says what happened last.
 */
export function RegistryStatusHeader({
  status,
  loading,
  canSync,
  syncing,
  onSync,
  onRetry,
}: {
  status: RegistryStatus | null;
  loading: boolean;
  canSync: boolean;
  syncing: boolean;
  onSync: () => void;
  onRetry: () => void;
}) {
  if (!status) {
    return loading ? (
      <p role="status" className="m-0 text-sm text-text-muted">
        Loading catalog state…
      </p>
    ) : (
      <OpsRefreshNotice
        message="Could not load the catalog state."
        onRetry={onRetry}
      />
    );
  }

  const busy = syncing || status.syncing;
  const syncButton =
    canSync && status.configured ? (
      <Button size="sm" disabled={busy} onClick={onSync}>
        {busy ? "Syncing…" : "Sync now"}
      </Button>
    ) : null;
  const shown = status.catalog_version;
  const time = syncedAt(status.synced_at);

  return (
    <div className="mb-5 grid gap-3" aria-label="Catalog state" role="group">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="m-0 text-sm text-text-secondary">
          {!status.configured ? (
            <>
              No catalog is configured.{" "}
              <Link
                to={`${CRATE_BRAIN_PATH}?view=artist-facets`}
                className="text-accent-action-hi underline"
              >
                Set it up in Crate Brain
              </Link>
              .
            </>
          ) : status.status === "never" ? (
            "Not synced yet. Sync to read the labels and scenes the catalog publishes."
          ) : shown ? (
            <>
              Catalog {shown}
              {time ? `, synced at ${time}` : ""}
            </>
          ) : (
            "Nothing from the catalog is stored."
          )}
        </p>
        <div className="flex items-center gap-2">
          {shown && status.status === "ok" ? (
            <InfoBadge>
              {status.counts?.labels ?? 0} labels, {status.counts?.scenes ?? 0}{" "}
              scenes
            </InfoBadge>
          ) : null}
          {syncButton}
        </div>
      </div>
      {status.status === "unsupported" ? (
        <p role="status" className="m-0 text-sm text-text-muted">
          This catalog is older than the featured labels: it publishes none, so
          nothing was replaced.
          {shown ? ` Showing catalog ${shown}.` : ""}
        </p>
      ) : null}
      {status.status === "error" ? (
        <OpsRefreshNotice
          message={`The last sync failed. ${
            ERROR_TEXT[status.error_code ?? ""] ?? "The catalog was not usable."
          }${shown ? ` Showing catalog ${shown}.` : ""}`}
          onRetry={canSync && status.configured ? onSync : onRetry}
          retrying={busy}
        />
      ) : null}
    </div>
  );
}
