---
title: Crate Brain
summary: The precomputed music catalog service next to Crate, how to turn it on and off, what it exposes to Prometheus and Grafana, and what is still pending.
section: operations
audience: [operator, developer]
status: canonical
order: 123
verified: 2026-12-08
sources:
  [
    docker-compose.yaml,
    docker-compose.home.yaml,
    docker-compose.dev.yaml,
    deploy/install/integrations.yaml,
    deploy/observability/prometheus.yml,
    deploy/observability/compose.app-metrics.yaml,
    scripts/deploy-remote.sh,
    .env.example,
    app/crate/catalog_brain/client.py,
    app/crate/catalog_brain/metrics.py,
    app/crate/stack_inventory.py,
    app/crate/db/queries/catalog_brain_stack.py,
    app/crate/observability/external_families.py,
    deploy/observability/recording-rules.yml,
    deploy/observability/grafana/dashboards/app-brain.json,
    deploy/operator/config.operator.example.json,
    app/tests/test_stack_inventory.py,
    app/tests/test_catalog_brain_metrics.py,
  ]
---

# Crate Brain

Crate Brain is a separate service, `crate-brain`, with a precomputed music catalog:
facets of artists, albums and tracks answered from a SQLite file in milliseconds, with
no GPU and no calls to an AI model. Crate asks it for artist facets during enrichment,
in "Infer facets" and in a periodic sweep. It is optional. Without it "Infer facets"
has no catalog values and the review offers "Ask AI", the only way to call the model.

The service has its own repository and its own release. This page covers the Crate side
and what the two sides agree on.

## Turning it on

The feature is on only when Crate has a URL for the service. There is no default.

- **Environment:** `CRATE_BRAIN_URL` (and `CRATE_BRAIN_TIMEOUT_SECONDS`) go to
  `crate-api`, `crate-worker` and `crate-maintenance-worker`. `CRATE_BRAIN_TOKEN` goes
  only to the two workers; the API only calls `/v1/health`.
- **Admin:** left empty in the environment, an admin can save the URL and timeout in
  Admin, Crate Brain. When the environment sets them, the page shows them read-only.
- **Development stack:** `docker-compose.dev.yaml` has the service `crate-brain` behind
  the `brain` compose profile. Turn on both `COMPOSE_PROFILES=brain` and
  `CRATE_BRAIN_URL=http://crate-brain:8077`, or neither: the profile starts the
  container and the URL makes Crate use it. The image is local and never pulled
  (`make dev-brain-image CRATE_BRAIN_SRC=<checkout>` builds `crate-brain:local`).
- **Production and home:** their compose files declare `crate-brain` and
  `crate-brain-activator` behind the same `brain` profile, with no published port and no
  Traefik route. The image is pinned by digest in the file
  (`CRATE_BRAIN_IMAGE` overrides it). Turn on `COMPOSE_PROFILES=brain` and
  `CRATE_BRAIN_URL=http://crate-brain:8077`, or neither. The installer does the second
  half for you: choosing the bundled URL turns the profile on, and any other URL, or none,
  turns it off. The catalog directory is `CRATE_BRAIN_CATALOG_DIR`
  (default `${DATA_DIR}/crate-brain/catalog`), and the activator runs as
  `CRATE_BRAIN_UID:CRATE_BRAIN_GID`, which default to `PUID:PGID`. A service that runs
  elsewhere is still possible: set only the URL.
  On a server deployed with `scripts/deploy.sh`, `COMPOSE_PROFILES` containing `brain` in
  `.env` is what starts the services: the preflight creates `catalog/incoming`,
  `catalog/status` and `state` with the right owners (before Docker can create them as
  root), and the deploy starts or recreates both services. Add `brain` to the existing
  list; do not replace it. Without the profile the deploy only follows the pinned image of
  services that already run.

## Catalog and permissions

The service reads a published catalog directory, mounted read-only at `/catalog`
(`catalog.sqlite` may be a relative symlink inside it). It never writes there. It
writes only its miss log, in its own state volume (`/state`). In production the
activator, a second container from the same image, is the only writer of the catalog
directory. The development stack has no activator: its catalog is static and a writer
could prune its files.

## First start

1. Put a published catalog in the catalog directory. The image does not carry one: it is
   built apart (see the crate-brain repository, `make catalog`) and pushed to
   `<catalog directory>/incoming`, where the activator checks and activates it. Until the
   first one arrives the service answers 503, Crate reports the catalog as unavailable and
   no artist is marked as failed.
2. Start the service and check `/v1/health` from inside the network.
3. Set `CRATE_BRAIN_URL` for Crate and open Admin, Crate Brain: the connection test
   probes the service.
4. Sweeps run from the scheduler (`refresh_catalog_facets`, every 24 hours, and only
   when the catalog changed) or from the page. A sweep records the lookup state of each
   artist; the numbers appear in the Stack inspector and in the dashboard.

## Where to see it

- **Stack:** the nodes `crate-brain` and `crate-brain-activator` appear in the Stack
  map. When the stack does not run them (the `brain` profile is off, or the service runs
  apart) the index lists them as "Not in this stack"; that says nothing about
  `CRATE_BRAIN_URL`, which is what turns the feature on. The inspector of
  `crate-brain` shows the catalog version, its age, the last sweep, how many artists are
  pending and how many failed, read from the table Crate keeps. A catalog older than 45
  days is marked as a warning. "Open Crate Brain" goes to the admin page.
- **Grafana:** the dashboard **Crate application · Crate Brain** (see below).
- **Admin → Crate Brain** manages the connection, catalog facets and suppressions
  for era, origin and labels. Crate manages scene membership in the local library.
  Use **Genres → Scenes** and **Genres → Labels** to edit those entities. See
  [Scenes and labels](scenes-and-labels.md).

## Metrics

Two sets of series, both closed lists:

- **From the service** (`crate_brain_*`, contract `METRIC_NAMES` in its
  `src/service/metrics.py`): requests and durations by route template, lookups found and
  not found, batch sizes and mismatches, the catalog version, its date and entity
  counts, the activator's last result (`active`, `rejected`, `rolled_back`) and the miss
  log. They come from a second listener, off by default (`--metrics-port`; the image
  sets 9200), with no authentication, so it belongs on the private metrics network. The
  monitoring overlay puts `crate-brain` on that network and the Prometheus job
  `crate-brain` scrapes it every 30 seconds, keeping only `crate_brain_*`. While the
  `brain` profile is off the name does not resolve and the job has no targets.
  Labels never carry a requested path, an identifier or a query.
- **From Crate** (`crate_catalog_brain_*`): its requests to the service by endpoint and
  outcome, their duration, the artists by lookup state, the age of the catalog and the
  last sweep. They are listed in the [metrics reference](metrics-reference.md).

Crate keeps a hand-made copy of the service's names and types in
`app/crate/observability/external_families.py`. A rule can read only names in that copy,
and `test_external_families_match_the_brain_contract` pins the copy, so editing it by
accident fails. Nothing compares it with the service itself and the label names are not in
it: a change to the contract has to land in both repositories together, by hand.

## Dashboard and rules

The dashboard has three stats (availability, catalog age, last activation) and eight
panels (catalog coverage, artists by lookup state, requests, request p95, not found,
mismatches, Crate's requests and Crate's error ratio). It reads only recorded series:
the `crate-brain` rule group (eight rules over the service's series and three over
Crate's own). Missing data stays "No data"; no rule turns it into zero.

Duration by task type is not here: Prometheus does not export the `type` label, so it
stays in System Health.

## Alerts

Three Crate Operator rules ship disabled, in the `catalog` subsystem:

| Rule | Reads | Triggers / clears |
| --- | --- | --- |
| `brain-down` | `min(crate:brain_up:last2m)`: the listener answers and the catalog is readable | ≤ 0 / ≥ 1 |
| `brain-catalog-stale` | `max(crate:brain_catalog_age_seconds:last5m)` | ≥ 45 days / ≤ 42 days, critical at 75 days |
| `brain-client-errors` | Crate's client error ratio, at least 3 requests | ≥ 0.2 / ≤ 0.1, critical at 0.5 |

They follow the same shadow period as the other rules: 7 to 14 days of data and a review
of the thresholds before enabling each one
(`docs/technical/evidence/observability/alert-acceptance.md`). Two limits: a container
that was stopped or removed has no scrape target, so `brain-down` stays silent for it; and
a failed activation has no alert of its own, it shows in the dashboard and the inspector.

## Rolling back

- **Turn it off in Crate:** unset `CRATE_BRAIN_URL` (and, in development, drop the `brain`
  profile). Nothing is scheduled, enrichment skips the catalog step and "Infer facets"
  returns no catalog values; the review offers "Ask AI". Facets already stored stay.
- **A bad catalog:** the activator reports `rejected` or `rolled_back` as the activation
  state, which the dashboard shows as failed.

## Miss log

The service appends the lookups it could not answer to `/state/misses.jsonl`. Beyond
64 MiB (`--miss-log-max-bytes`) it moves the file once to `misses.jsonl.1`, replacing the
previous copy, so the log never grows without bound. Its size is the gauge
`crate_brain_miss_log_bytes`, and failed writes are counted. Neither changes an answer.

## Pending

Not done, and not part of this page's guarantees:

- **Release automation for the image.** The digest in the compose files is bumped by
  hand, in a reviewed commit (the contract test checks the form of the reference). A
  deploy recreates the catalog services only where they already run. Adding the image to
  the release manifest is not done.
- **The metrics contract copy** is checked by hand, not against the service.
