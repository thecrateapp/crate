import { useState, type FormEvent, type ReactNode } from "react";
import { toast } from "sonner";

import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { FormField } from "@crate/ui/primitives/FormField";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";

import { OpsPanel } from "@/components/admin/ops-surfaces";
import { StatusBadge, type StatusTone } from "@/components/admin/StatusBadge";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  BRAIN_ERROR_TEXT,
  BRAIN_SOURCE_LABEL,
  CRATE_BRAIN_CONNECTION_CAPABILITY,
  crateBrainUrls,
  saveBrainConnection,
  testBrainConnection,
  type BrainConnection,
  type BrainConnectionTest,
  type BrainConnectionUpdate,
  type BrainCoverage,
  type BrainStatus,
} from "@/lib/crate-brain";
import { formatNumber } from "@/lib/utils";

export function connectionState(status: BrainStatus): {
  label: string;
  tone: StatusTone;
} {
  if (!status.configured) return { label: "Not configured", tone: "neutral" };
  if (status.reachable) return { label: "Connected", tone: "success" };
  return { label: "Unreachable", tone: "warning" };
}

export const COVERAGE_LABELS: readonly [keyof BrainCoverage, string][] = [
  ["artists", "Artists"],
  ["with_genres", "With genres"],
  ["albums", "Albums"],
  ["tracks", "Tracks"],
];

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-1 border-b border-border-quiet py-2.5 sm:grid-cols-[9rem_minmax(0,1fr)] sm:gap-3">
      <dt>
        <MonoLabel as="span">{label}</MonoLabel>
      </dt>
      <dd className="m-0 min-w-0 text-sm text-text-secondary wrap-anywhere">
        {children}
      </dd>
    </div>
  );
}

function timeoutText(connection: BrainConnection): string {
  const seconds = `${formatNumber(connection.timeout_seconds)} s`;
  return connection.timeout_source
    ? `${seconds} (${BRAIN_SOURCE_LABEL[
        connection.timeout_source
      ].toLowerCase()})`
    : `${seconds} (default)`;
}

function TestResult({ result }: { result: BrainConnectionTest }) {
  if (!result.reachable)
    return (
      <p className="m-0 text-sm text-state-warning-text">
        Unreachable:{" "}
        {result.error_code
          ? BRAIN_ERROR_TEXT[result.error_code]
          : "the catalog could not be used."}{" "}
        ({formatNumber(result.latency_ms)} ms)
      </p>
    );
  const counted = result.coverage
    ? COVERAGE_LABELS.filter(([key]) => result.coverage?.[key] != null).map(
        ([key, label]) =>
          `${label.toLowerCase()} ${formatNumber(result.coverage?.[key] ?? 0)}`,
      )
    : [];
  return (
    <div className="flex flex-col gap-1 text-sm text-text-secondary">
      <p className="m-0">
        Reachable: version {result.catalog_version ?? "unknown"},{" "}
        {formatNumber(result.latency_ms)} ms.
      </p>
      {counted.length ? (
        <p className="m-0 text-text-muted">Counts: {counted.join(", ")}.</p>
      ) : null}
    </div>
  );
}

function ConnectionSettings({ onChanged }: { onChanged: () => void }) {
  const state = useApi<BrainConnection>(crateBrainUrls.connection);
  const connection = state.data;
  if (!connection)
    return state.loading ? (
      <LoadingState label="Loading the connection" />
    ) : (
      <ErrorState
        message={apiErrorText(
          state.error,
          "The connection could not be loaded.",
        )}
        onRetry={state.refetch}
      />
    );
  return (
    <ConnectionForm
      key={JSON.stringify(connection)}
      connection={connection}
      onSaved={() => {
        state.refetch();
        onChanged();
      }}
    />
  );
}

function ConnectionForm({
  connection,
  onSaved,
}: {
  connection: BrainConnection;
  onSaved: () => void;
}) {
  const [url, setUrl] = useState(connection.url ?? "");
  const [timeout, setTimeoutValue] = useState(
    connection.timeout_source === "setting"
      ? String(connection.timeout_seconds)
      : "",
  );
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<BrainConnectionTest | null>(null);
  const timeoutEditable =
    connection.editable && connection.timeout_source !== "environment";
  const busy = saving || testing;

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    const body: BrainConnectionUpdate = { url: url.trim() || null };
    if (timeoutEditable)
      body.timeout_seconds = timeout.trim() ? Number(timeout) : null;
    try {
      await saveBrainConnection(body);
      toast.success("Connection saved");
      onSaved();
    } catch (caught) {
      setError(apiErrorText(caught, "The connection could not be saved."));
    } finally {
      setSaving(false);
    }
  }

  async function test() {
    setTesting(true);
    setError(null);
    setResult(null);
    try {
      // Read-only (environment) tests the configured URL; otherwise the typed one.
      const typed = connection.editable ? url.trim() : "";
      setResult(await testBrainConnection(typed || undefined));
    } catch (caught) {
      setError(apiErrorText(caught, "The connection could not be tested."));
    } finally {
      setTesting(false);
    }
  }

  const testButton = (
    <Button
      type="button"
      variant="outline"
      disabled={busy || (connection.editable ? !url.trim() : !connection.url)}
      aria-busy={testing || undefined}
      onClick={() => void test()}
    >
      {testing ? "Testing…" : "Test connection"}
    </Button>
  );

  return (
    <div className="flex min-w-0 flex-col gap-4">
      {connection.editable ? (
        <form
          aria-label="Crate Brain connection settings"
          onSubmit={(event) => void save(event)}
          className="grid min-w-0 content-start gap-4"
        >
          <FormField
            label="Catalog URL"
            hint="The crate-brain service, such as http://crate-brain:8077. http or https, without a user name, password or query. Leave empty to turn the integration off."
          >
            <Input
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              maxLength={2048}
              placeholder="http://crate-brain:8077"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
            />
          </FormField>
          {timeoutEditable ? (
            <FormField
              label="Timeout (seconds)"
              hint="Between 1 and 60. Leave empty for the 15 s default."
            >
              <Input
                type="number"
                inputMode="decimal"
                min={1}
                max={60}
                step="any"
                placeholder="15"
                value={timeout}
                onChange={(event) => setTimeoutValue(event.target.value)}
              />
            </FormField>
          ) : (
            <dl className="m-0 border-t border-border-quiet">
              <Detail label="Timeout">{timeoutText(connection)}</Detail>
            </dl>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="submit"
              disabled={busy}
              aria-busy={saving || undefined}
            >
              {saving ? "Saving…" : "Save"}
            </Button>
            {testButton}
          </div>
          <p className="m-0 text-xs text-text-muted">
            Test connection checks the URL in the field with one health check;
            it saves nothing.
          </p>
        </form>
      ) : (
        <div className="flex flex-col gap-3">
          <dl className="m-0 border-t border-border-quiet">
            <Detail label="URL">{connection.url ?? "unknown"}</Detail>
            <Detail label="Timeout">{timeoutText(connection)}</Detail>
          </dl>
          <p className="m-0 text-sm text-text-muted">
            Set by the CRATE_BRAIN_URL environment variable, which wins over the
            setting: change it there and restart the services.
          </p>
          <div>{testButton}</div>
        </div>
      )}
      {error ? (
        <p role="alert" className="m-0 text-sm text-state-warning-text">
          {error}
        </p>
      ) : null}
      <div role="status" aria-label="Connection test result">
        {result ? <TestResult result={result} /> : null}
      </div>
    </div>
  );
}

/** Status of the catalog and, with settings.manage, its URL and timeout. */
export function BrainConnectionPanel({
  status,
  onChanged,
}: {
  status: BrainStatus;
  onChanged: () => void;
}) {
  const { hasCapability } = useAuth();
  const canManage = hasCapability(CRATE_BRAIN_CONNECTION_CAPABILITY);
  const state = connectionState(status);
  return (
    <OpsPanel
      title="Connection"
      action={<StatusBadge tone={state.tone}>{state.label}</StatusBadge>}
    >
      <div className="flex min-w-0 flex-col gap-4">
        <dl className="m-0 border-t border-border-quiet">
          <Detail label="Catalog version">
            {status.catalog_version ?? "unknown"}
          </Detail>
          <Detail label="Source">
            {status.source ? BRAIN_SOURCE_LABEL[status.source] : "none"}
          </Detail>
        </dl>
        {canManage ? (
          <ConnectionSettings onChanged={onChanged} />
        ) : (
          <p className="m-0 text-sm text-text-muted">
            Changing the connection needs the settings permission.
          </p>
        )}
        <p className="m-0 text-xs text-text-muted">
          The access token is set with the CRATE_BRAIN_TOKEN environment
          variable and is never shown here.
        </p>
      </div>
    </OpsPanel>
  );
}
