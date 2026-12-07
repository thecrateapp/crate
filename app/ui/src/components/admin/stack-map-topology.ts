import type {
  StackMapActivityRole,
  StackMapConnection,
  StackMapTier,
} from "./stack-map-model";

export interface StackMapServiceDeclaration {
  label: string;
  description: string;
  stack: "application" | "observability";
  tier: StackMapTier;
  order: number;
  /** Runs only when the operator turns it on (a compose profile): when it is
   * absent from the inventory the map lists it as «Not in this stack», not as failing. */
  optional?: boolean;
}

export const STACK_SERVICE_CATALOG: Record<string, StackMapServiceDeclaration> =
  {
    "crate-api": {
      label: "API",
      description:
        "The application control plane. Library, acquisition and playback commands.",
      stack: "application",
      tier: "service",
      order: 0,
    },
    "crate-ui": {
      label: "Admin",
      description:
        "Library operations, maintenance and infrastructure inspection.",
      stack: "application",
      tier: "entry",
      order: 1,
    },
    traefik: {
      label: "Edge",
      description: "HTTPS entry point and routing to the application services.",
      stack: "application",
      tier: "entry",
      order: 2,
    },
    "crate-listen": {
      label: "Listen",
      description:
        "The listening application, including web and native clients.",
      stack: "application",
      tier: "entry",
      order: 3,
    },
    "crate-readplane": {
      label: "Readplane",
      description:
        "Low-latency library snapshots, catalog reads and event delivery.",
      stack: "application",
      tier: "service",
      order: 4,
    },
    "crate-projector": {
      label: "Projector",
      description: "Domain events projected into warmed application snapshots.",
      stack: "application",
      tier: "service",
      order: 5,
    },
    "crate-analysis-worker": {
      label: "Analysis",
      description: "Audio analysis, feature extraction and similarity vectors.",
      stack: "application",
      tier: "service",
      order: 6,
    },
    "crate-maintenance-worker": {
      label: "Maintenance",
      description: "Library repair, synchronization and enrichment.",
      stack: "application",
      tier: "service",
      order: 7,
    },
    "crate-worker": {
      label: "Worker",
      description:
        "Default and fast task execution with the service scheduler.",
      stack: "application",
      tier: "service",
      order: 8,
    },
    "crate-fast-worker": {
      label: "Fast worker",
      description:
        "Additional capacity for short tasks and interactive operations.",
      stack: "application",
      tier: "service",
      order: 9,
    },
    "crate-playback-worker": {
      label: "Playback",
      description: "Stream preparation and audio transcoding.",
      stack: "application",
      tier: "service",
      order: 10,
    },
    "crate-media-worker": {
      label: "Media",
      description: "Album and track package generation.",
      stack: "application",
      tier: "service",
      order: 11,
    },
    "crate-postgres": {
      label: "PostgreSQL",
      description: "The durable library, application state and snapshot store.",
      stack: "application",
      tier: "data",
      order: 12,
    },
    "crate-redis": {
      label: "Redis cache",
      description: "Short-lived cache, stream slots and request coordination.",
      stack: "application",
      tier: "data",
      order: 13,
    },
    "crate-redis-durable": {
      label: "Redis durable",
      description: "Task broker, event streams and durable coordination.",
      stack: "application",
      tier: "data",
      order: 14,
    },
    "crate-prometheus": {
      label: "Prometheus",
      description:
        "Infrastructure time series, scrape health and recording rules.",
      stack: "observability",
      tier: "service",
      order: 15,
    },
    "crate-grafana": {
      label: "Grafana",
      description:
        "Provisioned dashboards and historical infrastructure exploration.",
      stack: "observability",
      tier: "entry",
      order: 16,
    },
    "crate-node-exporter": {
      label: "Host exporter",
      description: "Host CPU, memory, filesystem and load observations.",
      stack: "observability",
      tier: "service",
      order: 17,
    },
    "crate-cadvisor": {
      label: "cAdvisor",
      description:
        "Resource observations for application and monitoring containers.",
      stack: "observability",
      tier: "service",
      order: 18,
    },
    "crate-postgres-exporter": {
      label: "PG exporter",
      description:
        "Read-only PostgreSQL statistics and connection observations.",
      stack: "observability",
      tier: "service",
      order: 19,
    },
    "crate-redis-exporter": {
      label: "Cache exporter",
      description: "Cache Redis memory, commands and connection observations.",
      stack: "observability",
      tier: "service",
      order: 20,
    },
    "crate-redis-durable-exporter": {
      label: "Broker exporter",
      description:
        "Durable Redis observations, collected separately from cache.",
      stack: "observability",
      tier: "service",
      order: 21,
    },
    "crate-observability-docker-proxy": {
      label: "Read proxy",
      description:
        "Restricted read access for the container resource collector.",
      stack: "observability",
      tier: "service",
      order: 22,
    },
    "crate-brain": {
      label: "crate-brain",
      description: "Precomputed music catalog: artist, album and track facets.",
      stack: "application",
      tier: "data",
      order: 23,
      optional: true,
    },
    "crate-brain-activator": {
      label: "crate-brain-activator",
      description: "Verifies and activates published catalogs, with rollback.",
      stack: "application",
      tier: "service",
      order: 24,
      optional: true,
    },
  };

export const STACK_HUBS: Record<"application" | "observability", string> = {
  application: "crate-api",
  observability: "crate-prometheus",
};

export const STACK_ACTIVITY_ROLES: Partial<
  Record<string, StackMapActivityRole>
> = {
  traefik: { measures: ["ingress"] },
  "crate-api": {
    measures: ["requests"],
    routers: [
      "crate-api",
      "crate-api-access-token",
      "crate-api-vdj-artwork",
      "crate-api-vdj-media",
    ],
  },
  "crate-ui": { clients: ["admin-web"], routers: ["admin"] },
  "crate-listen": {
    clients: ["listen-web", "listen-android", "listen-ios", "listen-desktop"],
    routers: ["listen"],
    measures: ["listening"],
  },
  "crate-readplane": {
    clients: ["readplane"],
    routers: [
      "crate-readplane-interactive",
      "crate-readplane-sse",
      "crate-readplane-stream",
    ],
  },
  "crate-worker": { queues: ["default", "fast", "ai", "ai_bulk"] },
  "crate-fast-worker": { queues: ["fast"] },
  "crate-maintenance-worker": { queues: ["maintenance"] },
  "crate-analysis-worker": { queues: ["heavy"] },
  "crate-playback-worker": { queues: ["playback"] },
  "crate-projector": { measures: ["events"] },
  "crate-prometheus": { measures: ["scrapes"] },
  "crate-postgres": { measures: ["transactions"] },
  "crate-redis": { measures: ["commands"] },
  "crate-redis-durable": { measures: ["commands"] },
};

export const STACK_CONNECTIONS: [string, string, StackMapConnection["kind"]][] =
  [
    ["traefik", "crate-listen", "request"],
    ["traefik", "crate-ui", "request"],
    ["traefik", "crate-api", "request"],
    ["traefik", "crate-readplane", "request"],
    ["crate-listen", "crate-readplane", "request"],
    ["crate-listen", "crate-api", "request"],
    ["crate-ui", "crate-api", "request"],
    ["crate-readplane", "crate-api", "request"],
    ["crate-readplane", "crate-postgres", "data"],
    ["crate-api", "crate-postgres", "data"],
    ["crate-api", "crate-redis", "data"],
    ["crate-api", "crate-redis-durable", "queue"],
    ["crate-worker", "crate-postgres", "data"],
    ["crate-worker", "crate-redis-durable", "queue"],
    ["crate-fast-worker", "crate-postgres", "data"],
    ["crate-fast-worker", "crate-redis-durable", "queue"],
    ["crate-maintenance-worker", "crate-postgres", "data"],
    ["crate-maintenance-worker", "crate-redis-durable", "queue"],
    ["crate-analysis-worker", "crate-postgres", "data"],
    ["crate-analysis-worker", "crate-redis-durable", "queue"],
    ["crate-playback-worker", "crate-postgres", "data"],
    ["crate-playback-worker", "crate-redis-durable", "queue"],
    ["crate-media-worker", "crate-redis", "data"],
    ["crate-projector", "crate-postgres", "data"],
    ["crate-projector", "crate-redis-durable", "queue"],
    ["crate-grafana", "crate-prometheus", "request"],
    ["crate-cadvisor", "crate-observability-docker-proxy", "telemetry"],
    ["crate-postgres-exporter", "crate-postgres", "telemetry"],
    ["crate-redis-exporter", "crate-redis", "telemetry"],
    ["crate-redis-durable-exporter", "crate-redis-durable", "telemetry"],
    ["crate-prometheus", "crate-node-exporter", "telemetry"],
    ["crate-prometheus", "crate-cadvisor", "telemetry"],
    ["crate-prometheus", "crate-postgres-exporter", "telemetry"],
    ["crate-prometheus", "crate-redis-exporter", "telemetry"],
    ["crate-prometheus", "crate-redis-durable-exporter", "telemetry"],
    ["crate-prometheus", "traefik", "telemetry"],
    ["crate-prometheus", "crate-api", "telemetry"],
    ["crate-prometheus", "crate-readplane", "telemetry"],
    ["crate-prometheus", "crate-projector", "telemetry"],
    ["crate-prometheus", "crate-worker", "telemetry"],
    ["crate-prometheus", "crate-fast-worker", "telemetry"],
    ["crate-prometheus", "crate-maintenance-worker", "telemetry"],
    ["crate-prometheus", "crate-analysis-worker", "telemetry"],
    ["crate-prometheus", "crate-playback-worker", "telemetry"],
    ["crate-prometheus", "crate-media-worker", "telemetry"],
    // Crate Brain is optional: edges to a service that is absent are dropped.
    ["crate-api", "crate-brain", "request"],
    ["crate-worker", "crate-brain", "request"],
    ["crate-maintenance-worker", "crate-brain", "request"],
    ["crate-brain-activator", "crate-brain", "request"],
    ["crate-prometheus", "crate-brain", "telemetry"],
  ];
