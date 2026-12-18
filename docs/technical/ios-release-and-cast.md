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

`CrateCastPlugin` importa `GoogleCast` sin condiciones: la app solo compila
desde `App.xcworkspace` con los pods instalados, y `App.xcodeproj` a solas no
enlaza. `getCapabilities` responde siempre `visible=true` y `available=true`;
`devicesKnown` refleja si el SDK ya conoce algún receptor, porque el SDK solo
descubre receptores al abrir el diálogo de Cast y la ausencia de dispositivos
no debe desactivar el control que lo abre.

Si el usuario cierra el diálogo sin elegir receptor, `requestSession` se
resuelve sin sesión al recibir `kGCKUICastDialogDidHideNotification` (tras un
margen breve en el que no haya ninguna sesión conectándose) en lugar de esperar
al límite de 60 s.

`Info.plist` declara en `NSBonjourServices` tanto `_googlecast._tcp` como
`_$(CRATE_CAST_RECEIVER_APP_ID)._googlecast._tcp`, el servicio del receptor
configurado, junto con la descripción de uso de la red local (traducida en
`es.lproj/InfoPlist.strings`). El descubrimiento y la reproducción en un
receptor siguen necesitando validación en un iPhone y un receptor físicos; la
build de simulador es una barrera de regresión de compilación y enlazado, no un
sustituto.

## Receiver application ID and native contract

The native sender reads `CrateCastReceiverApplicationID` from `Info.plist`.
Xcode expands it from `CRATE_CAST_RECEIVER_APP_ID`; local debug builds default
to Google's Default Media Receiver, while release automation must inject the
registered 8-character Crate receiver ID. It must match the
`VITE_CAST_RECEIVER_APP_ID` compiled into the Listen web bundle and the API
receiver configuration.

GitHub Actions lee las variables públicas del repositorio `CAST_RECEIVER_APP_ID`
y `CAST_CUSTOM_RECEIVER_ENABLED` y las inyecta en el bundle de Capacitor y en
Xcode. Dos comprobaciones protegen el ID:

- `scripts/assert-release-mobile-config.mjs` se ejecuta en todas las builds. En
  un tag `v*` (`CRATE_REQUIRE_CUSTOM_CAST_RECEIVER=true`), y solo si
  `VITE_CAST_CUSTOM_RECEIVER_ENABLED=true`, exige un ID registrado de 8
  caracteres, distinto del Default Media Receiver (`CC1AD845`) e igual en el
  bundle web y en Xcode. Con el receptor propio desactivado, un tag se construye
  con el receptor por defecto.
- Una fase de build del proyecto de Xcode rechaza una build `Release` cuyo ID
  esté vacío, sea `CC1AD845` o no tenga 8 caracteres alfanuméricos, salvo con
  `CRATE_ALLOW_DEFAULT_CAST_RECEIVER=YES`, que pasa el job de SideStore.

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

## Motor de reproducción nativo

En iOS, Listen reproduce siempre con el motor nativo `CrateNativePlayback`
(`App/Playback/`), con el mismo contrato que el de Android
(`src/lib/native-playback-contract.fixtures.json`). No hay fallback al motor web
ni preferencia para desactivarlo; `GaplessWebEngine` queda para web y escritorio.
Plan y diseño: `docs/plans/2026-12-11-listen-ios-native-playback-*.md`.

- **Registro.** `BridgeViewController` registra el plugin junto a los demás.
  `Info.plist` declara `UIBackgroundModes` `audio`; la WebView no reproduce.
- **Piezas.** `NativePlaybackCoordinator` es dueño de la cola, del checkpoint
  (`PlaybackCheckpointStore`, sin URLs firmadas ni tokens) y del registro de
  eventos durables (`getDurableEvents`/`ackEvents`). Dos `NativeDeck`
  (AVPlayer con un tap de audio) hacen gapless, crossfade con planes, EQ,
  beatmatch y bass handoff; los detalles de Smart Mix están en
  `smart-mix-operations.md`, «Listen iOS: paridad del motor nativo».
  `AudioSessionCoordinator` gestiona interrupciones, cambios de ruta y
  `mediaServicesWereReset`, y `NowPlayingController` publica un único Now
  Playing con los comandos remotos.
- **Streams.** Las credenciales solo viajan a orígenes de confianza
  (`NativeTrustedOrigin`), también tras un redirect. `NativeStreamCache` es un
  LRU de 1 GiB en `Caches/crate-stream-cache`, excluido de la copia de
  seguridad, que solo llena el prefetcher con pistas enteras. Antes de servir
  una entrada pide `bytes=0-1` al servidor: un 401/403 falla la carga y borra la
  copia, y sin red sirve la caché.
- **Continuación.** Con la app en segundo plano, el motor rellena la cola desde
  el servidor (`NativeContinuationClient`, `/api/playback/continuation`) con el
  token de continuación que JS le pasa en `setContinuation`, e instala los
  planes que trae cada relleno, sin esperar a JS.
- **Capacidades.** `getCapabilities` devuelve `crossfade`, `eq`, `beatmatch` y
  `bassHandoff` a `true`, `streamCache` si la caché se pudo abrir y
  `nativePlayReporting` a `false`: las escuchas las sigue reportando el tracker
  de JS, y los cambios de pista que JS no vio llegan como eventos durables
  cuando vuelve a primer plano. El reporter nativo llegará con la primera fuente
  de colas `native:` (CarPlay o Siri).

Las pruebas de integración (`NativePlaybackIntegrationTests`,
`NativeMixIntegrationTests`, `NativeEqIntegrationTests` y
`NativeBeatmatchIntegrationTests`, entre otras) usan decks reales contra un
servidor HTTP local y miden el audio del tap, así que corren en el simulador sin
red ni ficheros externos. La batería de beatmatch dura unos 45 s.

## Descargas offline en segundo plano

Las descargas offline de iOS usan una `URLSession` de configuración `background`
(`App/OfflineDownloads/`, plugin `CrateOfflineDownloads`) con el identificador
`app.cratemusic.crate.offline-downloads`, así que siguen con la app suspendida.

- `AppDelegate` activa `OfflineDownloadManager` al arrancar, antes de que el
  bridge registre los plugins, porque el sistema puede relanzar la app solo para
  entregar eventos de la sesión. `handleEventsForBackgroundURLSession` guarda el
  completion handler y el gestor lo llama al terminar los eventos.
- Cada descarga lleva una clave estable en su `taskDescription`. Al relanzar, el
  gestor cruza las tareas vivas con su almacén: lo terminado sin JS se reclama
  sin volver a transferirse y lo perdido pasa a `interrupted`.
- Al terminar, comprueba el status (solo 2xx) y el tamaño con
  `OfflineAssetIntegrity` y retiene el fichero en `offline-media/.downloads/`,
  excluido de la copia de seguridad, hasta que JS lo reclama y lo mueve a su
  ruta de staging de siempre. Los fallos llegan a JS tipados (`unauthorized`,
  `integrity`, `network`, `interrupted`…).
- El almacén del gestor (`crate-offline-downloads.json` en Application Support)
  no guarda URLs ni headers. `Authorization` solo se envía a un origen de
  confianza; `nsurlsessiond` guarda la petición mientras la tarea vive, con un
  token de acceso que caduca en 1 h, y un 401 tardío es un fallo que la
  siguiente sincronización repite con un token nuevo.
- En JS, `offline-native-downloads.ts` encola todas las pistas pendientes al
  empezar la sincronización. Sin el plugin, y en Android, web y escritorio, el
  camino es el de antes (`Filesystem.downloadFile`).

TEST_GAP: XCTest prueba la lógica del gestor con una sesión `default` y el
servidor local; una sesión `background` real, la app suspendida y el cierre
forzado solo se comprueban a mano (fila D-11 de
`listen-mobile-device-matrix.md`).

## CI and versioning

`.github/workflows/build-ios.yml`:

- prueba los contratos TypeScript de Cast, MediaSession, almacén seguro y callbacks;
- construye y sincroniza el bundle local de Capacitor;
- instala el grafo bloqueado de CocoaPods con la versión que escribió
  `Podfile.lock` (`COCOAPODS_VERSION`, 1.17.0);
- ejecuta XCTest en un simulador de iPhone 13 (`scripts/test-ios.sh`), que
  incluye el contrato del Keychain de `CrateSecureSessionStore` y las
  comprobaciones del bundle de `AppConfigurationTests` (privacy manifest,
  Bonjour, declaración de cifrado, cadenas en español);
- compila `App.xcworkspace` para un simulador iOS genérico sin firma;
- traduce la parte estable `MAJOR.MINOR.PATCH` del tag a `MARKETING_VERSION` y
  usa el número de ejecución como `CURRENT_PROJECT_VERSION`.

Cada action está fijada al SHA de un commit, con su versión en un comentario. El
workflow es de solo lectura (`permissions: contents: read`); solo
`sidestore-ipa`, que adjunta los ficheros de la release, tiene
`contents: write`.

## Configuración para App Store

- `App/PrivacyInfo.xcprivacy` declara las APIs de razón requerida del código
  propio (tiempo desde el arranque 35F9.1, fechas de ficheros C617.1,
  UserDefaults CA92.1), `NSPrivacyTracking=false` y los datos que recoge Sentry
  (crashes, rendimiento y diagnósticos vinculados al user id de Crate). Google
  Cast es un framework estático cuyo manifest no llega al bundle, así que sus
  declaraciones se suman al de la app. Capacitor y Sentry Cocoa traen el suyo.
- `ITSAppUsesNonExemptEncryption=false`: la app solo usa el HTTPS del sistema
  (URLSession, WebKit) y SHA-256 como hash de claves de caché.
- Universal links: `Debug` firma con `App.Debug.entitlements`, que también
  incluye `listen.dev.lespedants.org`; `Release` firma con `App.entitlements`,
  solo con producción.
- El Keychain sobrevive a la desinstalación. `CrateSessionInstallGuard` borra
  `crate.session.*` y `crate.oauth.*` en el primer arranque de una instalación
  limpia (sin la marca en UserDefaults ni datos de WebKit u offline en el
  contenedor) y adopta las actualizaciones desde versiones sin la marca.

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
- El job se ejecuta en los pull requests que tocan el workflow y sube la IPA como
  artefacto; solo la adjunta a la release en los tags `v*`. Como todas las subidas
  a la release, lee el cuerpo de `docs/releases/<tag>.md` (`body_path`), así que
  los jobs nunca discrepan en las notas
  (`app/tests/test_release_notes_workflows.py`).
- En los tags `v*` sube a Sentry (`crate-listen`) los dSYM del archive con
  `sentry-cli debug-files upload` si existe `SENTRY_AUTH_TOKEN`; sin el secret,
  o si Sentry los rechaza, deja un aviso y la release se publica igual.
- `IOS_SOURCE_PUBLISHED` in `app/web/src/lib/downloads.ts` keeps the iOS section on
  `/apps` in a "next release" state. Flip it once a tag has published the IPA.

TEST_GAP: installing the IPA through SideStore needs a physical iPhone and an Apple
ID, so CI only proves that the archive builds and the source matches it. Sideload one
build by hand before announcing the channel.
