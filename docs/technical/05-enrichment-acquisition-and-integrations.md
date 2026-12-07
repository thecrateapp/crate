---
title: Enrichment, acquisition and integrations
summary: Background enrichment and acquisition ownership.
section: architecture
audience: [developer]
status: canonical
order: 90
verified: 2026-07-21
sources: [app/crate/enrichment.py, app/crate/worker_handlers, app/crate/catalog_brain]
---

# Enrichment, Acquisition, and External Integrations

## Why this layer exists

Crate is not a passive index of tags. A large part of its value comes from
enriching local files with external knowledge and importing new content into the
library cleanly.

This layer spans:

- artist enrichment
- artwork sourcing
- acquisition from paid, owned, uploaded, and P2P sources
- show aggregation
- completeness checks
- post-download normalization

## Artist enrichment

The main unified entrypoint is `app/crate/enrichment.py`.

For a given artist, `enrich_artist(...)` pulls from multiple providers, merges
the results, and persists them into PostgreSQL.

### Sources consulted

- Last.fm
- MusicBrainz
- Setlist.fm
- Fanart.tv
- Discogs
- Deezer and iTunes as image fallbacks
- Spotify popularity/follower overlays when configured

### Data persisted

Typical writes include:

- biography
- tags
- similar artists
- listeners and playcount
- MBID and MusicBrainz URLs
- country, area, type, and dates
- members
- Discogs profile/identifiers
- Spotify popularity/followers

The function also updates genre links and may download a local artist photo if
missing.

### Catalog facets (crate-brain)

An optional music catalog service (crate-brain) answers the origin, era,
scene and label of an artist by MBID. Its values live in
`library_artist_catalog_facets`, apart from the facets a person approved, and
are written in batches that can be previewed and undone from Admin. Lookups
run in background tasks; the admin Crate Brain page only makes one short
health probe, and another when an admin presses "Test connection" (each
capped at 3 s per phase, see below).

Settings, with no default value (the compose files pass an empty value, which
counts as unset):

- `CRATE_BRAIN_URL`: the service's base URL, on `crate-api`, `crate-worker` and
  `crate-maintenance-worker`. `crate-api` reads it for the admin status probe
  and to refuse a manual sweep when no catalog is configured; `crate-worker`
  for the daily `refresh_catalog_facets` schedule, the per-artist step after
  enrichment and "Infer facets" (the `ai` queue); `crate-maintenance-worker`
  runs the sweeps and refreshes. Unset (and no `catalog_brain_url` setting), the feature
  is off: nothing is scheduled, enrichment skips the catalog step, "Infer facets"
  asks only the AI model as before, and Crate works as it did.
- `CRATE_BRAIN_TOKEN`: the optional bearer token, only on `crate-worker` and
  `crate-maintenance-worker` (the API only calls `/v1/health`). It is a secret,
  never kept in the repository. The compose files pass it from the
  `CRATE_BRAIN_TOKEN` environment variable; they neither pass
  `CRATE_BRAIN_TOKEN_FILE` nor mount a secret, so the `_FILE` variant only works
  if the operator adds that mount and variable in an override.
- `CRATE_BRAIN_TIMEOUT_SECONDS`: the request timeout, 15 seconds when empty, on
  the same three services as the URL.

Admin → **Crate Brain** (`/brain`, `library.metadata.write`) is the
integration's page. Its Overview shows whether the catalog answers, its
version and what it counts (artists, with genres, albums, tracks), and what
Crate uses of it: artist facets today; albums, tracks and sonic peers are
listed as not integrated yet. Its Artist facets tab holds the counts, sweeps,
batches, review, rejections and policy described here. The API follows the
same split: `/api/admin/brain/status` and `/api/admin/brain/connection` for
the integration, `/api/admin/brain/artist-facets/...` for the facets.

Genres → **Scenes** and **Labels** (`/genres?view=scenes`, `?view=labels`,
`library.view`) show what the catalog publishes about featured scenes and
labels, read from a mirror in Postgres, never from the catalog itself. The
background task `sync_catalog_registry` (queue `maintenance`, one at a time,
deduplicated by `catalog-registry:sync`) fills `catalog_registry_entries` for
the catalog's version, keeps the two newest versions and records its outcome
in the `catalog_registry.last_sync` setting: `ok`, `unconfigured`,
`unsupported` (a catalog older than the featured labels), `error` or
`cancelled`. A failed or unsupported sync keeps the last good version on
screen and says so. The task also runs after each `refresh_catalog_facets`
that sees a new catalog version, and "Sync now" queues it (it needs
`curation.genres.write`; with no catalog configured it answers 409). Each
entry keeps the catalog's evidence (albums by role, relations by confidence,
top artists, years) and a mark: scenes are `reviewed`, `draft`, `fixed`,
`fixed_unreviewed` or `tag_only`; every entry is `published` or a
`candidate`. The relation accuracy shown (194 of 199
correct) was judged by a model against MusicBrainz and Discogs, not by a
person. The routes, all under `/api/admin/brain/registry`: `GET /status`,
`POST /sync`, `GET /labels`, `GET /labels/{entry_key}`, `GET /scenes` and
`GET /scenes/{entry_key}`; the lists take `q`, `state`, `mark`, `limit` (at
most 200) and `offset`. A request never calls the catalog.

A catalog value Crate should not show can be suppressed
(`library.metadata.write`): from the entry's "Suppress in Crate…" button (a
fixed or tag-only scene offers "Demote in Crate…" instead), or the Facets pane,
and listed and undone in Crate Brain → Artist facets → Suppressions. Two modes:
`hidden` (for every artist) and `min_confidence` (`medium` or `high`). A
suppression needs a reason and is kept in `catalog_facet_suppressions` with its
author and date. Whether a catalog row is `active` is a pure function of the
policy, the suppressions and the row's confidence, so setting or clearing one
recomputes only that value's rows and records a `policy` batch with the
before and after; undoing a suppression clears it (the batch itself cannot be
undone). Values added by hand and Hybrid Tags are never touched: a Hybrid Tag
that gives the same value keeps it, and the dialog says so. The catalog's
alias spellings are written under their canonical value, and a facet merge
carries the catalog rows, rejections and suppression to the target
(`registry_warning` in the merge response when the value is a registry entry).
`label` is a canonical facet dimension. Routes under
`/api/admin/brain/artist-facets/suppressions`: `GET`, `PUT` (`{dimension, slug,
mode, min_confidence?, reason}`) and `DELETE ?dimension=&slug=`.

The environment wins over the settings. With `CRATE_BRAIN_URL` empty, an
admin with `settings.manage` can save the URL (`catalog_brain_url`) and the
timeout (`catalog_brain_timeout_seconds`, 1 to 60 s) on that page; the workers
read the same settings. The URL must be http or https with a host, without a
user name, password, query or fragment, and httpx must accept it. Link-local,
multicast, unspecified and `0.0.0.0/8` address literals are refused, also in
the other spellings the resolver reads (`2852039166`, `0xa9fea9fe`,
`169.254.43518`) and when carried in IPv6 (mapped, NAT64, 6to4); so are the
cloud metadata host names. Both checks run on the stored form and on the host
httpx will really connect to, so `169。254。169。254` (IDNA dots) is refused
too. Host names are not resolved, so private and docker names are allowed. A
save is recorded in the audit log. A worker that finds a
stored URL it cannot build a client from treats the catalog as not configured.

The status probe and "Test connection" each make one `GET /v1/health` without
following redirects, with the configured timeout capped at 3 s. That cap
applies per phase (connect, each read) and also as a total deadline, checked
when the headers arrive and after each chunk of the body, so a catalog that
drips its body is cut at about the deadline plus at most one read; headers
dripped before that are bounded only per read. The answer is read up to
64 KiB. "Test connection" sends the token only to the configured URL. The
token is only ever read from the environment and is never shown.

The settings URL takes the same trust as the environment one: with
`CRATE_BRAIN_URL` empty, the workers send their `CRATE_BRAIN_TOKEN` as a
bearer token to the URL saved on the page, as with the other integrations an
admin configures. Whoever can save that URL can therefore direct the token;
that is the reason it needs `settings.manage`.

"Infer facets" on an artist page shows the catalog's (or the model's)
proposal next to the facets the artist already has, ticked. Approving saves the
ticked set: an existing facet left ticked keeps how it was approved
(confidence, rationale, provenance), one unticked is removed. A catalog value
of medium or high confidence left out is rejected for good; a low one left out
just stays an inactive catalog value.

A sweep's plan for an artist replaces what older previewed batches planned
for it: those changes leave the older previews (applied, undone and policy
batches are never touched), and a preview left empty is closed as `failed`
with the reason `superseded`, so an older preview applied after a newer one
cannot bring back a value the newer one dropped.

An answer without facet data (a catalog build published without its facet
tables) changes nothing: those artists are marked `error` (`no_facet_data`),
none of their catalog values is removed, the version is not recorded as swept,
and the daily refresh sweeps the whole library again until the facets are back.

Known limits: an artist that gains an MBID through enrichment is looked up
only when the catalog publishes its next version; a sweep stopped by the task
time limit (3600 s) keeps the lookup states it wrote but records no batch.
The repair action that merges two artists (`merge_artist_into_artist` in
`app/crate/db/jobs/repair_artist_jobs.py`) moves the source's catalog values,
rejections, lookup state and batch changes to the target (the target keeps its
own on conflict; values the target has curated or rejected are dropped). Other
paths that fold one artist into another do not: the library-sync dedupe
(`merge_artist_into` in `app/crate/db/jobs/sync.py`) and the merge branch of
`rename_artist` delete the source without moving its catalog rows, so its
rejections are lost there, and a later sweep of the kept artist can offer again
a value a person rejected.

## Artwork sourcing

Artwork is handled across API helpers, worker handlers, and image-specific
modules.

Typical sources include:

- Cover Art Archive
- embedded tags
- Deezer
- iTunes
- Last.fm
- Fanart.tv
- manual upload/crop

Crate treats artwork as part of the product surface, not just metadata
decoration.

## Acquisition sources

Crate currently integrates strongly with Bandcamp, Tidal, Soulseek, and direct
uploads.

### Bandcamp

Bandcamp is the main "support the artist" acquisition path. It is not treated
as a streaming backend; it is a user-owned purchase import system.

Key pieces:

- API surface in `app/crate/api/bandcamp.py`
- integration modules in `app/crate/bandcamp/`
- persistence in `app/crate/db/repositories/bandcamp.py`
- worker orchestration in `app/crate/worker_handlers/bandcamp.py`
- contribution withdrawal in `app/crate/worker_handlers/contributions.py`

Current capabilities:

- connect a user's Bandcamp account with native/session material or a manually
  pasted `identity` cookie
- sync collection, wishlist, and following
- cache Bandcamp items and user ownership/following state
- create candidate links between Bandcamp artists/albums/tracks and Crate
  entities
- import owned downloadable purchases into the shared library, defaulting to
  FLAC
- skip imports when the same Bandcamp item or artist/album already exists in
  the instance
- record the importing user as a library contributor
- expose portable export and withdrawal controls for that user's contribution
- surface Bandcamp support CTAs on linked artists/albums in Listen

Crate persists confirmed Bandcamp URLs on `library_artists` and
`library_albums`. This keeps support links available even when the original
Bandcamp collection sync result is no longer on the hot path.

### Bandcamp connection model

Normal web pages cannot read cookies from `bandcamp.com`, so Crate supports
two practical connection paths today:

- native/desktop session capture can post Bandcamp session material to
  `/api/bandcamp/me/connect/session`
- web/mobile users can paste the Bandcamp `identity` cookie value into Listen
  settings, which posts to `/api/bandcamp/me/connect/cookie`

The older server-side web credential bridge remains behind
`CRATE_BANDCAMP_WEB_CREDENTIAL_BRIDGE_ENABLED=false` by default. It should be
treated as an optional operator-controlled escape hatch, not the preferred user
flow.

Bandcamp session material is stored through encrypted `credential_secrets`.
Production should set a stable `CRATE_CREDENTIAL_KEY` so external sessions
remain decryptable across JWT secret rotations.

### Tidal

Key pieces:

- API surface in `app/crate/api/tidal.py`
- integration logic in `app/crate/tidal.py`
- worker orchestration in `app/crate/worker_handlers/acquisition.py`
- artifact inspection/repair in `app/crate/m4a_fix.py`

The repo currently pins `tiddl 3.3.0`.

Crate wraps it with:

- progress reporting
- partial failure reporting
- intermediate artifact cleanup
- library move and sync
- post-download enrichment/analysis

### Current quality philosophy

Crate now optimizes for **best-quality real output**, not merely the requested
quality label.

That matters because Tidal/tiddl can leave behind:

- extensionless `tmp*` artifacts
- `.flac` files whose payload is actually MP4/AAC
- recoverable raw FLAC streams with the wrong extension

Current behavior:

- preserve/recover true lossless output when it is really present
- normalize playable AAC/ALAC wrappers to clean `.m4a`
- avoid importing fake FLACs as if they were lossless
- fall back to a clean playable `.m4a` result if the “lossless” tree is not
  genuinely recoverable

### Soulseek

Key pieces:

- API surface in `app/crate/api/acquisition.py`
- integration logic in `app/crate/soulseek.py`
- worker orchestration in acquisition handlers

Crate uses `slskd` for the network client and adds:

- search heuristics
- quality filtering
- alternate peer retry
- import normalization

## Unified acquisition philosophy

Even though Bandcamp, Tidal, Soulseek, and uploads are very different sources,
Crate converges them into one internal pattern:

1. enqueue acquisition work
2. download to staging
3. inspect and normalize artifacts
4. resolve canonical artist/album destination
5. move into the library
6. sync into PostgreSQL
7. queue enrichment and analysis follow-ups
8. record provenance when a user contributed the content
9. emit cache/domain events so home, browse, artist, album, playlist, and ops
   read models become fresh

This keeps the downstream pipeline largely source-agnostic.

## Post-acquisition processing

The acquisition worker does more than download bytes. It also:

- emits user-facing task events
- updates acquisition status tables
- suppresses watcher loops during managed library writes
- aligns staged artist names with existing folder conventions
- triggers scans and downstream processing
- seeds user library state in some upload/import flows
- records `library_contributions` for user uploads and Bandcamp imports
- emits acquisition completion events that the projector uses to warm snapshots

## Shows and live data

Crate also treats external event data as part of enrichment/discovery.

During user-triggered flyer extraction, the worker also tries to resolve a venue when it has a
venue name and city but no street address. It first searches saved Crate shows for the same venue
and city, preferring manually supplied location fields and rejecting known country or region
conflicts. If there is no local match, it checks the venue/city cache, which keeps successful
results for one year and misses for seven days. It then queries Nominatim, with at most five
distinct venues per draft. Nominatim requests are serialized through Redis and spaced by 1.1
seconds; only an exact normalized venue-name match in the requested city is accepted. Matches fill
missing address and coordinates in the private draft for review; they do not publish a show. The
warning identifies Crate-sourced suggestions and attributes Nominatim results to OpenStreetMap.
This is a small, user-triggered lookup flow, not scheduled or bulk geocoding; follow the
[Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/).

Key integrations:

- Ticketmaster
- Last.fm event scraping
- Setlist.fm probable setlists

This data powers:

- upcoming shows in admin and Listen
- artist show sections
- setlist-derived intelligence

## Rate limiting and resilience

Crate's enrichment/acquisition code makes pragmatic trade-offs:

- source calls are wrapped defensively
- caches are used aggressively
- one provider failing usually does not abort the whole enrichment flow
- long-running acquisition is task-based, not request-based
- partial Tidal failures can still yield a usable normalized result
