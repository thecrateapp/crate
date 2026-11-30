---
title: Decks client and server contract
summary: How the Decks desktop DJ client works with a Crate server - client architecture, the S1-S7 contract, operation, compatibility and releases.
section: reference
audience: [developer, operator]
status: canonical
order: 35
verified: 2026-11-30
sources:
  - crate-decks:CRATE.md
  - crate-decks:docs/plans/2026-11-02-crate-decks-design.md
  - crate-decks:docs/plans/2026-11-02-crate-decks-implementation-plan.md
  - crate-decks:docs/releases/decks-v0.1.0.md
  - crate-decks:src/crate/appidentity.h
  - crate-decks:src/crate/client/crateclient.h
  - crate-decks:src/crate/client/crateclient.cpp
  - crate-decks:src/crate/client/cratecapabilities.h
  - crate-decks:src/crate/client/cratecapabilities.cpp
  - crate-decks:src/crate/client/crateserveraddress.h
  - crate-decks:src/crate/crateaddserverflow.cpp
  - crate-decks:src/crate/crateservers.cpp
  - crate-decks:src/crate/cratepreferences.h
  - crate-decks:src/crate/cratepreferences.cpp
  - crate-decks:src/crate/session/cratesession.h
  - crate-decks:src/crate/session/cratesession.cpp
  - crate-decks:src/crate/session/cratesecretstore.cpp
  - crate-decks:src/crate/session/crateloopbackserver.cpp
  - crate-decks:src/crate/db/crateserverschema.cpp
  - crate-decks:src/crate/library/cratelibrarysync.h
  - crate-decks:src/crate/library/crateeventsubscriber.h
  - crate-decks:src/crate/library/crateeventsubscriber.cpp
  - crate-decks:src/library/crateserver/crateserverfeature.cpp
  - crate-decks:src/crate/cache/audiocache.h
  - crate-decks:src/crate/playback/progressiveplayback.h
  - crate-decks:src/crate/analysis/analysisimporter.h
  - crate-decks:src/crate/analysis/profilestore.cpp
  - crate-decks:src/crate/smartmix/smartmixdirector.h
  - crate-decks:src/crate/smartmix/planclient.cpp
  - crate-decks:src/crate/smartmix/autodjsmartmixadapter.cpp
  - crate-decks:src/crate/writeback/outbox.h
  - crate-decks:src/crate/writeback/cratecuesync.h
  - crate-decks:src/crate/stems/stemjobs.h
  - crate-decks:src/crate/update/updatecheck.h
  - crate-decks:src/crate/update/updatecheck.cpp
  - crate-decks:.github/workflows/crate-decks-release-linux.yml
  - app/crate/api/auth.py
  - app/crate/api/native_oauth_auth.py
  - app/crate/api/cache_events.py
  - app/readplane/internal/routes/cache_events.go
  - app/crate/config.py
  - app/crate/api/capabilities.py
  - app/crate/api/schemas/capabilities.py
  - app/crate/api/decks.py
  - app/crate/api/schemas/decks.py
  - app/crate/db/queries/decks_library.py
  - app/crate/db/queries/decks_profiles.py
  - app/crate/api/decks_cues.py
  - app/crate/api/schemas/decks_cues.py
  - app/crate/db/queries/decks_cues.py
  - app/crate/db/repositories/decks_cues.py
  - app/crate/db/schema_sections/decks_cues_v166.py
  - app/crate/smart_mix/beat_grid.py
  - app/crate/db/queries/vdj_catalog.py
  - app/crate/streaming/service.py
  - app/crate/api/browse_media.py
  - app/crate/api/schemas/media.py
  - app/crate/api/schemas/smart_mix.py
  - app/crate/api/decks_stems.py
  - app/crate/api/smart_mix.py
  - app/crate/api/settings.py
  - app/crate/api/permissions.py
  - app/crate/smart_mix/stems.py
  - app/crate/db/repositories/smart_mix_stems.py
  - app/crate/db/repositories/smart_mix_stem_files.py
  - app/crate/smart_mix/stem_files.py
  - app/crate/api/smart_mix_playlists.py
  - app/crate/db/repositories/smart_mix_playlists.py
  - app/crate/api/schemas/playlists.py
  - app/crate/db/queries/browse_media_search.py
  - app/crate/smart_mix/planner.py
  - app/crate/smart_mix/cue_detection.py
  - app/crate/smart_mix/analyzer.py
  - app/readplane/internal/routes/catalog.go
  - app/listen/android/app/src/main/java/app/cratemusic/crate/NativeTransitionPlan.java
  - app/tests/test_auth_decks_client.py
  - app/tests/test_capabilities_decks.py
  - app/tests/test_capabilities_stems.py
  - app/tests/test_decks_stem_analysis_api.py
  - app/tests/test_stem_files.py
  - app/tests/test_smart_mix_playlists_api.py
  - app/tests/test_decks_library_api.py
  - app/tests/test_decks_library_queries.py
  - app/tests/test_decks_profiles_api.py
  - app/tests/test_decks_cues_repository.py
  - app/tests/test_decks_cues_api.py
  - app/tests/test_openapi_contract.py
  - app/tests/test_readplane_route_manifest.py
  - app/tests/test_search_playable_audio.py
---

# Decks client and server contract

Decks (called Crate Decks until 2026-11-15) is a desktop DJ program that uses a
Crate server as its library and its brain: it browses and searches the user's
library, downloads the original audio, imports Smart Mix analysis, asks the
planner for transitions, and writes plays, likes, ratings, cues and corrections
back. This page covers both sides: how the client is built, the server contract
it relies on (S1-S7, S9 and the Smart Mix Stems routes), how to operate it, how
the contract evolves and how Decks is released. The Decks user manual
([Decks user manual](../decks/user-manual.md)) covers using it.

Client facts on this page come from `thecrateapp/crate-decks` at `main`
(`58a405ad12`, 2026-11-30); the `crate-decks:` entries in `sources` are paths in
that repository. Server facts come from this repository.

## What Decks is

- **A fork of Mixxx.** Decks starts from Mixxx `main` at `bc49961`
  (2.7-alpha) and is a hard fork: it does not follow Mixxx releases and only
  cherry-picks specific upstream fixes. It installs next to Mixxx without
  sharing anything: executable `crate-decks`, settings in `~/.cratedecks/` on
  Linux (`crate-decks.cfg`, `crate-decks.sqlite`, `crate-decks.log`), app ID
  `app.cratemusic.decks`. It never reads or migrates a Mixxx profile.
- **GPL, separate from the server.** Decks is GPL-2.0-or-later, like Mixxx, and
  ships with its source, including the Crate code compiled into it. It talks to
  the server only over HTTP, so the GPL does not reach the server; nothing in
  this repository links Decks code.
- **Its own repository.** Code, plans and releases live in
  [`thecrateapp/crate-decks`](https://github.com/thecrateapp/crate-decks).
  Server changes for Decks are made here, in this monorepo, never from the Decks
  repository, and they are additive: each one is announced through
  `GET /api/capabilities`, so Listen, VirtualDJ and OpenSubsonic clients are not
  affected (design decision D13).

## Client architecture

All Crate code in Decks lives under `src/crate/`, `src/library/crateserver/`
and its own skin, behind the CMake option `CRATE`. The inherited engine, decks,
mixer, Auto DJ and controllers stay as they are; Decks drives them through their
controls.

### HTTP client

`crate::Client` (`src/crate/client/crateclient.h`) is the only way Decks talks to
a server; there is one per server, asynchronous on the Qt event loop.

- Every request carries `X-Crate-App: decks/<version>` (the product version,
  `0.1.0` today), `X-Device-Fingerprint` (a random ID created once per install
  and kept in the settings as `[CrateDecks],DeviceFingerprint`) and, when
  authenticated, `Authorization: Bearer <access token>`. The token never goes in
  a URL, and redirects are followed only on the server's own origin.
- At most 4 API requests are in flight per server; the rest wait in order.
  Identical GETs in flight share one network request. Audio downloads and the
  event stream do not take one of those slots.
- On `401` it asks the session for one token renewal; the rejected requests and
  the ones sent meanwhile wait for it and are replayed with the new token.
- Retries are described in [Limits and retries](#limits-and-retries).
- JSON answers that need heavy parsing (library pages, profiles) are fetched raw
  and parsed on a worker thread, so the main thread does not block.

### Session and keychain

`crate::Session` (`src/crate/session/cratesession.h`) is the session of this
install with one server (S1):

- Sign-in with email and password (`POST /api/auth/login`) or through the
  browser with Google or Apple (`POST /api/auth/oauth/{provider}/start`, then
  `POST /api/auth/native/exchange`): PKCE (S256), a random `state`, and a
  loopback listener on `http://127.0.0.1:<port>/callback` that waits up to five
  minutes for the browser.
- The access token stays in memory. The refresh token goes to the system
  keychain (QtKeychain, service `app.cratemusic.decks`, one entry per server
  profile ID); it never reaches the settings, the database or the log. When the
  keychain fails, the refresh token is kept for this run only and the user is
  told they will sign in again after a restart.
- At start the session restores itself from the keychain with
  `POST /api/auth/refresh`; offline it counts as signed in and renews once the
  server answers. Sign-out ends the session locally at once and revokes it with
  `POST /api/auth/logout`.
- Server profiles (origin, account ID, display name and the last capabilities
  answer) are rows of `crateserver_servers`, with no secrets.

### Library mirror

Decks mirrors each server's library into its own tables of `crate-decks.sqlite`,
all prefixed `crateserver_` and created idempotently at every start; the
inherited library schema is not modified.

| Table                                                                | Holds                                                                                                    |
| -------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| `crateserver_servers`                                                | Server profiles and their last capabilities answer                                                       |
| `crateserver_tracks`                                                 | One row per server track a container listed, keyed by `(server_id, entity_uid)`                          |
| `crateserver_containers`, `crateserver_container_tracks`             | The container tree (S3), each container's order, and each page's cursor, `ETag` and track count          |
| `crateserver_libraries`                                              | The library's `track_count`                                                                              |
| `crateserver_profiles`                                               | Mix profiles as the server sent them, by `profile_revision`, and the intro and outro cues Decks set      |
| `crateserver_outbox`, `crateserver_ratings`, `crateserver_user_sync` | Writes not yet delivered, last rating sent, and the last synced revision and content of cues/corrections |
| `crateserver_models`, `crateserver_stems`                            | Installed separation models and the stem sidecars Decks has per track                                    |

`crate::library::LibrarySync` (`src/crate/library/cratelibrarysync.h`) fills
them from the S3 routes: the tree, then each container's pages with its cursor.
Every page is asked with the `ETag` it had last time as `If-None-Match`, so a
`304` keeps the stored page. A container's tracks are replaced in one
transaction once its last page arrives, so a sync that fails halfway leaves the
old ones whole. `crate::library::EventSubscriber` listens to
`GET /api/cache/events` and marks the containers that an event affects as dirty
([Cache events](#cache-events)). Search goes to `GET /api/search?fields=dj`
(S9) and does not use the mirror.

### Audio cache and progressive playback

`crate::cache::AudioCache` (`src/crate/cache/audiocache.h`, design D4) keeps a
local copy of every track a deck plays:

- Each track is downloaded whole from
  `GET /api/tracks/by-entity/{uid}/stream` (the original file) into
  `<cache>/<server_id>/<uid[0:2]>/<uid>.<ext>`, by default under
  `~/.cache/Crate/Crate Decks/crate-audio` on Linux, with an index in
  `<cache>/index.sqlite`.
- Downloads wait in a priority queue: a deck being loaded, then the next Auto DJ
  tracks, then the prefetch, then offline sets. At most two stream connections
  per server; a deck's download pauses an offline set or prefetch download if
  none is free.
- A stopped download resumes with `Range: bytes=<n>-` and `If-Range: <ETag>`,
  and a file is checked against `Content-Length` (or the track's `byte_length`)
  before it is renamed into place. A cached file of another `source_revision`
  is downloaded again.
- The limit is 20 GiB by default, with 2 GiB always left free on the volume.
  Least recently used files go first; offline sets and, for the session, tracks
  in a deck or in the Auto DJ queue are pinned and never evicted.

Progressive playback (design D14, plan F4b, merged 2026-11-29/30) lets a deck
load an uncached FLAC, AAC, ALAC or Opus track once its first seconds are there,
filling the file in the order the decoders need and keeping the downloaded
ranges to resume. Play is held until 10 seconds ahead of the play head are there
(5 to 30, configurable), or the DJ confirms. **It is off by default:** gate G3b
(Diego, 2026-11-29) kept it as a preference, because Auto DJ prefetch and
"Prewarm compatibles" already fetch the next tracks while a deck plays. The
settings are `[Crate],ProgressivePlayback` and
`[Crate],ProgressiveSecondsAhead` in `crate-decks.cfg`, both on the Crate page
of the preferences.

### Analysis importer

`crate::analysis::ProfileStore` fetches mix profiles (S4 in batches of up to 200,
or one by one) and `crate::analysis::AnalysisImporter`
(`src/crate/analysis/analysisimporter.h`, design D6) applies one to a track
before it loads:

- Only `full` profiles; any other quality leaves the track to Decks' own
  analysis.
- Intro and outro cues come from the profile when the track has none, or when
  they are the ones Decks set from an older revision. Cues the user set or moved
  stay.
- Crate's beat grid (only if it passes a constant-grid quality check) is not
  applied: the importer supports it, but no preference turns it on. Crate's key
  and ReplayGain from Crate's loudness are preferences, off by default
  (`[Crate],KeyFromCrate` and `[Crate],GainFromLufs`). The F0 spike measured
  Crate's grid 30 to 350 ms away from the local one and its key matching in 3
  of 10 tracks.
- A key the user set, in Decks or as a synced correction (S7), is never
  replaced.

### Smart Mix director

`crate::SmartMixDirector` (`src/crate/smartmix/smartmixdirector.h`, design D8)
plays one server-planned transition between two decks. `crate::PlanClient`
requests plans from `POST /api/playback/transition-plans` with a
`source: "decks"` context built from the capabilities
([What Decks does with each capability](#what-decks-does-with-each-capability)).
The director runs on the main thread from a 60 Hz `Qt::PreciseTimer`, never on
the audio thread, and writes the deck and mixer controls:

- Armed, it waits up to 3 s for the plan; without one it falls back
  (`missing_plan`) and leaves the transition to Auto DJ.
- From 8 s before the start it prepares the incoming deck at the plan's start
  point (`incomingCueMs` plus the `beatPhaseOffsetMs` correction), with
  quantize and sync lock off, neutral EQ and, in beatmatch, the plan's tempo
  ratio. Keylock on the incoming deck is on by default
  (`[Crate],SmartMixKeylock`).
- Running, it starts the incoming deck when the outgoing one reaches the plan's
  cue and follows the plan's crossfader curve, gains and bass handoff.
- Any manual change of a control it drives stops it there; a deck stopped,
  ejected or jumped back cancels the transition and restores the EQs and gains
  it moved.

Smart Mix in Auto DJ is offered only when a signed-in server announces
`beatmatch`. The assistant mode asks for plans of the length the DJ prefers
(8 s by default, 1 to 12 s).

### Write-back, recommendations and stems

- **Outbox** (`src/crate/writeback/outbox.h`, plan F7): play events, likes,
  ratings and, since F8, cue sets and corrections go through
  `crateserver_outbox`, so they survive a restart and an outage. Each server's
  entries go out one at a time and in order; retries are in
  [Limits and retries](#limits-and-retries). A track that plays for less than
  30 s sends no play event (`[Crate],HistoryMinimumSeconds`).
- **Cue sync** (`src/crate/writeback/cratecuesync.h`, plan F8): on load, the
  server's set replaces the local one when its revision is newer; edits are sent
  whole after a short debounce; on `409` the server's set wins when another
  machine wrote it after the local edit, otherwise the edit is sent again on top
  of it. Analysis alone never puts a set on the server.
- **Recommendations** (plan F5): the Compatibles view reads
  `GET /api/tracks/by-entity/{uid}/compatible`; Auto DJ can follow
  `POST /api/paths/preview` and the radio routes (`/api/radio/*`).
- **Stems** (`src/crate/stems/stemjobs.h`, Smart Mix Stems ST5): Decks keeps
  Smart Mix playlists as offline sets, downloads the server's stem file of a
  track when there is one, and otherwise separates it on the DJ's machine with
  the htdemucs model (downloaded on first use, checked by size and SHA-256),
  uploading the resulting analysis when the server allows it. Nothing separates
  while a deck plays.

## Contract at a glance

| Contract                                                  | Routes                                                                                                                             | Feature                                       | Since Crate |
| --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------- | ----------- |
| S1 session                                                | `/api/auth/login`, `/api/auth/oauth/{provider}/start`, `/api/auth/native/exchange`, `/api/auth/refresh`, `/api/auth/logout`        | -                                             | 3.2.0       |
| S2 capabilities                                           | `GET /api/capabilities` (`decks` section)                                                                                          | -                                             | 3.2.0       |
| S9 `playable` in DJ search                                | `GET /api/search?fields=dj`                                                                                                        | -                                             | 3.2.0       |
| Stem analyses and stem files                              | `GET`/`PUT /api/decks/tracks/{uid}/stem-analysis`, `GET /api/decks/tracks/{uid}/stems`                                             | `stems`, `stem_upload`                        | 3.3.0       |
| Smart Mix playlists                                       | `/api/smart-mix/playlists`                                                                                                         | `smart_mix.stems.playlists`                   | 3.3.0       |
| Local refinement                                          | `POST /api/playback/transition-plans` with `localRefinement`                                                                       | `local_refinement`                            | 3.3.0       |
| S3 library navigation                                     | `GET /api/decks/containers`, `GET /api/decks/containers/{kind}/{id}/tracks`                                                        | `library_cursor`                              | 3.4.0       |
| S4 batch profiles                                         | `POST /api/decks/mix-profiles`                                                                                                     | `profiles_batch`                              | 3.4.0       |
| S5 `decks` planner context                                | `POST /api/playback/transition-plans` with `source: "decks"`                                                                       | `beatmatch`, `bass_handoff`, `long_beatmatch` | 3.4.0       |
| S9 audio and profile fields in DJ search                  | `GET /api/search?fields=dj`                                                                                                        | -                                             | 3.4.0       |
| S6 now playing and play events (`deck`, `mix_session_id`) | `POST /api/me/now-playing`, `POST /api/me/play-events`                                                                             | -                                             | 3.5.0       |
| S7 cues and corrections, corrections in plans (F8.SM)     | `POST /api/decks/cues/query`, `PUT /api/decks/cues/{uid}`, `POST /api/decks/corrections/query`, `PUT /api/decks/corrections/{uid}` | `cues`                                        | 3.5.0       |

"Since Crate" is the first release tag of this repository whose
`_decks_features()` or route carries the contract. Crate 3.2.0 is the oldest
server Decks connects to; it needs 3.4.0 for the library and 3.5.0 for the
whole contract. Decks also uses general routes that predate it: streams
(`/api/tracks/by-entity/{uid}/stream`), single mix profiles, track info, likes,
ratings, playlists, recommendations, radio and the cache events.

### What Decks does with each capability

Decks reads `GET /api/capabilities` without a session when a server is added,
and again when it signs in (`stem_upload` depends on the account). It keeps the
last answer in `crateserver_servers` and uses it while the server cannot be
reached. Unknown features are ignored.

| Server answer                                                 | Decks                                                                                                                                                                     |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| No `decks` section (Crate before 3.2.0) or `available: false` | Does not add the server: "This Crate server does not accept Decks."                                                                                                       |
| `min_client_version` newer than the client                    | Does not add the server: "This Crate server needs a newer Decks." Checked before the contract version                                                                     |
| `contract_version` other than 1                               | Does not add the server: "This Crate server and Decks do not speak the same version."                                                                                     |
| No `library_cursor`                                           | The server's library stays empty in the sidebar and the event stream is not opened; the log says the server "does not serve the library to Decks (library_cursor)"        |
| No `profiles_batch`                                           | One `GET /api/tracks/by-entity/{uid}/mix-profile?detail=full` per track. A batch that answers `404` or `405` (an announced feature the server lost) also switches to this |
| No `beatmatch`                                                | Plans are asked with `allowBeatmatch: false`; Smart Mix in Auto DJ is not offered unless another signed-in server announces it                                            |
| No `bass_handoff` or `long_beatmatch`                         | `allowBassHandoff` or `allowLongBeatmatch` is `false` in the plan context                                                                                                 |
| No `smart-mix-v3` in `smart_mix.planner_versions`             | Plans are asked with `smart-mix-v2` and without `localRefinement`                                                                                                         |
| No `local_refinement`                                         | `localRefinement: false`: Decks plays the server's plan as it is                                                                                                          |
| No `cues`                                                     | Cue and correction sync is off for that server; cues stay local                                                                                                           |
| No `stems`                                                    | No stem jobs for that server                                                                                                                                              |
| No `stem_upload`                                              | Decks separates locally but does not upload its analysis                                                                                                                  |

## Session (S1)

Decks is a first-class native client with the same session policy as Listen. It
sends `X-Crate-App: decks/<version>` on every request, logs in with email and
password or with native OAuth (app ID `crate-decks`, PKCE, loopback callback on
`http://127.0.0.1:<port>/callback`), and receives a refresh token. It also sends `X-Device-Fingerprint`, a random ID
created once per install, so each machine keeps its own session. It is
bearer-only: the server never sets auth cookies for it. The full rules are in
the native authentication contract (`docs/technical/listen-native-auth-contract.md`,
section "Native clients: Listen and Crate Decks").

`crv_` access tokens keep working for VirtualDJ and automations; Decks does not
need them.

## Capabilities (S2)

`GET /api/capabilities` includes a `decks` section for every caller:

```json
{
  "decks": {
    "available": true,
    "min_client_version": "0.1.0",
    "contract_version": 1,
    "features": [
      "library_cursor",
      "profiles_batch",
      "beatmatch",
      "bass_handoff",
      "long_beatmatch",
      "cues",
      "stems",
      "stem_upload",
      "local_refinement"
    ]
  }
}
```

| Field                | Meaning                                                                   |
| -------------------- | ------------------------------------------------------------------------- |
| `available`          | The server accepts the Decks client                                       |
| `min_client_version` | Oldest Decks version (semver) the server supports                         |
| `contract_version`   | Integer, bumped on every incompatible change to the Decks server contract |
| `features`           | Decks server contracts this instance serves to this caller                |

Rules:

- `contract_version` changes only on incompatible changes. The server PR that
  makes one bumps it, and the client handles both versions for one release
  ([Compatibility](#compatibility-and-contract-versions)). Additive changes only
  add a value to `features`.
- Clients ignore unknown `features` values and degrade when one is missing.
- Each feature is added by the server change that implements it:

  | Feature                                       | Server change                                                          |
  | --------------------------------------------- | ---------------------------------------------------------------------- |
  | `library_cursor`                              | S3, paginated navigation for clients                                   |
  | `profiles_batch`                              | S4, batch mix profiles                                                 |
  | `beatmatch`, `bass_handoff`, `long_beatmatch` | S5, `decks` context in the planner                                     |
  | `cues`                                        | S7, synchronised cues and corrections                                  |
  | `stems`                                       | Smart Mix Stems ST1, stem analysis reads and the profile stems layer   |
  | `stem_upload`                                 | Smart Mix Stems ST1, stem analysis uploads (only for a caller who may) |
  | `local_refinement`                            | Smart Mix Stems ST3, candidate menu for local refinement               |

  `library_cursor`, `profiles_batch`, `cues`, `stems` and `local_refinement`
  are always present. `stem_upload` is present only when the
  caller's session holds `smart_mix.stems.contribute` and an admin has not
  turned uploads off, so it depends on who asks. `beatmatch` and `long_beatmatch`
  need `CRATE_SMART_MIX_ENABLED` and `CRATE_DECKS_BEATMATCH_ENABLED`;
  `bass_handoff` also needs `CRATE_DECKS_BASS_HANDOFF_ENABLED` (both Decks
  switches default to true; `CRATE_SMART_MIX_ENABLED` defaults to false). Every
  plan for `source = "decks"` carries the `policyLimits` applied to it. Decks features never follow the Android Smart Mix flags
  (`CRATE_ANDROID_*`); `smart_mix.android_*` remains the Android contract. The
  `decks` planner context, its bass handoff and the assist mode's longer blends
  are described in [the Smart Mix design](smart-mix-design.md#8-crate-decks-consumer).

The constants live in `app/crate/api/capabilities.py`
(`DECKS_CONTRACT_VERSION`, `DECKS_MIN_CLIENT_VERSION`, `_decks_features`), and
the allowed feature names in `DecksFeature`
(`app/crate/api/schemas/capabilities.py`).

## Library navigation (S3)

Decks mirrors the user's library into its own tables. Two read-only routes
serve it, announced by the `library_cursor` feature:

- They need a user session. A `crv_` access token gets `401`: the auth
  middleware never lets one reach `/api/decks`, and the handlers answer `403`
  if one ever does. A trusted-header user without a Crate account also gets
  `403`.
- Each request runs one bounded SQL statement and never aggregates over
  `library_tracks`.
- Both answer `If-None-Match` with `304`.
- The Go read plane does not serve them: no edge routes `/api/decks/*` to it,
  so they always reach FastAPI (`test_decks_library_routes_stay_on_fastapi`).

### Container tree

`GET /api/decks/containers`

```json
{
  "library": { "track_count": 136512 },
  "containers": [
    {
      "id": "28",
      "kind": "playlist",
      "name": "Para el coche",
      "parent_id": null,
      "track_count": 52,
      "etag": "6f1e0c2b9a4d7e3f5a8b1c0d2e4f6a8b"
    },
    {
      "id": "8c3c0f8e-1b9e-4f2e-9d55-2f7a1b0c4d6e",
      "kind": "crate",
      "name": "Digging",
      "parent_id": null,
      "etag": "0b7d4f1a2c3e5d6f7a8b9c0d1e2f3a4b"
    },
    {
      "id": "17",
      "kind": "genre",
      "name": "Techno",
      "parent_id": null,
      "track_count": 4312,
      "etag": "9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d"
    },
    {
      "id": "party",
      "kind": "mood",
      "name": "Party",
      "parent_id": null,
      "etag": "5e6f7a8b9c0d1e2f3a4b5c6d7e8f9a0b"
    },
    {
      "id": "me",
      "kind": "recent",
      "name": "Recently Played",
      "parent_id": null,
      "etag": "1f2e3d4c5b6a79881726354453627180"
    },
    {
      "id": "me",
      "kind": "likes",
      "name": "Likes",
      "parent_id": null,
      "etag": "d41d8cd98f00b204e9800998ecf8427e"
    }
  ]
}
```

The tree lists the kinds in this order, and each kind in its own order:

| Kind       | Nodes                                                                                                                      | Id          | Order                  |
| ---------- | -------------------------------------------------------------------------------------------------------------------------- | ----------- | ---------------------- |
| `playlist` | Active playlists the user owns or is a member of, and the public or system playlists they follow (the set VirtualDJ lists) | Playlist id | Name                   |
| `crate`    | Crates the user owns, collaborative crates they are a member of, and public crates they follow                             | Crate UUID  | Name                   |
| `genre`    | The 40 genres with the most albums (`DECKS_GENRE_LIMIT`, the same top list as VirtualDJ's genre folders)                   | Genre id    | Album count, then name |
| `mood`     | One node per mood: `aggressive`, `dark`, `happy`, `party`, `relaxed`, `sad`                                                | Mood key    | Fixed (alphabetical)   |
| `recent`   | One node                                                                                                                   | `me`        | After the moods        |
| `likes`    | One node                                                                                                                   | `me`        | Last                   |

| Field         | Meaning                                                                                                                                                                                                                                                                  |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`          | Unique within its kind, so clients key nodes by `(kind, id)`                                                                                                                                                                                                             |
| `kind`        | Clients ignore kinds they do not know; new kinds are additive                                                                                                                                                                                                            |
| `parent_id`   | Always `null` (there are no folders)                                                                                                                                                                                                                                     |
| `track_count` | Only when the server keeps it precomputed, omitted otherwise: playlists (`playlists.track_count`) and genres (the sum of their albums' `library_albums.track_count`). It counts every entry, including entries without a local track that the tracks endpoint leaves out |
| `etag`        | A membership and order signal, without reading the tracks: see below. Track metadata and profile changes do not change it; they change the page `ETag`                                                                                                                   |

What changes a node `etag`:

- `playlist`: the playlist's `updated_at`, `editorial_revision`, `generation_epoch` or `track_count` (adding, removing or reordering entries bumps `updated_at`).
- `crate`: the crate's `updated_at` (album changes bump it), `is_ordered` or `sort_direction`.
- `genre`: the genre's albums (count and ids) or their track counts.
- `mood`: never. Mood membership follows the analysis; revalidate mood pages with `If-None-Match`.
- `recent`: a new play event.
- `likes`: any like added or removed.

Public and system playlists and public crates that the user does not follow
are not in the tree, but the tracks endpoint serves them (see access below).

`library.track_count` is the number of tracks in the whole library, the count
Decks shows for its Library entry:

- It is always present, `0` for an empty library.
- It adds up the albums' `library_albums.track_count`, the counts the scanner
  keeps and the genre nodes use, so no request counts `library_tracks`.
- Like the playlist and genre counts, it includes tracks without an
  `entity_uid`, which the tracks endpoint leaves out. A track outside any album
  is not counted.
- `library` is not a container: it has no node `etag` and no tracks endpoint. A
  change to it changes the tree's response `ETag` (see caching below).

### Container tracks

`GET /api/decks/containers/{kind}/{id}/tracks?cursor=…&limit=500`

```json
{
  "container": { "kind": "playlist", "id": "28" },
  "tracks": [
    {
      "entity_uid": "0f6b3d9e-5a1c-4e2b-8d7f-1a2b3c4d5e6f",
      "global_track_uid": "6a7b8c9d-0e1f-4a2b-9c3d-4e5f6a7b8c9d",
      "title": "Noah",
      "artist": "Converge",
      "album": "Jane Doe",
      "duration_ms": 245500,
      "bpm": 124.0,
      "camelot": "8A",
      "energy": 0.72,
      "genre": "Metalcore",
      "format": "flac",
      "bitrate": 1411,
      "sample_rate": 44100,
      "bit_depth": 16,
      "byte_length": 43251877,
      "source_revision": "432bd8811cde4ee2c4b333c8ea5eeee1ae3ddce8ee248c94d7afea3e74403112",
      "profile_revision": "98d2b4a5b3372ffe6cc383d06c1dbd22d7feea71ff12728443dce61b61790317",
      "profile_quality": "full",
      "playable": true,
      "cover_url": "/api/vdj/albums/412/cover?size=512"
    }
  ],
  "next_cursor": "WyJwbGF5bGlzdCIsIjI4IixbNTAwLDE4MzRdXQ"
}
```

| Field                                           | Type                     | Meaning                                                                                                                                                                                                                                                             |
| ----------------------------------------------- | ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `entity_uid`                                    | string                   | Library track UID: the key for the stream and mix-profile endpoints                                                                                                                                                                                                 |
| `global_track_uid`                              | string or null           | Global catalog track, when there is one                                                                                                                                                                                                                             |
| `title`, `artist`                               | string                   | Title (the file name when the tag is empty) and artist                                                                                                                                                                                                              |
| `album`                                         | string or null           | Album name                                                                                                                                                                                                                                                          |
| `duration_ms`                                   | integer or null          | Track duration in milliseconds                                                                                                                                                                                                                                      |
| `bpm`                                           | number or null           | BPM of the Smart Mix profile, else the tag BPM                                                                                                                                                                                                                      |
| `camelot`, `energy`                             | string, number           | Key and global energy (0 to 1) of the Smart Mix profile; `null` without one                                                                                                                                                                                         |
| `genre`                                         | string or null           | Track tag, else album tag, else the album's strongest genre                                                                                                                                                                                                         |
| `format`, `bitrate`, `sample_rate`, `bit_depth` | string, integers or null | As the scanner recorded them                                                                                                                                                                                                                                        |
| `byte_length`                                   | integer or null          | Size of the audio file the stream endpoints serve (`stat`). When the file is not playable, the size the scanner recorded                                                                                                                                            |
| `source_revision`                               | string or null           | Revision of the audio file on disk (hash of size, mtime and inode), the same value a current profile records as its source revision. It changes whenever the file changes; `null` when the track is not playable                                                    |
| `profile_revision`, `profile_quality`           | string or null           | The Smart Mix profile `GET /api/tracks/by-entity/{uid}/mix-profile` serves: any analyzer and schema version, as long as its source is not stale. `null` when there is none. `profile_quality` is `full`, `partial`, `legacy` or `unavailable` (the analysis failed) |
| `playable`                                      | boolean                  | Same meaning and check as in the DJ search (S9)                                                                                                                                                                                                                     |
| `cover_url`                                     | string or null           | Album cover (a public route), `null` when the album has none                                                                                                                                                                                                        |

Order, by kind:

- **`playlist`**: playlist position. Entries without a local library track
  (deleted or remote-only) are left out. Inactive playlists are `404`.
- **`crate`**: crates hold albums, so a crate expands to the local tracks of its
  albums: album position in the crate (reversed when the crate is ordered
  descending), then disc and track number, then track id. Albums without local
  tracks add nothing, and a track that appears twice keeps its first place.
- **`genre`**: the tracks of the albums tagged with the genre (`album_genres`),
  by album id, then disc and track number, then track id. Any genre id works,
  not only the ones in the tree.
- **`mood`**: tracks whose score for the mood (`library_tracks.mood_json`) is a
  number of at least `0.5`, highest score first, ties by track id. These are
  VirtualDJ's mood folders.
- **`recent`** (id `me`): the tracks of the user's last 2,000 play events, most
  recently played first, each once. A play whose track row is gone counts for
  the library track with the same entity UID; remote-only plays are left out.
- **`likes`** (id `me`): newest like first. It merges the canonical global likes
  that have a local track with legacy local likes; a track liked twice appears
  once.

Only library tracks with an `entity_uid` are listed.

Access: a playlist can be read by its owner and members, or by anyone when it
is public or a system playlist; a crate by its owner and collaborators, or by
anyone when it is public. Anything else is `403`, also for admins. Genres and
moods are the shared library; `recent` and `likes` are always the caller's.

Errors:

| Status | When                                                                                                                                                                                                                        |
| ------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `400`  | Malformed cursor, or a cursor from another container                                                                                                                                                                        |
| `401`  | No session, or a `crv_` access token                                                                                                                                                                                        |
| `403`  | Another user's private playlist or crate; an access token or an accountless trusted-header user reaching the handler                                                                                                        |
| `404`  | Unknown container, inactive playlist, or an id that is not valid for its kind (a playlist or genre id that is not a number, a crate id that is not a UUID, an unknown mood, `recent` or `likes` with an id other than `me`) |
| `422`  | Unknown kind, `limit` outside 1 to 500, a container id longer than 64 characters or a cursor longer than 1,024                                                                                                              |

Paging:

- `limit` is 1 to 500 (default 500).
- `container.id` echoes the canonical id (`007` becomes `7`, a crate UUID its
  lowercase hyphenated form). The tree already lists canonical ids.
- `next_cursor` is opaque (base64url, no padding, of the kind, the container id
  and the last row's sort key). Send it back unchanged as `cursor`. `null` means
  the last page.
- Pagination is keyset-based. Rows appended to a container (new playlist
  entries, crate albums added at the end) show up on later pages, and a client
  that pages through never gets a row twice or misses one, unless rows are
  removed or reordered meanwhile. `recent` and `likes` are newest first, so a
  play or like added while paging shows up on the first page, not on later ones;
  a mood score that changes while paging can move a track across pages.

Caching:

- Each response carries a strong `ETag` computed from its body (a quoted
  32-character hex string), so it changes with any change to the response: in
  the tree, `library.track_count` or any node; in a page, the tracks, any field
  (`playable` included) or `next_cursor`.
- `If-None-Match` (one value, a list, `*`, or a weak `W/` value) that matches
  gets `304` and no body, with the same `ETag`. The server still runs the query;
  the `304` saves the transfer and the client's parsing.
- Responses are `Cache-Control: private, no-cache`.

Cost (measured 2026-11-09):

- On a synthetic library sized like production, in its own PostgreSQL:
  141,715 tracks in 10,900 albums, 400 genres (the largest on 30% of the
  albums), 134,629 profiles, a 2,000-entry playlist, a 200-album crate, and
  3,500 likes and 60,000 plays for the user, and 98% of the audio files present.
- Every page reads its container in order through indexes and stops after the
  page. No plan reads `library_tracks` sequentially and nothing aggregates over
  it; `test_explain_uses_index` and `test_no_aggregate_over_library_tracks` pin
  both. A 500-track page takes 9,000 to 23,000 shared buffer hits, the tree
  under 1,000.
- There is no stored genre ranking: the tree ranks `album_genres` (about 26,000
  rows) on every request, which is most of the tree's cost. It also adds up the
  albums' track counts for `library.track_count`, one pass over
  `library_albums` (about 11,000 rows).
- `playable`, `source_revision` and `byte_length` come from one `stat` per
  track (`stat_playable_sources`), which resolves the library root once and each
  folder once per page.
- The measurement machine was a laptop under heavy unrelated load (load average
  25 to 31 on 22 hybrid cores), so its times are well above an idle server's.
  There, PostgreSQL executed a 500-track page in 18 to 74 ms and the tree in
  24 ms (`EXPLAIN ANALYZE` without per-node timing). At p95, the statement with
  its rows took 40 to 103 ms, the 500 file checks 17 to 40 ms, and the whole
  request through the app 110 to 277 ms (85 to 176 ms at the median), where a
  trivial endpoint (`/api/capabilities`) already took 63 ms (33 ms at the
  median).
- Side by side under the same load and on the same data, every page was 1.5 to
  3.5 times faster at the median than the first S3 implementation, which
  measured 49 to 61 ms at p95 end to end on a copy of the dev database
  (2026-11-04). The 150 ms budget therefore holds by that extrapolation, not by
  a measurement on an idle server, and there is no `playable` column. Cold disk
  caches add latency to each file check; if that ever breaks the budget,
  availability moves to a column.
- Diego accepted on 2026-11-09 the p95 extrapolation above and the two
  deviations from the plan: genres ranked on every request instead of a
  precomputed top N, and no migration (no `playable` column).

## Batch mix profiles (S4)

Decks imports the Smart Mix analysis of a whole playlist or container at once
(client phase F4) instead of one profile request per track. The route is
announced by the `profiles_batch` feature.

`POST /api/decks/mix-profiles`

```json
{
  "entity_uids": [
    "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
    "7d1e9b44-3f2a-4e8e-8c0d-61b5a2f4d7aa"
  ],
  "detail": "full"
}
```

```json
{
  "profiles": {
    "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10": {
      "trackEntityUid": "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
      "profileRevision": "…",
      "bpm": 124.0,
      "beatGridMs": [512, 996, 1480],
      "stems": { "producer": "crate-server/2026.11.9", "phrases": [] }
    }
  },
  "missing": ["7d1e9b44-3f2a-4e8e-8c0d-61b5a2f4d7aa"]
}
```

Request:

- `entity_uids`: 1 to 200 track entity UIDs. A UID sent twice, or in another
  case, is answered once.
- `detail`: only `full`, the default.

Response:

- `profiles`: each profile is exactly what
  `GET /api/tracks/by-entity/{uid}/mix-profile?detail=full` answers for the
  track, with the same fields, the beat grid and the optional `stems` layer
  (`full_mix_profile_response` in `app/crate/api/smart_mix.py` serves both).
  The keys are the UIDs in lowercase hyphenated form, in request order.
- `missing`: the requested UIDs without a current profile, in request order:
  not a local library track, never analysed, or a file that changed since its
  analysis. These are the UIDs the single endpoint answers with `404`.

Access is the same as for the S3 routes: a user session; a `crv_` access token
gets `401` from the middleware and `403` if it ever reaches the handler, and a
trusted-header user without a Crate account gets `403`. Profiles are part of
the shared local library, so every signed-in user reads the same ones, as with
the single endpoint.

Errors:

| Status | When                                                                                            |
| ------ | ----------------------------------------------------------------------------------------------- |
| `401`  | No session, or a `crv_` access token                                                            |
| `403`  | An access token or an accountless trusted-header user reaching the handler                      |
| `422`  | No UIDs, more than 200, a value that is not a UUID, `detail` other than `full`, or extra fields |

Cost:

- One SQL statement per request (`get_decks_mix_profiles` in
  `app/crate/db/queries/decks_profiles.py`, pinned by `test_single_query`): the
  tracks by `entity_uid = ANY(:entity_uids)` through the unique
  `idx_lib_tracks_entity_uid`, their current profile by primary key, and their
  stem analyses of the same source revision by primary key. A track with
  analyses from both producers comes back on two rows, so at most 400 rows.
- Nothing aggregates over `library_tracks` and nothing touches the audio files.
- Measured 2026-11-10 in a Testcontainers PostgreSQL with 140,000 tracks,
  135,000 profiles and 4,000 tracks with both producers' analyses, on a batch
  of 200 six-minute tracks (767 beats each), 40 of them with stems: PostgreSQL
  executes the statement in about 1.3 ms (1,700 shared buffer hits). The time
  goes to Python, decoding and checking 200 beat grids: 70 to 85 ms at p95 for
  the read, 120 to 130 ms at p95 for the whole request through the app (about
  1.4 MB of JSON), on a laptop with a load average of 2 to 3, where
  `/api/capabilities` took 10 ms at p95. The single endpoint pays the same per
  track, so one batch replaces 200 requests of that cost.

## Stem analyses (Smart Mix Stems ST1)

Crate Decks separates tracks into stems on the DJ's machine and shares the
result as a `stem-analysis/1` document: per-stem level curves, never audio. The
format, its storage and which analysis applies are in the Smart Mix operations
doc (`docs/technical/smart-mix-operations.md`, section "Stem analyses").

| Route                                                     | Use                                                                     |
| --------------------------------------------------------- | ----------------------------------------------------------------------- |
| `GET /api/decks/tracks/{uid}/stem-analysis`               | The analysis Smart Mix uses for the track's current file, as a document |
| `PUT /api/decks/tracks/{uid}/stem-analysis`               | Upload Decks' own analysis of the track                                 |
| `GET /api/decks/tracks/{uid}/stems`                       | Download the server's stem file of the track (Smart Mix playlists)      |
| `GET /api/tracks/by-entity/{uid}/mix-profile?detail=full` | The profile with its `stems` layer, when an analysis applies            |

The `/api/decks` routes take a Decks session; `crv_` access tokens do not reach
them. A UID outside the server's local library answers 404.

**Read.** `GET` answers the analysis of the track's current source revision, the
stronger separator first and the server's on a tie, in the same JSON an upload
sends. It answers 404 when the track has no profile, when its file changed since
its analyses, or when it has none. Decks reads it before separating a track.

**Upload.** An upload is untrusted input. The server checks, in this order:

| Check                                                                                      | Answer |
| ------------------------------------------------------------------------------------------ | ------ |
| A session                                                                                  | 401    |
| The `smart_mix.stems.contribute` permission (owner and admin roles by default)             | 403    |
| A body of at most 64 KiB, by `Content-Length` and while reading it                         | 413    |
| Uploads turned on (`stem_uploads_enabled` in `PUT /api/settings/smart-mix`, on by default) | 403    |
| A valid `stem-analysis/1` document with no unknown fields                                  | 422    |
| A `crate-decks/<version>` producer: Decks cannot pass its analysis off as the server's     | 422    |
| A local track with that UID                                                                | 404    |
| `sourceRevision` equal to the profile's `sourceRevision` of the current file               | 409    |
| `durationMs` within 2 % of the profile's duration                                          | 422    |

A 409 means the file changed after Decks got the track: the client fetches the
profile again before it separates or uploads again. When everything passes, the
answer is `{"result": "stored" | "replaced" | "kept_stronger"}`.
`kept_stronger` stores nothing, because the server already has an analysis of
the same file from an equal or stronger separator, so retrying the same upload
changes nothing. Each stored upload records the uploader in `contributed_by`.

**Profile layer.** With `detail=full`, the profile gains an optional `stems`
object when an analysis of its current file applies: `producer`,
`separatorModel`, `separatorVersion`, `vocalDetector` (`stem-vocals-1`) and
`phrases`, one entry per phrase with `startMs`, `endMs`, the mean level byte of
`drums`, `bass`, `other` and `vocals`, and whether the phrase has each of
vocals, bass and drums (`vocalPresent`, `bassPresent`, `drumsPresent`; cuts in
`docs/technical/smart-mix-operations.md`, "Stem analyses"). The summary profile
never carries it, because the Go read plane serves the summary natively.
`smart-mix-v3` scores with the layer when both tracks of an edge have one and
the request is Crate Decks' (`source: "decks"`; no other client gets the layer)
and the edge belongs to the beatmatch family (both tracks' genre priors at least 0.5,
with the machine-drum industrial family in, STEM-G1), and says so with
`stemsUsed: true` on the plan.

**Stem files.** For the tracks of Smart Mix playlists the server also keeps
the separated audio, when `smart_mix.stems.storage` is true in
`GET /api/capabilities`. `GET /api/decks/tracks/{uid}/stems` answers one MP4
(`audio/mp4`) with three AAC streams at 256 kbps, in this order: drums, bass
and vocals, each named in its handler (`handler_name`), at 44.1 kHz stereo.
There is no `other` stream: Decks computes it as its own decode minus the three
stems (STEM-D9). Range requests are served (`206` with `Content-Range`), so a
download can resume. The route answers 404 when the server has no stem file of
the track's current file: not separated yet, separated from a file that has
changed since, evicted by the server's quota, or a server that keeps no stem
files. Decks then separates the track itself; the analysis may still be there
(`GET .../stem-analysis`). A download counts as use of the file and of the
caller's Smart Mix playlists that hold the track, which keeps them from being
evicted first. A five-minute track is about 29 MB.

## Smart Mix playlists (Smart Mix Stems ST2)

A Smart Mix playlist is a playlist its owner marks for Smart Mix. The mark is
the same for Listen, the web app and Decks: the server separates the
playlist's tracks into stems, and Decks keeps the playlist as an offline set
(it replaces Decks' own offline sets). How the server stores the state and
queues the work is in the Smart Mix operations doc
(`docs/technical/smart-mix-operations.md`, section "Smart Mix playlists").
`smart_mix.stems.playlists` in `GET /api/capabilities` says the server offers
them.

| Route                                              | Use                                                                |
| -------------------------------------------------- | ------------------------------------------------------------------ |
| `GET /api/smart-mix/playlists?sinceRevision=N`     | The caller's Smart Mix playlists changed after revision `N`        |
| `GET /api/smart-mix/playlists/{playlistId}`        | The playlist's state, its tracks' stem progress and an estimate    |
| `PUT /api/smart-mix/playlists/{playlistId}`        | Turn Smart Mix on or off: `{"enabled": true \| false}`, owner only |
| `GET /api/playlists`, its detail, `playlists-page` | Each playlist carries `smartMix: {enabled, ready, total}`          |

All of them take a session; `crv_` access tokens do not reach them.

**Sync.** Every change of one of the user's Smart Mix playlists takes the next
value of a per-user revision: turned on, turned off, or tracks added, removed
or replaced while it is on. The list answers
`{"revision": R, "playlists": [...]}`, oldest change first, including
playlists turned off. Each item has `playlistId`, `enabled`, `enabledAt`,
`disabledAt`, `lastUsedAt`, `revision` and `updatedAt`. Decks keeps `R` and
sends it as `sinceRevision` next time; without it, the list has every Smart
Mix playlist the user ever turned on. A deleted playlist loses its Smart Mix
row with it and is not listed as a change: Decks drops offline sets whose
playlist no longer exists in `GET /api/playlists`. A change of tracks comes as
a new revision of the playlist, so Decks reads its tracks again from
`GET /api/playlists/{id}`.

**Turning it on or off.** Only the playlist's owner can, and system playlists
have none: anyone else gets 403, and an unknown playlist 404. Setting the state
the playlist already has changes nothing (turning on again only queues the
tracks still missing). Turning it on answers 409 when the playlist, or all of
the owner's Smart Mix playlists together, would hold more distinct local
tracks than the instance allows (`stem_max_tracks_per_playlist`, 300 by
default, and `stem_max_tracks_per_user`, no limit by default, both in
`PUT /api/settings/smart-mix`). Adding tracks to a Smart Mix playlist past
those limits answers 409 too, in `POST /api/playlists/{id}/tracks`, in
`POST /api/playlists/{id}/generate` and in OpenSubsonic. The answer is the
playlist's state, as in the list; a playlist that was never on answers
`enabled: false` with null dates and revision.

**Progress.** The status adds `total` (distinct local tracks while it is on),
`counts` per state and `tracks`, one per local track in playlist order with
`trackId`, `trackEntityUid`, `state` and `attempts`:

| `state`     | Meaning                                                    |
| ----------- | ---------------------------------------------------------- |
| `ready`     | The server has a stem analysis of the track's current file |
| `pending`   | Waiting for separation                                     |
| `analyzing` | Being separated                                            |
| `failed`    | Separation failed for this file; retried up to 3 attempts  |

`estimatedSecondsLeft` is the time left for the playlist's pending and
analysing tracks at the server's recent pace, without other queued work; it is
null while the playlist is off. The owner, collaborators and admins read the
status; other users get 403.

**Playlist responses.** `smartMix` is `{enabled, ready, total}`: `ready` of
`total` local tracks have server stems, both 0 while Smart Mix is off. It is
computed for all listed playlists in one query. It is reported on the caller's
own and shared playlists (`GET /api/playlists`, `playlists` in
`GET /api/me/playlists-page`, and the detail for the owner and collaborators),
and is null elsewhere. The Go read plane serves none of these routes.

## Local refinement (Smart Mix Stems ST3)

The server plan is the baseline; Crate Decks may refine it locally with its own
stems (STEM-D10). It asks for the material with `plannerVersion:
"smart-mix-v3"` and a `decks` context:

```json
{
  "plannerVersion": "smart-mix-v3",
  "edges": [
    {
      "outgoingTrackEntityUid": "…",
      "incomingTrackEntityUid": "…",
      "context": {
        "source": "decks",
        "automatic": true,
        "offline": false,
        "preferredDurationMs": 12000,
        "userCueProfile": "auto",
        "allowBeatmatch": true,
        "allowTempoAdjustment": true,
        "allowBassHandoff": true,
        "allowLongBeatmatch": true,
        "localRefinement": true
      }
    }
  ]
}
```

Each plan then also carries:

- **`candidates`**: the v3 menu, best first (index 0 is the served plan), each
  with `outgoingPhrase`, `incomingPhrase`, `lengthBars`, `structureUsed`,
  `stemsUsed` (only when true), `score`, the `breakdown` (the six components,
  `vocal` and, with stems on both tracks, `stems`: `vocalOverlapMs`,
  `bassOverlapMs`, `drumsOnlyEntry`, `vocalFreeExit`) and the complete `plan`.
  Null values are left out.
- **`policyLimits`**, when both tracks have a profile: the planner policy
  resolved for the edge. A plan Decks builds (another candidate, a phrase moved
  by one, another length or bass handoff) is valid when it keeps every bound,
  all inclusive:

  - duration from `minimumTransitionMs` to `maximumTransitionMs`, or up to
    `maximumLongBeatmatchMs` as a beatmatched `dj-blend` when both
    `longBeatmatchAllowed` (the context) and `longBeatmatchEligible` (the
    tracks' tempo stability);
  - `|incomingTempoRatio − 1|` within `maximumTempoAdjustment` in beatmatch,
    exactly 1 otherwise, and within 0.001 without `tempoAdjustmentAllowed`;
  - each deck's gain from `−maximumCutDb` to the lower of `maximumBoostDb` and
    its peak-limited gain (`outgoingPeakLimitedGainDb`,
    `incomingPeakLimitedGainDb`), or exactly that peak-limited gain (a hot
    master), within 0.001 dB;
  - outgoing cue from `outgoingEarliestCueMs`, outgoing cue + duration up to
    `outgoingLatestEndMs`, incoming cue + duration × the incoming tempo (in
    beatmatch) up to `incomingLatestEndMs`;
  - `bassHandoff: "balanced"` only with `bassHandoffAllowed`, beatmatch only
    with `beatmatchAllowed`;
  - `phraseLengths` are the lengths the menu tries; `rulesRevision` is the
    planner's.

  `crate.smart_mix.evaluation.limit_violations` is the reference check: on a
  plan that mixes, it gives exactly the codes of `policy_violations` (a test
  compares both on hundreds of plans around every bound). Gapless plans and the
  350 ms short cut are not refinements: Decks keeps the server's plan there.

Without `localRefinement`, with another `source` or with `smart-mix-v2` the
response does not change, and the flag does not split the plan cache outside
the `decks` context. Android and the VirtualDJ plugin get exactly the plans and
cache keys they got before. Since S5 (Crate 3.4.0) the `decks` context has its
own switches: its bass handoff follows `CRATE_DECKS_BASS_HANDOFF_ENABLED`
(`_bass_handoff_allowed` in `app/crate/api/smart_mix.py`), never the Android
flag.

## Now playing and play events (S6)

Decks reports listening through the same endpoints as Listen; no new columns or
migrations are involved.

- `POST /api/me/play-events`: one event per track actually played, with
  `device_type: "decks"`, `play_source_type: "decks"` and a stable
  `client_event_id` for deduplication. Both labels are free-form strings, as for
  every other client.
- `POST /api/me/now-playing`: the usual heartbeat (the state expires 90 s after
  the last one) plus two optional fields that only Decks sends:

  - `deck`: integer `1`-`4`, the deck the track plays on. Anything else (`0`,
    `5`, `"2"`, `2.5`, `true`) is rejected with 422.
  - `mix_session_id`: string of at most 128 characters naming the mix session.
    A blank value is dropped.

  Both are stored in the ephemeral now-playing state only when present, so the
  state other clients write keeps its current shape. `{"playing": false}` still
  clears it.

A call is attributed to Decks when it carries `X-Crate-App: decks/<version>` or
its session was created by Decks (`app_id` `crate-decks`). For those calls the
server fills `device_type`, `app_platform` and (for play events)
`play_source_type` with `decks` when the client leaves them out; values the
client sends are kept. A Decks now-playing heartbeat marks the user's Decks
session as active in the admin session list and user presence, the way a Listen
heartbeat does for Listen sessions.

Stats need no special case: the listening projections key on the user and the
track, and the product KPIs group plays by `app_platform` and
`play_source_type`, so Decks plays appear there as `decks`.

## Cues and corrections (S7)

Each user keeps their own cues and their own BPM, beat grid and key corrections
for every track, and Decks synchronises them across the user's machines (client
phase F8). The routes are announced by the `cues` feature. They are the user's
data: two users of the same server never see each other's cues or corrections.

### Data model

Migration `166` (`app/crate/db/schema_sections/decks_cues_v166.py`) adds three
tables:

| Table                    | Key                                     | Holds                                                                                              |
| ------------------------ | --------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `user_track_cue_sets`    | `(user_id, entity_uid)`                 | The revision of the user's whole cue set for the track, `updated_at`, `client_id`                  |
| `user_track_cues`        | `(user_id, entity_uid, cue_type, slot)` | One cue: `start_ms`, `end_ms`, `label`, `color`, and its own `revision`, `updated_at`, `client_id` |
| `user_track_corrections` | `(user_id, entity_uid)`                 | `bpm`, `beat_grid_format` + `beat_grid_data`, `key`, `revision`, `updated_at`, `client_id`         |

Choices:

- **The revision belongs to the set.** A client replaces the whole cue set of a
  track in one PUT with one `base_revision`, so one revision per user and track
  is what it compares against. It lives in `user_track_cue_sets`, which keeps
  its row when the set is emptied, so a revision never goes back to zero and a
  client that never saw a clearing cannot undo it. Each cue's `revision` is the
  set revision that last changed that cue (unchanged cues keep theirs); it is
  server bookkeeping and is not part of the API.
- **Users, not tracks, own the rows.** `user_id` references `users(id)` with
  `ON DELETE CASCADE`, as the other per-user tables do. `entity_uid` is a plain
  `UUID` without a foreign key to `library_tracks`, like
  `user_play_events.track_entity_uid` and `playlist_tracks.track_entity_uid`:
  the entity UID is the track's stable identity, and the user's cues must
  survive library rescans and repairs. A write still needs the track in the
  local library (`404` otherwise).
- **Hot cue slots are Mixxx's.** `hotcue`, `loop` and `jump` cues are all Mixxx
  hot cues, so they share the 36 slots `0`-`35`. Besides the
  `(cue_type, slot)` key, a partial unique index on `(user_id, entity_uid, slot)`
  for those three types keeps one of them per slot. `main`, `intro` and `outro`
  are single cues in slot `0`.
- **Times are milliseconds as `DOUBLE PRECISION`,** rounded to 0.001 ms by the
  API, because Mixxx positions are sample frames and a whole millisecond is
  44 frames at 44.1 kHz: a saved loop must come back the length it was.
- **The grid uses the profiles' codec.** A corrected grid is stored as
  `delta-ms-v1` bytes by `encode_beat_grid` (`app/crate/smart_mix/beat_grid.py`),
  exactly as `track_mix_profiles.beat_grid_data`, and served decoded as
  `beat_grid_ms`, as the mix profiles serve `beatGridMs`.
- **The key is a Camelot code** (`1A`-`12B`), the notation the Decks track lists
  (`camelot`) and the planner use.
- Table `CHECK` constraints repeat the per-cue rules below, so a write that
  skips the API still cannot store an invalid cue.
- Reads are by primary key; no other index is needed. Nothing joins or
  aggregates over `library_tracks`.

### Revisions and conflicts

Every PUT carries `base_revision`: the revision the client last read or wrote
for that track, `0` when it has seen none (a track listed in `missing`). The
server locks the stored row and then:

1. `404` when the track is not in the local library.
2. `200` with the stored content, writing nothing, when the submitted content is
   already the stored content, **whatever `base_revision` says**. A retried PUT
   whose response was lost succeeds instead of conflicting with itself.
3. `409` when `base_revision` is not the stored revision. The body carries the
   stored content and revision in `current`; nothing is written.
4. Otherwise `200`: the content is replaced, the revision goes up by one,
   `updated_at` becomes the server time and `client_id` the one sent.

A client that gets `409` merges (F8.C-PR1: the server's set wins when it is
newer) and PUTs again with `current.revision` as its base. Revisions start at
`1` and only go up; a set emptied with `"cues": []` and a correction cleared
with all values `null` keep their row and their revision. A PUT of an empty set
or an all-null correction over nothing stored is case 2: `200` with revision
`0`, nothing stored.

### Server time

Every S7 response body carries `server_time` at its top level: the database
clock when the response was read, in the format of `updated_at` (ISO 8601 in
UTC with microseconds, `Z` suffix). It sits next to `cue_sets`/`corrections`
and `missing` in a query, next to the stored set's or correction's own fields
in a PUT `200`, and next to `detail` and `current` in a `409` (not inside
`current`). A `404` or `422` has none.

Use it to decide "the server's set is newer" in the server's clock, not the
local one: on every S7 response, keep `offset = server_time - local time at
receipt`; stamp each local edit with `local time + offset`; and compare that
with the server's `updated_at`. The offset absorbs the machine's clock error;
it is off by at most the request's latency.

`server_time` is `clock_timestamp()`, read once per response in the same
transaction as the content: in the query's single statement (after its
snapshot) and as the last statement of a PUT. Writes stamp `updated_at` with
`now()`, their transaction's start, which is before they commit. So every
`updated_at` in a response is at or before its `server_time`; after a PUT
that stored a change, the two differ by the time the write took. `now()` alone would break that for reads: a write whose transaction
started after the reader's and committed before the reader's statement carries
a later `now()` than the reader's.

### Read cue sets

`POST /api/decks/cues/query`

```json
{
  "entity_uids": [
    "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
    "7d1e9b44-3f2a-4e8e-8c0d-61b5a2f4d7aa"
  ]
}
```

```json
{
  "cue_sets": {
    "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10": {
      "entity_uid": "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
      "revision": 3,
      "updated_at": "2026-11-16T18:02:11.418204Z",
      "client_id": "5f0c6e9a-0d1b-4d55-9b3e-6f1d9c1a7e20",
      "cues": [
        {
          "cue_type": "main",
          "slot": 0,
          "start_ms": 120.0,
          "end_ms": null,
          "label": null,
          "color": null
        },
        {
          "cue_type": "intro",
          "slot": 0,
          "start_ms": null,
          "end_ms": 30000.0,
          "label": null,
          "color": null
        },
        {
          "cue_type": "hotcue",
          "slot": 0,
          "start_ms": 15240.517,
          "end_ms": null,
          "label": "Drop",
          "color": "#ff8800"
        },
        {
          "cue_type": "loop",
          "slot": 2,
          "start_ms": 61875.0,
          "end_ms": 69375.0,
          "label": "Build",
          "color": "#00aaff"
        }
      ]
    }
  },
  "missing": ["7d1e9b44-3f2a-4e8e-8c0d-61b5a2f4d7aa"],
  "server_time": "2026-11-16T18:07:03.552918Z"
}
```

- `entity_uids`: 1 to 200 track entity UIDs; a UID sent twice, or in another
  case, is answered once. No other fields are accepted.
- `cue_sets`: the caller's stored sets, keyed by lowercase hyphenated UID, in
  request order. `cues` lists the whole set in a fixed order: `main`, `intro`,
  `outro`, then `hotcue`, `loop` and `jump`, each by slot. A set with
  `"cues": []` was cleared and still has its revision.
- `missing`: the requested UIDs with nothing stored, in request order. They read
  as revision `0` with no cues. A UID outside the library is simply missing.
- `server_time`: see [Server time](#server-time). Present even when every UID
  is missing.

### Replace a cue set

`PUT /api/decks/cues/{entity_uid}`

```json
{
  "base_revision": 3,
  "client_id": "5f0c6e9a-0d1b-4d55-9b3e-6f1d9c1a7e20",
  "cues": [
    { "cue_type": "main", "slot": 0, "start_ms": 120.0 },
    {
      "cue_type": "hotcue",
      "slot": 0,
      "start_ms": 15240.517,
      "label": "Drop",
      "color": "#FF8800"
    },
    { "cue_type": "loop", "slot": 2, "start_ms": 61875.0, "end_ms": 69375.0 },
    { "cue_type": "jump", "slot": 3, "start_ms": 32000.0, "end_ms": 96000.0 }
  ]
}
```

`200` answers the stored set, in the shape of a `cue_sets` entry, plus
`server_time` next to its fields:

```json
{
  "entity_uid": "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
  "revision": 4,
  "updated_at": "2026-11-16T18:05:12.660431Z",
  "client_id": "5f0c6e9a-0d1b-4d55-9b3e-6f1d9c1a7e20",
  "cues": [
    {
      "cue_type": "main",
      "slot": 0,
      "start_ms": 120.0,
      "end_ms": null,
      "label": null,
      "color": null
    }
  ],
  "server_time": "2026-11-16T18:05:12.664907Z"
}
```

(The `cues` list is shortened here; it is the whole stored set.) `409`
answers:

```json
{
  "detail": "Cue set revision conflict",
  "current": {
    "entity_uid": "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
    "revision": 5,
    "updated_at": "2026-11-16T18:05:40.002113Z",
    "client_id": "a41e2b7c-1f3d-4b8a-9c6e-2d7f0e5b3a91",
    "cues": []
  },
  "server_time": "2026-11-16T18:06:02.118745Z"
}
```

Request:

- `base_revision`: integer `>= 0`, required.
- `client_id`: optional, 1 to 128 characters. Decks sends its
  `X-Device-Fingerprint` value, so it can tell its own writes from another
  machine's. The server stores it and echoes it; it does not authorise anything.
- `cues`: required, the whole new set, at most 39 cues. Omitted cue fields are
  `null` (`slot` is `0`).

Cue rules (`422` otherwise):

| `cue_type` | `slot`                                  | `start_ms`                           | `end_ms`                                                   |
| ---------- | --------------------------------------- | ------------------------------------ | ---------------------------------------------------------- |
| `hotcue`   | `0`-`35`, shared with `loop` and `jump` | required                             | `null`                                                     |
| `loop`     | `0`-`35`, shared                        | required, loop start                 | required, `> start_ms`                                     |
| `jump`     | `0`-`35`, shared                        | required, the position jumped **to** | required, the position jumped **from**, `!= start_ms`      |
| `main`     | `0`                                     | required                             | `null`                                                     |
| `intro`    | `0`                                     | optional                             | optional; at least one of the two, `end > start` when both |
| `outro`    | `0`                                     | optional                             | optional; at least one of the two, `end > start` when both |

- Times are milliseconds from the start of the audio file, `0` to `86400000`
  (24 h), finite, rounded to 0.001 ms. A jump stores its positions as Mixxx's
  saved jumps do: `end_ms` before `start_ms` jumps forward.
- At most one cue per `(cue_type, slot)`, and one `hotcue`, `loop` or `jump` per
  slot, so a set has at most 36 slotted cues plus `main`, `intro` and `outro`.
- `label`: up to 200 characters; blank becomes `null`.
- `color`: `#rrggbb` (24-bit RGB, no alpha, no names); stored and returned in
  lowercase.
- No other fields are accepted, in the body or in a cue.

### Read corrections

`POST /api/decks/corrections/query` takes the same body as the cue query.

```json
{
  "corrections": {
    "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10": {
      "entity_uid": "0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
      "revision": 1,
      "updated_at": "2026-11-16T18:10:02.771940Z",
      "client_id": "5f0c6e9a-0d1b-4d55-9b3e-6f1d9c1a7e20",
      "bpm": 127.95,
      "beat_grid_format": "delta-ms-v1",
      "beat_grid_ms": [512, 981, 1450, 1919],
      "key": "8A"
    }
  },
  "missing": ["7d1e9b44-3f2a-4e8e-8c0d-61b5a2f4d7aa"],
  "server_time": "2026-11-16T18:10:05.204377Z"
}
```

`corrections`, `missing` and `server_time` follow the cue query's rules. Each value is `null`
when the user did not correct it (the profile's value applies); a correction
with all three `null` was cleared and keeps its revision.

### Replace a correction

`PUT /api/decks/corrections/{entity_uid}`

```json
{
  "base_revision": 0,
  "client_id": "5f0c6e9a-0d1b-4d55-9b3e-6f1d9c1a7e20",
  "bpm": 127.95,
  "beat_grid_format": "delta-ms-v1",
  "beat_grid_ms": [512, 981, 1450, 1919],
  "key": "8a"
}
```

`200` answers the stored correction in the shape of a `corrections` entry plus
`server_time` next to its fields; `409` answers
`{"detail": "Correction revision conflict", "current": {…}, "server_time": "…"}`.

The body is the whole correction: an omitted value is `null`, which means "not
corrected", not "keep the stored value". Rules (`422` otherwise):

- `base_revision` and `client_id` as for cues.
- `bpm`: `30` to `300`, finite.
- `beat_grid_format` and `beat_grid_ms` go together. The format is only
  `delta-ms-v1`. The grid holds 2 to 100,000 absolute beat positions in
  integer milliseconds, strictly increasing, the first `> 0` and none past
  24 h: the rules `encode_beat_grid` applies to the mix profiles, which the
  schema calls to validate. The server does not check that the grid agrees
  with `bpm`.
- `key`: a Camelot code `1A` to `12B`, any case; stored in uppercase.

### Access, errors and cost

Access is the same as for the other `/api/decks` routes: a user session. A
`crv_` access token gets `401` from the middleware and `403` if it ever reaches
the handler; a trusted-header user without a Crate account gets `403`. Every
read and write is scoped to the session's user.

| Status | When                                                                                               |
| ------ | -------------------------------------------------------------------------------------------------- |
| `401`  | No session, or a `crv_` access token                                                               |
| `403`  | An access token or an accountless trusted-header user reaching the handler                         |
| `404`  | PUT for a track that is not in the local library                                                   |
| `409`  | PUT whose `base_revision` is not the stored revision and whose content differs from the stored one |
| `422`  | A body or cue that breaks the rules above, more than 200 or no UIDs, or a path UID that is not one |

- Each query is one SQL statement (`get_decks_cue_sets` and
  `get_decks_corrections` in `app/crate/db/queries/decks_cues.py`, pinned by
  `test_single_query_per_batch`): `user_id = :user_id AND entity_uid =
ANY(:entity_uids)` on the primary keys, the cues by a left join on theirs.
- A PUT is one transaction (`app/crate/db/repositories/decks_cues.py`): the
  library check, the locked read, the write, and the clock reading.
- Nothing aggregates over `library_tracks` and nothing touches audio files.

### Corrections in Smart Mix (F8.SM)

User corrections do not change the shared Smart Mix profiles. Decks applies a
correction on top of the profile on the machine that loads the track (F8.C-PR2),
and since F8.SM the planner does the same for the plans Decks requests: in
`POST /api/playback/transition-plans`, an edge whose `context.source` is `decks`
plans both of its tracks with the signed-in user's corrections. Listen, the Android
continuation (`POST /api/playback/continuation`, which plans without a user) and
VirtualDJ keep the analyser's values. The rules live in
`app/crate/smart_mix/user_corrections.py` (`apply_user_correction`):

- A cleared correction (all three values `null`) applies nothing.
- Grid: `beatAnchorMs` becomes the first corrected beat. The downbeat anchor and
  the intro and outro beat and downbeat anchors snap to the corrected beat
  nearest the profile's value, which keeps the analysed bar phase; an anchor the
  profile did not have stays `null`. A loaded `beatGridMs` becomes the corrected
  grid.
- BPM: the correction's, or the median beat of the corrected grid when only the
  grid was corrected. It replaces `bpm`, `introBpm` and `outroBpm`. A BPM
  corrected without a grid leaves the anchors as analysed.
- Confidence: a corrected BPM or grid sets `bpmConfidence` to 1, so the plan no
  longer falls back with `low_confidence` for the tempo; a corrected key sets
  `camelot` and `keyConfidence` to 1.
- Phrases: when the corrected BPM is within 2 % of the analysed one, each phrase
  start snaps to the nearest corrected downbeat (every `timeSignature` beats of the
  corrected grid from the snapped downbeat anchor), or stays put without a grid.
  A larger correction, or snapped phrases that would overlap, drops the track's
  phrases (with their voice and stems layers), so smart-mix-v3 plans it with the
  bar heuristic.

The plan request reads the user's corrections of the decks edges' tracks once
(`get_decks_corrections`, one statement for up to 64 UIDs) and applies them
before the plan cache key, the plan, the v3 candidate menu (`localRefinement`)
and `policyLimits` are computed. The plan cache key of a corrected edge adds a
digest of each correction's content (`outgoingCorrection`,
`incomingCorrection`), so a corrected plan is never served to a user without
that same correction; uncorrected edges keep their keys and share plans as
before. Corrected edges are not sent to AI refinement, which keys and prompts on
the shared profiles: they carry no `refinement` (AI refinement is off since SG3).

## Audio availability and plan fields (S9)

### `playable` in DJ search

Decks searches with `GET /api/search?fields=dj&q=…&limit=50`. Each track in that
response carries `playable`:

- `true`: the audio file exists in the library as a regular file, so
  `/api/tracks/by-entity/{uid}/stream` (and the VDJ stream) can serve it.
- `false`: the library row exists but the file is missing, is not a regular
  file, resolves outside the library or cannot be read. Decks should not offer
  it for loading.

The check is the one the stream endpoints use: the path resolves inside the
library (`resolve_source_path`) and `stat` finds a regular file. It runs on every
request, for at most 50 results, through `stat_playable_sources`
(`app/crate/streaming/service.py`), which reads the library root once per batch.
The server path is used for the check and never returned. Access-token DJ queries (a valid DJ query
without `fields=dj`) also carry `playable`.

Plain local, `auto` and federated search do not include `playable`: the Go read
plane serves plain local search natively and must keep the same JSON. Any
`/api/search` request with a `fields` parameter falls back from the read plane
to FastAPI (`searchRoute` in `app/readplane/internal/routes/catalog.go`), so
`fields=dj` gets the DJ filters and `playable` behind the edge too. The S3
track pages carry the same field with the same check.

### Audio and profile fields in DJ search

DJ search tracks also carry the S3 fields Decks needs to import a result
without opening its container, with the same names, types and meaning as the
[container tracks](#container-tracks) table:

- `format`, `bitrate`, `sample_rate`: as the scanner recorded them.
- `source_revision`: revision of the audio file on disk, from the same `stat`
  as `playable`; it matches a current profile's source revision.
- `profile_quality`: quality of the profile
  `GET /api/tracks/by-entity/{uid}/mix-profile` serves, any quality as long as
  its source is not stale. `unavailable` means the analysis failed; such a
  track still has `analysis_required: true` and no `camelot` or `energy`, as
  before.

They come from the same statement as the rest of the result (one primary-key
probe on `track_mix_profiles` per row, at most 50 rows), so the search does not
run another query per track. Search omits `null` fields
(`response_model_exclude_none`), where the S3 pages send them: a missing field
means `null`. Access-token DJ queries carry the same fields; plain local,
`auto` and federated search do not change.

### Plan and profile fields

- **`beatPhaseOffsetMs`** (`POST /api/playback/transition-plans`): beat-phase
  correction for `mode=beatmatch`, 0 in the other modes. It is measured on the
  outgoing (mix) timeline and is smaller than one outgoing beat. It moves the
  incoming start point ahead, never back: when the outgoing reaches
  `outgoingCueMs`, the incoming starts from
  `incomingCueMs + round(beatPhaseOffsetMs × incomingTempoRatio)` ms of its own
  audio, at `incomingTempoRatio` speed. In the other modes it starts at
  `incomingCueMs`.
- **`activeEndMs`** (`GET /api/tracks/by-entity/{uid}/mix-profile`): the musical
  end of the track, the end of the last 50 ms frame whose RMS stays within 35 dB
  of the loudest analysed frame and above −55 dBFS (long files measure it on
  their analysed tail). Fade-out tails fall after it, so it is not a silence
  threshold: a client that needs the point where the audio drops to silence
  (Mixxx's −60 dB N60dBSound) measures it itself. `outroCueMs` is placed
  before it.

The Android client applies the offset the same way
(`NativeTransitionPlan.startIncomingCueMs()`); the planner computes it in
`_beat_phase_offset` (`app/crate/smart_mix/planner.py`), and the analyser
computes `activeEndMs` in `detect_mix_cues`
(`app/crate/smart_mix/cue_detection.py`).

## Operation

### Connecting Decks to a server

There is nothing to register on the server. Every Crate from 3.2.0 answers
`decks.available: true`, and Decks is recognised by its `X-Crate-App` header
alone. The user adds the server in Decks (first start, or _Preferences · Crate_)
by its address:

- HTTPS is assumed when no scheme is typed. Plain HTTP is accepted without
  asking only for this computer (`localhost`, `127.0.0.0/8`, `::1`), after a
  confirmation on the local network (private ranges, link-local, names without
  a dot and `.local`, `.lan`, `.home.arpa`, `.internal`), and never elsewhere
  (`src/crate/client/crateserveraddress.h`).
- Decks reads `GET /api/capabilities` without a session and refuses the server
  as described in
  [What Decks does with each capability](#what-decks-does-with-each-capability);
  an answer that is not a capabilities document gives "This does not look like
  a Crate server."
- Then the user signs in, and the server keeps one session per machine.

What the operator controls:

| Setting                                                                                         | Effect on Decks                                                                                             |
| ----------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`, `APPLE_CLIENT_ID` and the rest of the provider setup | Browser sign-in with that provider, as for Listen                                                           |
| `NATIVE_OAUTH_EXCHANGE_ENABLED` (on by default)                                                 | Off, browser sign-in answers `503`; password sign-in still works                                            |
| `CRATE_SMART_MIX_ENABLED` (off by default)                                                      | Smart Mix plans, and with it `beatmatch`, `bass_handoff`, `long_beatmatch` and `smart_mix.planner_versions` |
| `CRATE_DECKS_BEATMATCH_ENABLED`, `CRATE_DECKS_BASS_HANDOFF_ENABLED` (on)                        | Decks' own beatmatch and bass handoff switches (S5); the Android flags never affect Decks                   |
| `smart_mix.stems.contribute` permission, `stem_uploads_enabled`                                 | Who may upload stem analyses (`stem_upload`)                                                                |
| Stem quota and stems directory                                                                  | Whether the server keeps stem files for Decks (`smart_mix.stems.storage`)                                   |
| `CRATE_LOGIN_RATE_LIMIT_*`                                                                      | Failed password sign-ins allowed per email and per IP (5 per 15 minutes by default) before `429`            |

### Authentication

The session rules are in [Session (S1)](#session-s1) and the native
authentication contract (`docs/technical/listen-native-auth-contract.md`,
section "Native clients: Listen and Crate Decks"). In short:

- **Password:** `POST /api/auth/login` with email and password returns an access
  token and a refresh token in the JSON body. Decks never receives cookies.
- **Browser (OAuth with PKCE and loopback):** Decks opens a listener on
  `127.0.0.1` with a free port, then `POST /api/auth/oauth/{google|apple}/start`
  with `return_to: http://127.0.0.1:<port>/callback`, a S256
  `native_code_challenge` and a `native_state`. The server answers a
  `login_url` that Decks opens in the browser. After the provider, the server
  redirects the browser to the loopback with `code` and `state`; Decks checks
  the state and calls `POST /api/auth/native/exchange` with the code and the
  verifier. The provider callback stays on the registered Listen origin, so no
  provider configuration is needed for Decks.
- **Renewal:** access tokens last one hour and sessions 30 days, as for Listen.
  Decks renews with `POST /api/auth/refresh` when a request gets `401`.
- **Revocation:** sign-out calls `POST /api/auth/logout`. Revoking the session
  from the admin session list makes the next renewal fail, and Decks asks the
  user to sign in again.
- **Access tokens** (`crv_`) never reach `/api/decks`; Decks does not use them.

### Limits and retries

Server limits that shape the client:

- Library pages: `limit` 1 to 500. Profile, cue and correction queries: 1 to 200
  UIDs. Stem analysis uploads: 64 KiB.
- Password sign-in: `429` after the failed attempts allowed by
  `CRATE_LOGIN_RATE_LIMIT_*`.

What `crate::Client` does (`ClientOptions` in
`src/crate/client/crateclient.h`):

- GET, PUT and DELETE are retried on `429`, `502`, `503` and `504`, up to 3
  attempts in all. The wait is exponential from 500 ms with jitter (0.5 to 1.5
  times), or the server's `Retry-After` in seconds when it sends one. A
  `Retry-After` longer than 30 s is not waited for: the request fails. A
  `Retry-After` HTTP date is not read; the backoff applies.
- POST is never retried by the client, so a sign-in, a query or a plan request
  that fails reports the error. Network errors without an HTTP answer are not
  retried either; a request that transfers nothing for 30 s fails.
- A `304` is not an error: the caller keeps what it has.

Writes go through the outbox, which retries on its own
(`src/crate/writeback/outbox.h`): no network, no session, `408`, `425`, `429` or
a `5xx` are retried after 1 s, 5 s, 30 s and 5 min, then every 30 min, and an
entry stuck that long is set aside so it does not block other tracks. Any other
`4xx` drops the entry with a log line. Entries older than seven days are dropped
unsent.

Audio downloads retry a transfer that breaks off after receiving data up to 3
times, resuming from where it stopped.

### Cache events

Decks keeps its mirror current with the server's cache invalidation stream,
`GET /api/cache/events` (server-sent events, signed-in users only). The Go read
plane relays it, with FastAPI as fallback (`app/readplane/internal/routes/cache_events.go`,
`app/crate/api/cache_events.py`).

- Each event is `id: <n>` and `data: <scope>`; a heartbeat comes every 30 s.
- On reconnect Decks sends `Last-Event-ID`, and the server replays the events
  it missed from the last 500 kept in Redis. A client away for longer than
  those 500 events misses the rest; the next start fetches the tree again.
- Decks reconnects after 1 s, doubling up to 60 s.
- The stream is opened only for servers that announce `library_cursor`.

How Decks reads the scopes (`EventSubscriber::invalidationOf`):

| Scope                 | Decks marks dirty                         |
| --------------------- | ----------------------------------------- |
| `playlist:<id>`       | That playlist                             |
| `crate:<id>`          | That crate                                |
| `playlists`, `crates` | The tree, which is fetched again          |
| `likes`               | The `likes` container                     |
| `history`             | The `recent` container                    |
| `library`, `*`        | Everything, and the tree is fetched again |
| Anything else         | Nothing                                   |

The server sends `X-Accel-Buffering: no` and `Cache-Control: no-cache`; a
reverse proxy in front of Crate must not buffer or time out this stream, or
Decks only learns of changes when it reconnects.

### Logs and diagnosis

**On the DJ's machine.** Decks logs to `crate-decks.log` in its settings folder
(`~/.cratedecks/` on Linux, or the folder given with `--settingsPath`). Each
Crate component logs under its own name, for example `crate::Client`,
`crate::Session`, `crate::library::LibrarySync`,
`crate::library::EventSubscriber`, `crate::cache::AudioCache`,
`crate::PlanClient` and `crate::AutoDJSmartMixAdapter`. `--log-level debug`
adds the retries and the per-request detail. Tokens, passwords and the
keychain's contents are never logged.

| Symptom                                      | Where to look                                                                                                                    |
| -------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| "Cannot reach the server" when adding it     | The address and TLS; `GET /api/capabilities` from that machine                                                                   |
| Server refused when adding it                | `decks` in `GET /api/capabilities`: Crate version, `min_client_version`, `contract_version`                                      |
| Signed out after every restart               | "The keychain is unavailable" in the log: the system keychain is missing or locked                                               |
| Browser sign-in never comes back             | "Cannot listen on 127.0.0.1" (a local firewall), a timeout after five minutes, or `503` with `NATIVE_OAUTH_EXCHANGE_ENABLED` off |
| Empty library in the sidebar                 | "does not serve the library to Decks (library_cursor)": the server is older than 3.4.0                                           |
| Library does not follow changes              | `crate::library::EventSubscriber` reconnecting in the log; a proxy buffering `/api/cache/events`                                 |
| No Smart Mix in Auto DJ                      | `beatmatch` missing: `CRATE_SMART_MIX_ENABLED` or `CRATE_DECKS_BEATMATCH_ENABLED` off on the server                              |
| Plays, likes or cues not reaching the server | Outbox lines in the log: retrying, set aside, or dropped with the server's answer                                                |

**On the server.** Decks requests are ordinary API requests: they show in the
`crate-api` logs with their status (`docker compose logs --tail=100 crate-api
crate-readplane`, see [Operations](operations.md)). Every Decks session is stored
with app ID `crate-decks` and its own device fingerprint, so the admin session
list shows one session per machine and marks it active while Decks sends
now-playing heartbeats (S6). Decks plays appear in stats under `app_platform`
and `play_source_type` `decks`. Plan requests are Smart Mix requests with
`source: "decks"`; diagnose them as in the
[Smart Mix operations](smart-mix-operations.md) doc.

## Compatibility and contract versions

Three values in `capabilities.decks` decide whether a Decks build and a server
work together:

- **`features`** carry every additive change. A new route or field the client
  can live without gets a new feature name; old clients ignore it and new
  clients degrade when an old server does not send it. This is the normal path,
  and every change so far (S3 to ST3) took it: `contract_version` has been 1
  since 3.2.0.
- **`contract_version`** (`DECKS_CONTRACT_VERSION` in
  `app/crate/api/capabilities.py`) goes up only when a change to S1-S7 breaks
  existing clients: a route, field or meaning that a released Decks relies on
  changes or goes away.
- **`min_client_version`** (`DECKS_MIN_CLIENT_VERSION`, `0.1.0` today) is the
  oldest Decks the server still serves. Decks compares it numerically
  (`0.10.0` is newer than `0.2.0`) and checks it before the contract version,
  because updating Decks is what fixes both.

Raising `contract_version` follows the rule of the Decks plan: the client
handles both versions for one release. Because server and client release
separately, the order is:

1. A Decks release learns contract `N + 1` and keeps working with `N`. Today
   `Capabilities::compatibility()` accepts only `kDecksContractVersion`
   (`src/crate/client/cratecapabilities.h`), so that release must accept both.
2. The server PR makes the breaking change, bumps `DECKS_CONTRACT_VERSION` and
   raises `DECKS_MIN_CLIENT_VERSION` to that Decks release, with this page and
   `app/tests/test_capabilities_decks.py` in the same change.
3. The next Decks release may drop contract `N`.

A server that skips step 1 locks every installed Decks out with "do not speak
the same version". Prefer a new feature and a deprecation period over a
contract bump whenever both versions of a route can be served side by side.

## Distribution and updates

- **Versions and tags.** Decks releases are tagged `decks-vX.Y.Z` in the Decks
  repository (only Diego creates them). The build takes its version from the
  latest such tag (`0.1.0`, or `0.1.0-5-g<commit>` after it); without one it is
  the product version plus the commit (`0.1.0-dev+g<commit>`). Mixxx's own tags
  in the history do not count.
- **Packages.** A `decks-vX.Y.Z` tag runs `crate-decks-release-linux.yml`, which
  builds `crate-decks-<version>-x86_64.AppImage` (built on Ubuntu 22.04) and
  `crate-decks-<version>-x86_64.deb` (Ubuntu 24.04), checks that both carry the
  tag's version, writes `SHA256SUMS-linux.txt` and attaches them to a **draft**
  GitHub release whose body is `docs/releases/<tag>.md`. Diego publishes it at
  gate G6. The `.deb` installs next to Ubuntu's `mixxx` package; CI fails if
  they share a file. The macOS DMG (ad-hoc signed, plan F9.PR2) and the Windows
  MSI (unsigned, F9.PR3) are planned and not built yet; the first release notes
  leave them as `TODO(G6)`.
- **Update check.** At start, at most once a day, Decks asks
  `https://api.github.com/repos/thecrateapp/crate-decks/releases/latest`
  (drafts and prereleases are never returned) with `User-Agent: Decks/<version>`
  and nothing else about the user. If that release's `decks-vX.Y.Z` tag is newer
  than the build, it shows a notice that links to the release page. It never
  downloads or installs anything. No network, a `404`, a rate limit or a server
  error end silently. The last check time is `[Crate],UpdateCheckLast`.
- **Turning it off.** _Preferences · Crate · This computer · Check for updates_,
  or `[Crate],UpdateCheck` set to `0` in `crate-decks.cfg`. The check does not
  run with `--smoke-test`.
- **What a release needs from the server.** Each release's notes state the
  oldest Crate it connects to; see
  [Contract at a glance](#contract-at-a-glance) for the release that brings
  each feature.

## Further reading

In the Decks repository:

- [`CRATE.md`](https://github.com/thecrateapp/crate-decks/blob/main/CRATE.md):
  relation with Mixxx, licence, build, version, CI and tests.
- [Design](https://github.com/thecrateapp/crate-decks/blob/main/docs/plans/2026-11-02-crate-decks-design.md)
  (decisions D1-D15, server changes S1-S7) and
  [implementation plan](https://github.com/thecrateapp/crate-decks/blob/main/docs/plans/2026-11-02-crate-decks-implementation-plan.md)
  (phases F0-F9 and gates), both in Spanish.
- [Release notes of 0.1.0](https://github.com/thecrateapp/crate-decks/blob/main/docs/releases/decks-v0.1.0.md).

In this repository: [Smart Mix operations](smart-mix-operations.md),
[Smart Mix design](smart-mix-design.md#8-crate-decks-consumer) and the native
authentication contract (`docs/technical/listen-native-auth-contract.md`).
