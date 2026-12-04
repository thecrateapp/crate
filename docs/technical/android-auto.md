# Android Auto media library

The Android app exposes its playback service as a Media3 `MediaLibraryService`,
so Android Auto (and other media browsers: Assistant, Wear, the system media
controls) can browse the listener's library, search it and start playback
without the WebView. This is phase AA1 of
`docs/plans/2026-11-28-android-auto-design.md`; the device token and device
profile it relies on are AA2, the server API is AA3. Voice requests, the
native refill of radios and mixes and JS adopting car queues are AA4. Native
reporting the plays of those queues is AA5. Browse artwork, containers that
open, the voice artist rule and the Desktop Head Unit notes are AA6. Native
reporting the plays of the default Cast receiver, for any queue, is CR.

## Pieces

| Class                        | Role                                                                                                                                                                                     |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CrateNativePlaybackService` | Extends `MediaLibraryService` and owns one `MediaLibrarySession` over the existing facade player. Notification, Smart Mix decks, checkpoint, network recovery and stream cache are kept. |
| `CrateLibraryCallback`       | The library callbacks: root, children, item, search, set and add media items. Session callbacks (connection, the resume-authorization gate) stay in the service and are delegated to.    |
| `DeviceLibraryRepository`    | Calls `/api/me/device/browse`, `/search` and `/queue` through `DeviceApiClient` and the device token, with an in-memory ETag cache. Blocking; runs on a two-thread executor.             |
| `VoiceSearchResolver`        | Turns a voice request into a queue request through the repository's search and browse (AA4, see "Voice requests").                                                                       |
| `CrateMixPlayer`             | Its command interceptor hands media items the library resolved to the service (`interceptSetMediaItems`, `interceptAddMediaItems`) instead of to a deck.                                 |
| `NativePlayReporter`         | Turns the service's events of `native:*` revisions into play events, with JS's rules (AA5, see "Plays of native-owned queues").                                                          |
| `NativePlayOutbox`           | The play events waiting on disk until the server takes them.                                                                                                                             |
| `NativePlayReporting`        | Wires the reporter to the outbox and the device API: flush triggers, backoff, sign-out.                                                                                                  |
| `CastPlayReporter`           | Turns the default Cast receiver's status into play events (`device_type` `cast`), for any queue revision (CR, see "Plays on the default Cast receiver").                                 |
| `CastPlayReportingHost`      | Process-wide: follows the Cast `SessionManager`, feeds the reporter, owns its outbox, and tells the service when a Cast session is connected.                                            |
| `CarArtwork`                 | The artwork URI of a browse or search item: a `CrateArtworkProvider` content URI for server artwork, else a bundled icon of its kind (AA6, see "Artwork in the car").                    |
| `CrateArtworkProvider`       | Exported, read-only `ContentProvider` that fetches item artwork with the device token and serves it to media browsers.                                                                   |
| `CarArtworkCache`            | The provider's bounded disk cache (400 files, 64 MiB, 2 MiB per image) and its memory of recent failures.                                                                                |

The manifest exports the service with the `androidx.media3.session.MediaLibraryService`,
`androidx.media3.session.MediaSessionService` and `android.media.browse.MediaBrowserService`
actions, and declares `res/xml/automotive_app_desc.xml` (`<uses name="media"/>`)
through `com.google.android.gms.car.application`. The car notification icon is the
monochrome `ic_stat_crate`.

Only known media browsers read the library: trusted controllers (system UI,
media-control permission holders), Crate itself, Android Auto
(`com.google.android.projection.gearhead`), Assistant, Wear OS and the
Automotive media center (`CrateLibraryCallback.LIBRARY_BROWSERS`). Any other app
still connects for playback control but gets no library commands. Package names
are not signature-checked yet; that is due before a Play Store release (D9).

## Browse tree

Media ids are the device API's item ids, plus a few local ones:

| Media id                     | What it is                                                                                    |
| ---------------------------- | --------------------------------------------------------------------------------------------- |
| `crate:root`                 | The browse root. Its children are the API `root` node (Home, Library, Radio): the car's tabs. |
| `crate:recent`               | The root Android Auto asks for with `EXTRA_RECENT`; one child, the current or last track.     |
| `crate:recent:current`       | That child. Playing it resumes the current queue (see below).                                 |
| `crate:sign-in`              | The only root child without a usable device profile.                                          |
| `album:<uid>`, `liked`, …    | API nodes and items, passed through unchanged.                                                |
| `<container>\|track:<uid>`   | A track listed inside `album:`, `playlist:`, `artist:` or `liked`.                            |
| `crate:play-all:<container>` | The first child of a container: plays it from the start (AA6).                                |
| `crate:shuffle:<container>`  | The second child: plays it shuffled (`shuffle: true` on the queue request).                   |

**Containers open; they do not play on tap (AA6).** The API marks albums,
playlists and artists both browsable and playable. With both flags Android Auto
plays the item on tap, so the listener could never reach its tracks. In the car
these items are browsable only (`isPlayable = playable && !browsable`), and their
children start with **Play all** and **Shuffle** (`R.string.crate_library_play_all`
and `crate_library_shuffle`, localized like every car-visible string in
`res/values-{es,fr,de,it,ca,eu}`, the locales Listen ships). Liked songs gets the
same two rows. An empty container lists neither. The two rows shift the API's
children: page `p` of size `n` asks the repository for the range starting at
`p * n - 2`. Mixes and stations have no children and stay playable only. Voice
requests still play containers directly.

The composite track id lets a tap on a track play its whole container from that
track (`POST /api/me/device/queue {node: <container>, start_item_id: track:<uid>}`).
A track found by search plays alone (`item_ids: [track:<uid>]`). Folders and the
sign-in item are refused; voice requests (an empty media id with
`RequestMetadata.searchQuery`) go through "Voice requests" below.

Content style: the root hints ask for grids of browsable items (albums, artists,
playlists) and lists of playable ones (tracks). `library` lists its folders as a list;
`home`, `radio` and `recent` show their playable mixes and stations as a grid. Search
results and mixed nodes carry the API `group` as the group title hint. The root's
children honour `EXTRAS_KEY_ROOT_CHILDREN_LIMIT` (4 by default).

## Artwork in the car (AA6)

Car hosts load item artwork from the `MediaDescription` icon URI, which must be
a local `content://` or `android.resource://` URI
([media artwork guidance](https://developer.android.com/training/cars/media/create-media-browser/media-artwork)).
The API's artwork paths (`/api/albums/by-entity/<uid>/cover?size=512`,
`/api/artists/by-entity/<uid>/photo?size=512`, `/api/albums/<id>/cover`) need the
device token, which the host cannot send. An item the host cannot load is drawn
as a warning triangle in the grid.

`CarArtwork.forItem` gives every browse and search item an artwork URI:

- **Server artwork** becomes
  `content://<applicationId>.artwork/api/albums/by-entity/<uid>/cover?size=512`.
  Only the album cover and artist photo routes the device API emits are mapped,
  by a strict pattern that also has to pass the device token's artwork allowlist
  (`NativeStreamAuthorization.deviceTokenCoversArtwork`); sizes are capped at 1024. Absolute URLs and other routes are never fetched.
- **No artwork** (an album without a cover, a mix without artwork tracks, a
  folder) and the Play all / Shuffle rows get a bundled monochrome vector icon of
  their kind (`res/drawable/ic_car_*.xml`) as an `android.resource://` URI built
  from the resource id, so the release resource shrinker keeps them.

`CrateArtworkProvider.openFile` (read mode only) maps the URI back to the API
path, asks `CarArtworkCache` for it and returns a read-only file descriptor:

- The cache fetches through `DeviceApiClient.getBinary` with the device token
  (`Accept: image/*`, no redirects, at most 2 MiB; a 401 clears the profile like
  any device request), keeps only JPEG, PNG, WebP or GIF bytes, and stores one
  file per server and path under `cacheDir/car-artwork`, named by a SHA-256 of
  both (never the token). It keeps at most 400 files and 64 MiB, dropping the
  least recently used. A missing image (404, 403, not an image, too large) is not
  asked for again for 10 minutes and a network failure for 30 seconds.
- When the cache has no image, the provider answers a neutral raster of the
  album or artist icon (`cacheDir/car-artwork-fallback`), so a missing or
  unreachable cover never shows the warning triangle.
- The provider is exported because media hosts open icon URIs without a URI
  grant (Media3 passes `artworkUri` straight through as the legacy icon URI). It
  answers only `CrateLibraryCallback.LIBRARY_BROWSERS` and Crate itself
  (`getCallingPackage`), is read-only, and the debug build has its own authority
  (`app.cratemusic.crate.debug.artwork`).

The now-playing screen keeps the session's authorized bitmap loader.

## Paging and caching

Media3 asks for `page` and `pageSize`; the API pages by cursor. The repository
always fetches API pages of 100 items and follows `next_cursor` until it holds the
requested slice, so cache keys never depend on the browser's page size. A browser
that does not page (legacy clients ask for page 0 with an unbounded size) gets at
most 500 children of a node.

Each API page is cached in memory per profile with its `ETag`: within 30 s it is
served without a request; later, a conditional GET answering 304 keeps the copy. A
network failure or 5xx serves the last copy when there is one, otherwise the car
shows "Crate cannot reach your server right now". A profile change (sign-in, server
switch, sign-out on the phone) clears the cache and calls `notifyChildrenChanged`
on the root, so a connected car reloads.

## Signed out, revoked token, old server

The root shows one browsable, non-playable item, **Open Crate on your phone to
sign in** (`R.string.crate_library_sign_in`), when:

- there is no device profile or it has expired: no request is made at all;
- the server answers 401: `DeviceApiClient` clears the profile, so later browses
  are local again;
- the server answers 403, or 404 on the route itself (a server older than AA3).
  An old server is remembered for 10 minutes per profile, so a car that keeps
  browsing does not keep asking it.

Opening that item answers `ERROR_SESSION_AUTHENTICATION_EXPIRED` with the same
message. Nothing retries on its own.

## Devices in Settings (D6)

Listen Settings > Connections opens with one **Devices** section
(`components/settings/DevicesSection.tsx`). It replaced the Crate Connect
devices list, and the player's output menu links to it (**Manage devices**).

- **One row per physical device.** The section reads `GET /api/me/devices`
  (Crate Connect) and `GET /api/auth/device-tokens` (device tokens) and joins
  them on the client (`devices-model.ts`). A phone mints its token under its
  Connect id written in the token alphabet: `listen:<uuid>` becomes
  `listen-<uuid>` (`nativeDeviceIdForListenDevice`). When the Connect id does
  not fit `^[A-Za-z0-9_-]{8,128}$` (only when localStorage failed), the phone
  keeps its random per-install id and gets a row of its own.
- **Badges.** _This device_, _Connect active_ / _Crate Connect_, and _Android
  Auto and Cast_ for a device with a token. Devices with only a token, or only
  Connect, still appear; an idle Connect-only device drops out after five
  minutes, as before. With Crate Connect release-gated off, the section stays
  (it is always the unruled first section of Connections) and lists only
  devices with Android Auto and Cast access, without the Connect toggle. A server
  without device tokens (404/405) lists Connect devices only.
- **Revoke** (another device), behind a confirmation: deletes its Connect
  registration and every token with its device id (a 404 counts as done).
  If the app is still signed in there, it mints a new token the next time it
  opens; signing the device out completely means ending its session.
- **Reset access keys** (this device): revokes this phone's tokens and calls
  `reprovisionNativeDeviceProfile`, which clears the native profile and mints a
  fresh token for the live session. The Connect registration stays, because the
  running app owns it. A browser without tokens cannot reset anything.
- **Migration.** A profile minted before D6 under the random id moves on the
  next sync: JS mints a token under the Connect id, swaps the native profile,
  and only then revokes the old token with the session. A failed revocation is
  kept in `crate-native-device-pending-revocations` and retried on every sync;
  the old token also dies with its session.

No backend change was needed: both lists and both revocations already existed.

## Playing from the car

1. Android Auto calls `setMediaItems` (or the legacy `playFromMediaId`) with a
   media id. `CrateLibraryCallback.onSetMediaItems` turns it into a queue request
   and resolves it on the executor through `POST /api/me/device/queue`, with the
   delivery from the device profile (`auto` becomes `original` on unmetered
   networks and `balanced` on metered ones).
2. The resolved tracks get absolute stream and artwork URLs on the profile's
   server and no per-track authorization: `NativeStreamAuthorization` puts the
   device token on every request to that origin, so playback needs no JS.
3. The media items handed back to the session carry a token in their metadata
   extras. When the session calls `setMediaItems` on the facade player, the
   interceptor takes the resolution by that token and the service loads it with
   `startLibraryQueue`, the same `setQueue` path JS uses, under a new revision
   `native:<uuid>`. The decks never see these items directly; items from other
   controllers (with their own URIs) still pass through unchanged.
4. `addMediaItems` starts a queue when there is none and appends to a
   native-owned queue; it leaves a queue JS loaded alone.

Starting an artist station (`station:artist:<uid>`) resolves the first 50
tracks with the seeded artist radio (`generate_artist_radio`). In production it
took 5.3 s, 5.1 s of it in one query: `get_multi_seed_bliss_candidates` ranked
every analysed track for each of the five seed tracks with `ROW_NUMBER()` over
the whole join. Since AA6 each seed is one `LATERAL ... ORDER BY
bliss_embedding <=> seed LIMIT n` scan on the cosine HNSW index, with
`hnsw.iterative_scan = strict_order` so the playable filters cannot leave a
seed short. On a synthetic library of production size (138K tracks, 20-dim
embeddings) the query went from 1215 ms to 20 ms, with 0.98 recall against the
exact ranking. The native refill of the station (`POST /api/playback/continuation`)
uses the same generator and gets the same speed-up. JS starts an artist radio
through `POST /api/radio/start` (the shaped radio engine, 0.6 to 1.4 s in
production), which this change does not touch.

A car-started queue is published to the Cast queue refill like any other
(`NativeCastQueueSource`, from `persistCheckpoint`): its tracks carry entity
uids and absolute stream URLs, so casting it to the default receiver works. Its
absolute artwork URLs get device-token `artwork` tickets in the same way, so
refilled receiver items show their covers (see "Android Cast on the Default
Media Receiver (CQ)" in `07-auth-users-social-and-sessions.md`).

## Continuing car queues (AA4)

Native drives the continuation of the queues it starts itself (revision
`native:*`), whether the app is in the foreground or not, because JS has no
continuation context for them, even after adopting one:

- **Smart Mix plans** for every native-owned queue go through
  `POST /api/playback/transition-plans` with the device token
  (`NativeContinuationClient.Config.forDevice`). The Smart Mix modes
  (beatmatch, bass handoff, planner, crossfade length) come from the last
  configuration JS sent; without one they stay off.
- **Radios and mixes refill** through `POST /api/playback/continuation` with
  the device token, ten tracks at a time when three or fewer are left, like JS
  radios in the background. Continuation tracks now carry their album cover
  path (`artwork`), so refilled tracks show artwork in the car.

The backend part reuses the continuation-token machinery instead of a parallel
one. `POST /api/me/device/queue`, called with a native device token, records the
`seeded_radio` descriptor of the radio or mix it resolved on that token's own
`user_access_tokens` row (the `continuation_descriptor` column JS continuation
tokens use, migration 116). `/api/playback/continuation` accepts the device token
(`_require_continuation_access`) and reads the descriptor from its row
(`get_continuation_descriptor` covers both token types). One descriptor per
device: the latest radio or mix wins; explicit track lists (a resume rebuild)
leave it in place. Sessions still get the descriptor in the response only, and a
session can still not call the continuation itself. No migration; it is one
`UPDATE` of the caller's own row per radio start.

While a native-owned queue plays, `setContinuation` from JS is ignored (JS's
continuation token would refill it from JS's descriptor) and JS mints no
continuation token for it. A refused request (a revoked device token, or a server
older than AA4, which answers 403) stops that kind of request for the queue, with
no `continuationAuthorizationRequired` to JS. The checkpoint records that the
queue refills (`deviceRefill`), so a radio rebuilt after process death keeps
refilling. Once JS loads a queue of its own, its revision and its configuration
apply again.

## Voice requests (AA4)

"Hey Google, play Radiohead on Crate" reaches the session as `setMediaItems` (or
the legacy `playFromSearch`) with one item whose media id is empty and whose
`RequestMetadata.searchQuery` holds the query; the extras may carry a media focus
(`android.intent.extra.focus`) and the title, album or artist Assistant parsed.
`VoiceSearchResolver` turns it into a queue request on the library executor:

1. **An empty query** ("play music on Crate") plays the first playable item of
   Home (a mix, a station, a recent album), else of Recently played, else Liked.
2. **Otherwise** `/api/me/device/search` runs on the query, or on the structured
   title, album or artist when the request has a focus. The best match plays:
   - a focus (song, album, artist) asks for that kind first;
   - without a song or album focus, an artist whose name is exactly the query
     (case, accents and punctuation ignored) beats a track or album with that
     title, unless the request names another artist: "pon Pendulum" is the
     artist's radio, not the track "Pendulum" (AA6);
   - an item whose title is the query (case, accents and punctuation ignored)
     beats partial matches, by the artist the request names when it names one;
   - else the first track, else the first album, else the first artist.
3. **What plays**: a track alone; an album from its first track; an artist their
   radio, `station:artist:<uid>` (new in AA4: the queue endpoint resolves the
   artist's uid to its library id), which refills like any car radio. On a
   server older than AA4 the station answers 404 and the artist's top tracks play
   instead.

Failures fail the request and send the controller a non-fatal
`MediaSession.sendError`, which the car shows: no or expired device profile, 401
or 403 give "Open Crate on your phone to sign in"; a network failure or 5xx gives
"Crate cannot reach your server right now"; no match gives "Crate found nothing to
play for that" (`R.string.crate_library_no_results`). Signed out, no request is
made at all.

Assistant on the phone (not in the car) sends `MEDIA_PLAY_FROM_SEARCH` to
`MainActivity`, which declares the intent filter (the Android Auto voice-support
declaration) and forwards the query and extras to the service over its local
binder (`playFromSearch`). The service resolves it the same way and starts a
native-owned queue, which the opening WebView adopts.

## Resuming

The `crate:recent` root lists the current track of the live or restored queue,
so Android Auto can offer to resume:

- a live queue resumes in place: the play request keeps the queue and the
  following `play` continues it;
- a restored checkpoint (process death; no stream URLs) is rebuilt through the
  device API from the entity uids the checkpoint now keeps per track: up to 500
  tracks around the current one, starting there at the saved position, as a new
  native-owned queue. This works for queues JS loaded too, so the car never needs
  the phone to re-authorize;
- without a device profile or entity uids, the existing path applies:
  `resumeAuthorizationRequired` and opening Crate.

A restored native-owned checkpoint never asks JS to re-supply it (JS never knew
that queue): a play, skip or seek from the notification rebuilds it through the
device API instead.

## Keeping JS consistent

JS loaded none of the `native:*` queues, so it must not overwrite them:

- every native event and the checkpoint carry the `native:*` revision. A WebView
  that loaded another queue treats those events as stale (`isCurrentQueueRevision`).
- on a cold start, `use-restore-on-mount` adopts the persisted revision and reads
  native's state. When native holds a different queue whose revision starts with
  `native:` (`androidNativeEngine.getNativeOwnedQueue()`), it leaves that queue
  playing instead of pushing the persisted one, and adopts it (below).
- a persisted queue without a native revision (sessions from before revisions
  were recorded) is still pushed synchronously, as before.

### JS adopts car queues (AA4)

When the app opens while a native-owned queue plays, the app's queue becomes the
car's queue (`useNativeOwnedQueueAdoption`):

- **When**: on a cold start (with or without a persisted queue), on app resume
  and visibility (the event bridge's adopt-then-reconcile), and live when native
  reports a `native:*` revision JS has not adopted (a car or voice request while
  the app is open), through `nativeQueueNeedsAdoption` on `stateChanged` and
  `trackChanged`.
- **How**: `CrateNativePlayback.getQueue` returns native's snapshot plus, for a
  native-owned queue only, its tracks' metadata (id, entity uid, title, artist,
  album, artwork, duration; no stream URLs or authorization) and the appended-log
  sequence. JS builds `Track` objects (artwork as API paths), adopts the revision
  (`androidNativeEngine.adoptNativeOwnedQueue`: its events become current, nothing
  JS planned or configured for its previous queue carries over), clears the play
  source and shuffle, and commits the queue and native's cursor. Persistence then
  stores the car's queue under its `native:*` revision, so the stored queue is no
  longer authoritative.
- **It yields** when the listener started something else while native answered,
  a queue is being prepared, or a Jam locks the queue. One adoption runs at a
  time; an already adopted queue is left to the appended-track sync.
- **Afterwards**: native keeps the queue's continuation. Tracks native refills
  join the app's queue through the existing appended-track adoption, which skips
  its radio-session check for native-owned revisions; a refill past the app's
  queue length triggers that sync live. Next, previous, seek, reorder, insert and
  remove address the adopted revision as usual. Playing something else loads a JS
  queue with a JS revision, and JS's continuation applies again.

Native reports the plays of an adopted queue, as of any native-owned one; JS's
play tracker skips them (see "Plays of native-owned queues"). Adopting first ends
the play JS was counting for its own queue, while JS's revision is still
current, so JS reports that one.

## Plays of native-owned queues (AA5)

Decision D4: whoever owns the queue revision reports its plays. Native reports
the queues it owns (`native:*`: started from the car, a voice request, a resume
rebuilt through the device API), whether the WebView runs, is frozen, adopted
the queue or is dead. JS reports the queues it loads.

### NativePlayReporter

The service hands every event it emits to JS (`emit`) to the reporter as well,
so native follows exactly what JS's tracker followed (`use-play-event-tracker.ts`
through `use-native-playback-reconciliation.ts`), with the same rules:

- **Listened time** grows by each forward position step of at most 5 s
  (`positionChanged`, `stateChanged`; checkpoints: their 5 s interval plus 1.5 s),
  only while playing. A seek (`DISCONTINUITY_REASON_SEEK`) moves the cursor
  without counting, like JS's `markSeekPosition`.
- **A play starts** on `trackChanged`, or on the first playing event of a track
  without one (a move only a state read reported), with the track's metadata
  from the queue and the player's duration once known (else the queue's).
- **A play ends**: an automatic advance, a repeat, or a move to the next index
  (or the wrap with repeat all) completes it; any other move skips it
  (`nativeTransitionFlushReason`); `queueEnded` completes it; another revision
  (JS loaded a queue, a new car request) or the service going away interrupts it.
  A Next or queue jump the listener asked for (the car, the notification, the
  app through the plugin) skips it even onto the next index, as JS's own Next
  does: the request marks the transition that follows within 5 s, unless that
  transition is automatic. Without a request, a move to the next index (a Smart
  Mix handoff) completes it.
- **Kept**: a play of at least 2 s, or a completed one of any length. Completion
  ratio is listened time over the duration, capped at 1, or null without one.

The payload is the one JS posts to `POST /api/me/play-events`: a fresh
`client_event_id` (UUID), `track_entity_uid` (the server resolves the library
id, global uid and path), title, artist, album, `started_at`/`ended_at` in
`Date.toISOString()` form, `played_seconds`, `track_duration_seconds`,
`completion_ratio`, `was_skipped`, `was_completed`, `context_artist`,
`context_album`, and null play source, playlist context and playback session
(a car queue has no Listen play source; JS adopts it with none). `device_type`
is `car` when a car controller (Android Auto `com.google.android.projection.gearhead`,
the Automotive media center, the car's Assistant) was connected to the session
during the play, otherwise `android`, which is what JS reports on Android;
`app_platform` is `listen-android`, also JS's value. A phone play reads the same
server-side whoever reported it, and car plays are told apart.

The play under way is saved (`native_open_play.json`) when it starts and with
every checkpoint. If the process dies, the next service start reports it as
interrupted, with what its last checkpoint counted and that checkpoint's time as
`ended_at`; at most one checkpoint interval is lost.

### Durable outbox

`NativePlayOutbox` (`native_play_outbox.json`, rewritten through a temp file
and a rename) holds each finished play with the server id of the profile it was
played under, at most 500, oldest dropped first. Sending runs on a single
background thread with the device token (`DeviceApiClient`):

- **2xx**: removed. The server deduplicates on `client_event_id` (a unique index
  on `(user_id, client_event_id)`, checked before the insert), so resending an
  event whose answer was lost records it once.
- **Network error, 5xx, 408, 429**: retried after 30 s, doubling to at most
  30 minutes per entry. Entries never expire on retries alone: a long offline
  drive keeps its plays (bounded by the 500 entries).
- **Other 4xx, 403 included**: dropped and logged (`CrateNativePlays`).
- **No usable profile, or a 401** (the client clears the profile): nothing is
  touched; the plays wait for the profile JS mints next.
- Only entries of the current profile's server are sent.

The outbox is sent on service start, right after each play, when the default
network becomes available, when JS writes a device profile, and when an entry's
backoff ends. JS clearing the profile (`clearProfile`: logout, server switch,
Reset access keys) drops pending plays and the open one, as JS's `clearQueue`
does on logout and account switch.

### JS skips native-owned plays

- `usePlayEventTracker` takes `isPlayReportedNatively` (the Android native
  player holds a `native:*` revision) and posts nothing while it is true. It is
  decided when a play ends: a car play JS flushes right before it loads a queue
  of its own is native's (native reports it as interrupted), and the first track
  of the queue JS starts (its session opens before the native load assigns the
  JS revision) is JS's.
- Durable native events of `native:*` revisions that JS replays after a process
  death are ignored (`applyReplayedNativeEvent`); the state read that follows
  places the queue.
- Once JS replaces the queue, its revision is JS's again and JS reports as before.

## Plays on the default Cast receiver (CR)

Casting breaks D4: JS gets no progress while a Cast session is active and the
local player is paused, so neither queue owner can report what the receiver
plays. The rule for Cast:

> While a Cast session is connected, native reports every play the receiver
> makes of Crate's window, whatever the queue revision (`js:*` or `native:*`).
> JS's tracker and `NativePlayReporter` report nothing in that time, and each
> ends its local play, as interrupted, when the session starts. When the
> session ends, ownership returns to the queue's owner (D4).

Only receiver items carrying Crate's window custom data (`crateWindow`: track
id, queue index, revision and, now, the track's `entityUid`) are reported:
those the window path (`loadQueueWindow`) and the refill (CQ) load. A custom
receiver's items (`crateCast`) and foreign media are not (see "Not yet").

### CastPlayReporter

`CastPlayReportingHost` (process-wide, like `CastQueueRefillHost`, so it keeps
going with the WebView frozen) registers a `RemoteMediaClient` callback and a
one-second progress listener on the connected session and hands each status
read to `CastPlayReporter` as a sample: receiver session id, current item id,
the window track (the service queue's copy while the item's revision is the
queue's, else the item's own metadata and `entityUid`), player state, idle
reason, approximate position and duration. The rules follow JS's tracker and
AA5, adapted to a player this process does not drive and may hear from only
now and then (the phone sleeps while the TV plays):

- **Listened time** grows by each forward step of the receiver's position that
  is no longer than the wall time since the previous sample plus 1.5 s; a
  longer step is a seek and does not count. A paused or buffering receiver
  does not move its position, so it adds nothing.
- **When the receiver moves on** between two samples, the old item is credited
  the time it kept playing until the move, at most to its end. The move
  happened when the new item, playing from its start, says it began
  (`now - position`), and the new play starts then.
- **A play ends**: reaching its end (within 3 s) or the receiver's `FINISHED`
  idle reason completes it; a move to another item before that skips it (the
  TV remote, the Cast notification, another sender; a Next, previous, jump or
  reload from the app marks the move that follows within 10 s as a skip); the
  receiver going idle (stopped, replaced by another load, an error), a foreign
  item, or the session ending interrupts it. Repeat one (the same item back
  near its start after its end) completes the loop and opens another.
- **Kept**: a play of at least 2 s, or a completed one; completion ratio capped
  at 1. The payload is AA5's (`NativePlayReporter.buildPlayEvent`) with
  `device_type` `cast` and `app_platform` `listen-android`, no play source and
  no playback session.

`cast` needs no server change: `device_type` is free text on
`POST /api/me/play-events` and in `user_play_events`, and Listen shows unknown
device types humanized ("Cast"), as it shows `car`.

### Handoffs

- **Casting starts mid-track.** `CastPlayReportingHost` marks the session
  connected; the service's `NativePlayReporter.setRemotePlayback(true)` ends a
  `native:*` play as interrupted and opens none while the session lasts. JS's
  tracker (`syncCastPlayback`, on `onCastSessionChanged` and before every step)
  posts a JS play as interrupted. The receiver's first item opens a cast play at
  the position the cast started from, with nothing listened yet, so no second
  counts twice.
- **The receiver advances on its own, or is skipped** (phone, notification, TV
  remote): one cast play ends (completed or skipped), the next starts. JS's
  sessions while casting are flagged and never posted, whatever JS calls.
- **Idle or finished.** `FINISHED` completes the play; idle samples open none.
- **Casting stops mid-track.** The session's end interrupts the cast play. JS
  drops its cast-flagged session; the local player resuming opens a fresh play
  from where it resumes (JS's for `js:*`, the service's for `native:*`), so the
  track can show as two plays (cast, then phone) whose seconds do not overlap.
- **Connection loss.** A suspended session keeps the play open. If it resumes
  on the same item, the play goes on and is credited what the receiver played
  meanwhile (the position-versus-wall-time rule); if it ends, the play ends
  where the connection was lost. If the item changed meanwhile, the play is
  interrupted (how it ended is unknown).
- **Process death while casting.** The open play (`cast_open_play.json`) is
  saved when it starts, on each move and every 5 s. The next start (the Cast
  plugin loading) keeps it suspended for up to 30 s: if the resumed session
  still plays that item it is adopted and goes on; another session, a failed
  resume or the grace period ending reports it as interrupted.

Finished plays go to their own `NativePlayOutbox` (`cast_play_outbox.json`)
through the same `NativePlayReporting` wiring as AA5: device token, backoff,
dedup by `client_event_id`, sent on start, after each play, on network return
and on a new profile; signing out drops them.

## Testing with the Desktop Head Unit

Unit tests: `DeviceLibraryRepositoryTest` (paging, ETags, 401/403/404, queue
requests), `CrateLibraryCallbackTest` (root, children, search, play requests,
signed-out root, resume), `NativeLibraryServiceTest` (the session type and a car
request loading a native-owned queue through the facade player),
`NativeLibraryQueueTest`, `AndroidAutoManifestTest`, and in Listen
`use-restore-on-mount.test.ts` and `android-native-engine.test.ts`. AA4 adds
`VoiceSearchResolverTest` (resolution order, focus, exact matches, Home
fallback, failures), voice cases in `CrateLibraryCallbackTest`, the device-token
refill, ignored JS configuration and `getQueue` in `NativeLibraryServiceTest`,
`NativeContinuationClientTest` (device configuration, artwork),
`PlaybackCheckpointStoreTest` (`deviceRefill`), and in Listen
`use-native-owned-queue-adoption.test.ts`, the bridge's
`nativeQueueNeedsAdoption` and the appended-track sync of adopted queues. On the
server, `test_device_library_api.py` covers the descriptor recorded on the
device token, its continuation with that token, and `station:artist:<uid>`.
AA5 adds `NativePlayReporterTest` (payload, thresholds, transitions, car versus
phone, a replaced queue, process-death recovery), `NativePlayOutboxTest`
(persistence, backoff, drops, waiting without a profile, bounds),
`NativePlayReportingTest` (offline then reconnect, restart, sign-out),
the event wiring in `NativeLibraryServiceTest`, and in Listen the skip in
`use-play-event-tracker.test.ts`, the ignored replays in
`use-native-playback-play-sessions.test.tsx` and the adoption flush in
`use-native-owned-queue-adoption.test.ts`; on the server,
`test_native_device_tokens.py` checks that a retried device play is recorded once.
CR adds `CastPlayReporterTest` (auto-advance, skips, sleep gaps and seeks,
pauses, finished, stop and app reload, repeat one, connection loss, session end,
process-death adoption and expiry, foreign items), `CastPlayReportingHostTest`
(window track resolution, receiver state mapping), the Cast handoff in
`NativePlayReporterTest` and `NativePlayReportingTest`, `entityUid` in
`CastQueueRefillTest`, and in Listen the Cast cases of
`use-play-event-tracker.test.ts` and `use-player-playback-observability.test.ts`.
AA6 adds `CrateArtworkProviderTest` (URI mapping and refused paths, allowed
callers, the neutral fallback, the cache's single fetch, per-server copies,
failure memory, image sniffing and LRU bound, bounded binary reads and the
token on artwork requests), container and artwork cases in
`CrateLibraryCallbackTest` (browsable-only containers, Play all and Shuffle rows
and their paging, their queue requests, provider and icon URIs), the provider
in `AndroidAutoManifestTest`, the artist rule in `VoiceSearchResolverTest`, the
derived debug OAuth scheme in Listen's `capacitor.test.ts`, and on the server
`test_bliss_multi_seed_ann.py` (the per-seed HNSW query and its settings).

On a device, with the Desktop Head Unit (DHU):

1. Install the DHU on the development machine: Android Studio SDK Manager, SDK
   Tools, "Android Auto Desktop Head Unit Emulator" (or
   `sdkmanager "extras;google;auto"`). It lands in
   `$ANDROID_HOME/extras/google/auto/`.
2. On the test phone open Android Auto's settings, tap the version ten times to
   enable developer mode, enable **Unknown sources** (the APK is not from the
   Play Store, D1) and choose **Start head unit server** from the overflow menu.
3. Connect the phone over USB, then run `adb forward tcp:5277 tcp:5277` and
   start the DHU with its stdin kept open:
   `tail -f /dev/null | $ANDROID_HOME/extras/google/auto/desktop-head-unit`.
   The DHU reads commands from stdin and exits right after connecting when stdin
   is closed (a background job, an IDE run configuration, a script).
4. Build and install a debug build (`Crate DBG`, application id
   `app.cratemusic.crate.debug`): from `app/listen`, `npm run build:cap:debug`
   (it sets `VITE_CRATE_OAUTH_SCHEME=cratemusic-dbg` and syncs), then
   `./gradlew installDebug` from `app/listen/android`; `make cap-android` and
   `make cap-android-artifacts` set the same scheme. Sign in on the phone, so JS
   writes the device profile. The debug app registers only `cratemusic-dbg://`
   for the OAuth callback; since AA6 the Listen bundle also derives that scheme
   from the installed app id (`App.getInfo()`), so a debug APK synced from a
   release-mode bundle no longer sends the Google sign-in to the release app.
   If sign-in still opens the release app, the APK predates AA6: rebuild it.

Xiaomi / HyperOS phones:

- `adb install` needs the **Install via USB** confirmation on the phone (and
  that developer option enabled, which asks for a Mi account and a SIM); an
  unanswered prompt fails the install after a few seconds.
- Airplane mode keeps Wi-Fi on. For offline tests turn the radios off from adb
  and back on afterwards: `adb shell svc wifi disable` and
  `adb shell svc data disable` (`enable` to restore).

AA1 gate on the DHU:

- **Signed-in root**: Crate appears in the media apps; its tabs are Home,
  Library and Radio. Albums and artists show as grids, album tracks as a list.
- **Play**: open an album and tap its third track; the queue starts there and the
  phone's notification shows the same track. Turn the phone screen off and skip:
  playback continues with the WebView frozen.
- **Search**: the search icon finds artists, albums and tracks in groups.
- **Signed-out root**: sign out on the phone (or clear the device profile); the
  root shows "Open Crate on your phone to sign in" and logcat
  (`adb logcat -s CrateLibrary CrateNativePlayback`) shows no repeated requests.
- **Resume**: play from the car, `adb shell am kill` the app process while
  paused, reconnect the DHU and press play: the queue is rebuilt at the saved
  track and position.
- **App open**: with car playback running, open Crate on the phone: the car's
  queue keeps playing.

AA4 gate on the DHU:

- **Voice**: press the DHU's microphone and say "play", then a track title, an
  album, an artist, and "on Crate"; then "play music on Crate". A track plays
  alone, an album from its start, an artist's radio, something from Home. A
  query that matches nothing shows "Crate found nothing to play for that". For
  the phone path, run
  `adb shell am start -a android.media.action.MEDIA_PLAY_FROM_SEARCH --es query "Album title"`.
- **Radio refill**: start an artist radio from the car, skip to within three
  tracks of the end with the phone screen off and with the app open in the
  foreground: ten more tracks appear (logcat `CrateSmartMixQoE` lines
  `continuation appended=`), with artwork on the car's now-playing screen. Kill
  the process while it plays, resume from the car: the rebuilt queue still
  refills.
- **Adoption**: with a car queue playing, open Crate on the phone: the queue view
  shows the car's tracks at the car's track, and refilled tracks join it. Skip,
  reorder and remove a track in the app: the car follows. Play an album from the
  app: the car shows the app's queue.

AA5 gate on the DHU (watch `adb logcat -s CrateNativePlays`):

- **Once**: play an album from the car for three tracks: let one finish, skip one
  after 30 s, skip one after a second. History shows two plays with device
  "car" (the second skipped) and none for the last; Stats count them once. Open
  Crate on the phone mid-track (adoption), finish the track: still one play.
- **Phone**: start a voice request from the phone's Assistant without the DHU:
  its plays show device "android", like the app's.
- **JS again**: play an album from the app: its plays are reported by JS, once.
- **Offline**: with a car queue playing, turn on airplane mode after the stream
  is cached (or play downloaded tracks once AA6 lands) and let two tracks end;
  `adb shell run-as app.cratemusic.crate.debug cat files/native_play_outbox.json`
  lists them. Turn the network back on: they are posted within seconds and the
  file empties.
- **Process death**: mid-track, `adb shell am kill` the process; start playback
  again from the car: the interrupted play appears once, with the seconds up to
  the last checkpoint.

AA6 gate on the DHU (watch `adb logcat -s CrateLibrary CrateArtwork`):

- **Artwork**: Home, Library > Albums, Artists, Playlists and search results show
  covers and artist photos; mixes and items without artwork show a neutral icon,
  never the warning triangle. Turn the network off (Xiaomi: `svc wifi disable`,
  `svc data disable`) and open an album not seen before: its cover is the
  neutral album icon, and the cover appears after the network is back and the
  host reloads. No `CrateArtwork` "refused" line appears for
  `com.google.android.projection.gearhead`.
- **Containers open**: tap an album in Home or Library: the track list opens
  with **Play all** and **Shuffle** first (in Spanish with the phone in
  Spanish). Play all starts at the first track; Shuffle starts a shuffled queue;
  tapping the fourth row plays the album from that track. The same for a
  playlist, an artist (top tracks) and Liked songs. A mix or a station still
  plays on tap.
- **Voice**: say "play Pendulum on Crate" (or "pon Pendulum en Crate") with an
  artist named Pendulum and a track titled Pendulum in the library: the artist's
  radio plays. "Play the song Pendulum" plays the track, "play the album
  Pendulum" the album.
- **Station start**: start an artist station from Radio or by voice: the first
  track starts within about a second, and the server log has no slow-request
  line for `POST /api/me/device/queue`.
- **Debug sign-in**: install a debug APK synced from `npm run build:cap` (no
  debug scheme) and sign in with Google: the debug app receives the callback.

`adb shell dumpsys media_session` lists the session and its controllers.

## Not yet (later phases)

- Cast plays carry no play source (album, playlist, radio) or playback
  session, like car queues.
- Plays on a custom Cast receiver (`crateCast` items, once a receiver is
  registered) are reported by nobody yet: the receiver does not post them and
  `CastPlayReporter` only follows Crate's default-receiver window. Neither are
  receiver plays after a disconnect that leaves the receiver running.
- iOS and Listen web/desktop do not report Cast plays: JS gets no progress while
  casting there either and has no native reporter. Since CR, JS's tracker at
  least ends the local play cleanly when casting starts (see
  `docs/technical/ios-release-and-cast.md`).
- Car queues report no play source (album, playlist, radio) yet.
- A track found by voice plays alone; there is no track radio in the device API.
- Folder and group titles from the API ("Home", "Mixes", "Top tracks") are
  English; only the strings the app owns are localized.
- `CrateArtworkProvider` checks the caller's package name, not its signature,
  like the library browsers themselves (D9, before a Play Store release).
- The Downloads node built from the offline index.
