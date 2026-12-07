# iOS build and Google Cast

## Dependency strategy

Capacitor remains integrated through Swift Package Manager. Google does not
publish the Cast iOS Sender SDK through SPM; its supported integrations are
CocoaPods or a manually embedded XCFramework. Crate uses the official
`google-cast-sdk` CocoaPod pinned to 4.8.4 and commits `Podfile.lock`.

After changing iOS dependencies:

```bash
cd app/listen/ios/App
pod install
open App.xcworkspace
```

Use `App.xcworkspace`, not `App.xcodeproj`, for Cast-enabled builds. This
follows the [Google Cast iOS setup
guide](https://developers.google.com/cast/docs/ios_sender).

## Availability behavior

`CrateCastPlugin` is compiled with `canImport(GoogleCast)`. A development
project build without installed pods remains buildable, but reports
`visible=false`; Listen hides Cast instead of exposing a control that can only
fail. The CocoaPods workspace compiles the real sender and enables discovery,
session creation and playback control.

`Info.plist` declares `_googlecast._tcp` and a local-network usage description.
Cast discovery and receiver playback still require validation on a physical
iPhone and receiver; the simulator build is a compile/link regression gate,
not a substitute.

## Receiver application ID and native contract

The native sender reads `CrateCastReceiverApplicationID` from `Info.plist`.
Xcode expands it from `CRATE_CAST_RECEIVER_APP_ID`; local debug builds default
to Google's Default Media Receiver, while release automation must inject the
registered 8-character Crate receiver ID. It must match the
`VITE_CAST_RECEIVER_APP_ID` compiled into the Listen web bundle and the API
receiver configuration.

GitHub Actions reads the public `CAST_RECEIVER_APP_ID` and
`CAST_CUSTOM_RECEIVER_ENABLED` repository variables, injects them into both
the Capacitor bundle and Xcode, and fails tagged builds when custom Cast is not
enabled or still uses the Default Media Receiver ID.

The Capacitor bridge loads the complete receiver-owned queue, preserves Crate
stable item IDs in media `customData`, and exposes queue mutation, navigation,
playback-state and versioned protocol events. Disconnect leaves the receiver
running; Stop Cast stops playback and ends the receiver session. Reconnection
restores the scoped session metadata from the current queue item without
putting bearer credentials in Cast payloads.

To prove build-setting expansion locally:

```bash
xcodebuild -workspace App.xcworkspace -scheme App \
  -configuration Debug -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO \
  CRATE_CAST_RECEIVER_APP_ID=ABCD1234 build
```

## Play reporting while casting

Not yet: plays on a Cast receiver are not reported from iOS. While casting,
JS's play tracker gets no progress (the receiver plays, the local player is
paused) and, since Android's phase CR, it posts nothing for sessions opened
while a Cast session is active; it does end the local play, as interrupted,
when casting starts. On Android, `CastPlayReporter` reports the receiver's
plays natively (`docs/technical/android-auto.md`, "Plays on the default Cast
receiver"). iOS has no equivalent: it would need the device token and profile
(AA2, Android-only today), a durable play outbox and a reporter fed by
`GCKRemoteMediaClient` status in Swift, because a backgrounded iOS app that is
not playing audio is suspended and JS cannot follow the receiver. Listen web and
desktop have the same gap; there the page stays alive, so feeding JS's tracker
from the Cast playback state (with receiver item changes as rotations) is the
likely route.

## CI and versioning

`.github/workflows/build-ios.yml`:

- tests the TypeScript Cast, MediaSession, secure-store and callback contracts;
- executes an isolated Keychain set/get/list/remove contract using the same
  `CrateSecureSessionStore` compiled into the app;
- builds and syncs the local Capacitor bundle;
- installs the locked CocoaPods graph;
- builds `App.xcworkspace` for a generic iOS simulator with signing disabled;
- maps the stable `MAJOR.MINOR.PATCH` portion of a tag to
  `MARKETING_VERSION`, using the run number for `CURRENT_PROJECT_VERSION`.

Distribution archive/signing stays in the protected release environment and
must use Apple credentials stored as GitHub secrets. No Apple credential or
provisioning profile belongs in the repository.

## SideStore build (unsigned IPA)

Tagged releases also attach `crate-<tag>.ipa` and `source.json` for SideStore and
AltStore Classic, which re-sign the app on the device with the person's own Apple
ID. The `sidestore-ipa` job in `build-ios.yml` produces them.

- The archive is built with `CODE_SIGNING_ALLOWED=NO` and an empty
  `CODE_SIGN_ENTITLEMENTS`. A free personal team cannot hold Associated Domains, so
  universal links to `listen.lespedants.org` do not work in this build.
- `app/listen/scripts/sidestore-source.mjs` writes `source.json` from the built
  app's `Info.plist` and the IPA's byte size, because AltStore refuses a source
  whose bundle id, version, build or size differ from the IPA. `downloadURL` points
  at the versioned release asset, never `latest/download`. The generator lists both
  the `versions` array and the legacy flat keys.
- Release builds normally refuse the Default Media Receiver ID. The SideStore job
  passes `CRATE_ALLOW_DEFAULT_CAST_RECEIVER=YES` because the registered receivers are
  still unpublished and would only work on registered test devices; the Android APK
  ships with the default receiver for the same reason. Remove the flag when the custom
  receiver goes live.
- The job runs on pull requests that touch the workflow and uploads the IPA as an
  artifact; it attaches to the release only on `v*` tags, and passes `files:` with no
  `body` so it does not overwrite the Android job's release notes.
- `IOS_SOURCE_PUBLISHED` in `app/web/src/lib/downloads.ts` keeps the iOS section on
  `/apps` in a "next release" state. Flip it once a tag has published the IPA.

TEST_GAP: installing the IPA through SideStore needs a physical iPhone and an Apple
ID, so CI only proves that the archive builds and the source matches it. Sideload one
build by hand before announcing the channel.
