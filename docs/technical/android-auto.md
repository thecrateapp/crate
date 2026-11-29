# Android Auto media library

The Android app exposes its playback service as a Media3 `MediaLibraryService`,
so Android Auto (and other media browsers: Assistant, Wear, the system media
controls) can browse the listener's library, search it and start playback
without the WebView. This is phase AA1 of
`docs/plans/2026-11-28-android-auto-design.md`; the device token and device
profile it relies on are AA2, the server API is AA3.

## Pieces

| Class                        | Role                                                                                                                                                                                     |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CrateNativePlaybackService` | Extends `MediaLibraryService` and owns one `MediaLibrarySession` over the existing facade player. Notification, Smart Mix decks, checkpoint, network recovery and stream cache are kept. |
| `CrateLibraryCallback`       | The library callbacks: root, children, item, search, set and add media items. Session callbacks (connection, the resume-authorization gate) stay in the service and are delegated to.    |
| `DeviceLibraryRepository`    | Calls `/api/me/device/browse`, `/search` and `/queue` through `DeviceApiClient` and the device token, with an in-memory ETag cache. Blocking; runs on a two-thread executor.             |
| `CrateMixPlayer`             | Its command interceptor hands media items the library resolved to the service (`interceptSetMediaItems`, `interceptAddMediaItems`) instead of to a deck.                                 |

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

| Media id                   | What it is                                                                                    |
| -------------------------- | --------------------------------------------------------------------------------------------- |
| `crate:root`               | The browse root. Its children are the API `root` node (Home, Library, Radio): the car's tabs. |
| `crate:recent`             | The root Android Auto asks for with `EXTRA_RECENT`; one child, the current or last track.     |
| `crate:recent:current`     | That child. Playing it resumes the current queue (see below).                                 |
| `crate:sign-in`            | The only root child without a usable device profile.                                          |
| `album:<uid>`, `liked`, …  | API nodes and items, passed through unchanged.                                                |
| `<container>\|track:<uid>` | A track listed inside `album:`, `playlist:`, `artist:` or `liked`.                            |

The composite track id lets a tap on a track play its whole container from that
track (`POST /api/me/device/queue {node: <container>, start_item_id: track:<uid>}`).
A track found by search plays alone (`item_ids: [track:<uid>]`). Folders, the sign-in
item and voice requests (`RequestMetadata.searchQuery`, phase AA4) are refused.

Content style: the root hints ask for grids of browsable items (albums, artists,
playlists) and lists of playable ones (tracks). `library` lists its folders as a list;
`home`, `radio` and `recent` show their playable mixes and stations as a grid. Search
results and mixed nodes carry the API `group` as the group title hint. The root's
children honour `EXTRAS_KEY_ROOT_CHILDREN_LIMIT` (4 by default).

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

A car-started queue is published to the Cast queue refill like any other
(`NativeCastQueueSource`, from `persistCheckpoint`): its tracks carry entity
uids and absolute stream URLs, so casting it to the default receiver works. Its
absolute artwork URLs get device-token `artwork` tickets in the same way, so
refilled receiver items show their covers (see "Android Cast on the Default
Media Receiver (CQ)" in `07-auth-users-social-and-sessions.md`).

Radios and mixes play the 50 tracks the queue endpoint returns. Their
continuation descriptor is kept on the resolution but not yet used for a native
refill (AA4).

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
  playing instead of pushing the persisted one. The listener sees the car's music
  continue; the app's own queue view stays on its persisted queue until JS can
  adopt native-owned queues (AA4).
- a persisted queue without a native revision (sessions from before revisions
  were recorded) is still pushed synchronously, as before.

Plays of native-owned queues are not reported yet (AA5).

## Testing with the Desktop Head Unit

Unit tests: `DeviceLibraryRepositoryTest` (paging, ETags, 401/403/404, queue
requests), `CrateLibraryCallbackTest` (root, children, search, play requests,
signed-out root, resume), `NativeLibraryServiceTest` (the session type and a car
request loading a native-owned queue through the facade player),
`NativeLibraryQueueTest`, `AndroidAutoManifestTest`, and in Listen
`use-restore-on-mount.test.ts` and `android-native-engine.test.ts`.

On a device, with the Desktop Head Unit (DHU):

1. Install the DHU on the development machine: Android Studio SDK Manager, SDK
   Tools, "Android Auto Desktop Head Unit Emulator" (or
   `sdkmanager "extras;google;auto"`). It lands in
   `$ANDROID_HOME/extras/google/auto/`.
2. On the test phone open Android Auto's settings, tap the version ten times to
   enable developer mode, enable **Unknown sources** (the APK is not from the
   Play Store, D1) and choose **Start head unit server** from the overflow menu.
3. Connect the phone over USB, then run `adb forward tcp:5277 tcp:5277` and
   `$ANDROID_HOME/extras/google/auto/desktop-head-unit`.
4. Install a debug build (`Crate DBG`) and sign in on the phone, so JS writes the
   device profile.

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

`adb shell dumpsys media_session` lists the session and its controllers.

## Not yet (later phases)

- Voice search and play (`onSetMediaItems` with a search query): AA4.
- JS adoption of native-owned queues and native refill of radios and mixes: AA4.
- Play reporting of native-owned queues: AA5.
- Artwork in browse lists: the API returns canonical artwork paths that need the
  device token, which car hosts cannot send. Browse items carry no artwork yet;
  the now-playing screen has it through the session's authorized bitmap loader.
  A token-authorized `ContentProvider` for browse artwork is AA6.
- The Downloads node built from the offline index: AA6.
