/**
 * Crate Brain integration (the crate-brain music catalog): API shapes and
 * calls for its status and connection. The API lives under /api/admin/brain;
 * the status needs `library.metadata.write`, the connection `settings.manage`.
 * The artist facets section has its own client in `lib/catalog-facets.ts`.
 */
import { api } from "@/lib/api";

export const CRATE_BRAIN_API = "/api/admin/brain";
export const CRATE_BRAIN_CAPABILITY = "library.metadata.write";
export const CRATE_BRAIN_CONNECTION_CAPABILITY = "settings.manage";
export const CRATE_BRAIN_PATH = "/brain";

export type BrainSource = "environment" | "setting";
export type BrainCapabilityState =
  | "active"
  | "not_configured"
  | "not_integrated";

export interface BrainCoverage {
  artists: number | null;
  with_genres: number | null;
  albums: number | null;
  tracks: number | null;
}

export interface BrainCapability {
  key: string;
  label: string;
  state: BrainCapabilityState;
  detail: string;
}

export interface BrainStatus {
  configured: boolean;
  reachable: boolean;
  catalog_version: string | null;
  coverage: BrainCoverage | null;
  source: BrainSource | null;
  capabilities: BrainCapability[];
}

export interface BrainConnection {
  url: string | null;
  timeout_seconds: number;
  source: BrainSource | null;
  timeout_source: BrainSource | null;
  editable: boolean;
}

export interface BrainConnectionUpdate {
  url?: string | null;
  timeout_seconds?: number | null;
}

export type BrainErrorCode =
  | "timeout"
  | "connection"
  | "http_status"
  | "too_large"
  | "bad_response";

export interface BrainConnectionTest {
  reachable: boolean;
  catalog_version: string | null;
  coverage: BrainCoverage | null;
  error_code: BrainErrorCode | null;
  latency_ms: number;
}

export const crateBrainUrls = {
  status: `${CRATE_BRAIN_API}/status`,
  connection: `${CRATE_BRAIN_API}/connection`,
  connectionTest: `${CRATE_BRAIN_API}/connection/test`,
};

/** Only the given fields change; null clears a setting. */
export function saveBrainConnection(
  update: BrainConnectionUpdate,
): Promise<BrainConnection> {
  return api<BrainConnection>(crateBrainUrls.connection, "PUT", update);
}

/** One health check of `url`, or of the configured URL; saves nothing. */
export function testBrainConnection(
  url?: string,
): Promise<BrainConnectionTest> {
  return api<BrainConnectionTest>(
    crateBrainUrls.connectionTest,
    "POST",
    url ? { url } : {},
  );
}

export const BRAIN_ERROR_TEXT: Record<BrainErrorCode, string> = {
  timeout: "The catalog did not answer in time.",
  connection: "The catalog could not be reached.",
  http_status:
    "The address answered with an error or a redirect (redirects are not followed).",
  too_large: "The address sent more than Crate reads.",
  bad_response: "The address answered, but not as a Crate Brain catalog.",
};

export const BRAIN_SOURCE_LABEL: Record<BrainSource, string> = {
  environment: "Environment",
  setting: "Setting",
};
