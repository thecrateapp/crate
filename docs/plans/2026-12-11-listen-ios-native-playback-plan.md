# Listen iOS: motor de reproducción nativo — plan de implementación

**Objetivo:** dar a la app iOS de Listen un motor de reproducción nativo con el mismo contrato
`CrateNativePlayback` que Android, para que Smart Mix, crossfade, EQ, continuación en segundo
plano, play reporting nativo y reanudación funcionen en iOS. Antes, corregir los defectos del Swift
actual (fase 0).

**Diseño:** [`2026-12-11-listen-ios-native-playback-design.md`](2026-12-11-listen-ios-native-playback-design.md).
Léelo primero; este plan solo añade orden, tareas, tests y evidencias.

**Stack:** Swift 5.10+ (Capacitor 8 por SPM, Google Cast por CocoaPods), AVFoundation, XCTest;
React 19 + Vitest en `app/listen`; Java + JUnit en `app/listen/android`; FastAPI + pytest para
capacidades.

## Restricciones globales

- **Sin iPhone físico.** Toda la validación es en el simulador de Xcode (iPhone 13, runtime iOS 18)
  y en el runner `macos-15` de CI. Lo que solo se puede comprobar en dispositivo va a la tabla de
  pendientes (§Pendientes de dispositivo) y no bloquea ni el cierre de las fases ni el corte: es un
  riesgo aceptado por Diego (diseño §8.2).
- **Entorno local (2026-12-11):** Xcode 27.2 (27B52), SDK iOS 27.2. Xcode 27.2 no ofrece runtimes
  de iOS 18 por `-downloadPlatform`; el de iOS 18.2 (22C150) se importó a mano desde
  developer.apple.com. Simuladores:
  - `Crate iPhone 13 iOS 18.2` — referencia de todas las puertas.
  - `Crate iPhone 13 iOS 27.2` — comprobación con el SDK actual.
    Destino local: `-destination 'platform=iOS Simulator,name=Crate iPhone 13 iOS 18.2'`.
- **CI:** `macos-15` usa otra versión de Xcode. La tarea 0.1 fija el Xcode y el destino de CI y
  registra la diferencia con el entorno local.
- El motor nativo **sustituye al web en iOS** al cerrar la fase 4 (tarea 4.3), sin fallback ni
  preferencia para desactivarlo. Hasta el corte convivió con el web detrás de un flag de build solo
  para desarrollo, que el corte borró. `GaplessWebEngine` se mantiene para web y Tauri.
- No se invierte en código que el corte va a borrar: los arreglos de la fase 0 en
  `CrateMediaSessionPlugin` se limitan a lo que pasa al motor nativo (máquinas de estado) y a lo
  que puede colgar o corromper estado mientras siga en producción.
- Una rama por fase desde `main`, con commits locales por tarea siguiendo Conventional Commits y sin
  atribución de IA. Sin push, PR ni workflows sin permiso expreso de Diego.
- Android no cambia de comportamiento en ninguna fase, salvo la retirada del desactivado del
  player nativo (tarea 2.5). Toda tarea que toque código compartido o
  Android ejecuta los tests JUnit afectados (`./gradlew testDebugUnitTest` en `app/listen/android`).
- Swift: código nuevo `@MainActor` salvo los taps de audio. Los taps no reservan memoria, no
  bloquean y solo leen parámetros atómicos. Sin comentarios superfluos; los `TEST_GAP:` explican lo
  que solo se valida en dispositivo.
- Cadenas visibles en ficheros de traducción de Listen, nunca literales en Swift ni en TSX.
- Contrato: cualquier método o evento nuevo de `CrateNativePlayback` se añade a
  `src/lib/native-playback-contract.fixtures.json` y lo validan Vitest, JUnit y XCTest.
- Tests durante el desarrollo: solo los afectados. Suite completa (`make dev-test` y el workflow
  `build-ios.yml` en local con `xcodebuild test`) al cerrar cada fase.

## Foco de revisión

- Cualquier acceso a estado del plugin o del coordinador fuera de main.
- Taps de audio que reserven memoria, usen locks o lean estado no atómico.
- Revisiones antiguas aceptadas tras `setQueue`; planes aplicados a una pista distinta de la del plan.
- Eventos durables perdidos o duplicados al matar la app entre `getDurableEvents` y `ackEvents`.
- URLs firmadas, tickets o cabeceras `Authorization` en checkpoint, outbox, logs o eventos.
- 401/403 servidos desde la caché de streams.
- Cambios de comportamiento en Android ocultos dentro del refactor de gating.

## Pendientes de dispositivo

Se rellena durante el plan. Cada fila tiene un procedimiento ejecutable en un iPhone 13 con iOS 18
y un resultado vacío hasta que se ejecute.

| ID   | Fase | Comprobación                                                                                                                                                               | Procedimiento                                                                                                                                                                                                                               | Resultado |
| ---- | ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------- |
| D-01 | 0    | Cast: conectar, cola, saltos, desconexión sin cuelgues ni promesas pendientes                                                                                              | Chromecast en la misma red; checklist de `ios-release-and-cast.md`                                                                                                                                                                          |           |
| D-02 | 0    | Interrupción por llamada y por Siri: pausa y reanuda una vez, sin recuperar la sesión durante la llamada                                                                   | Llamada entrante y Siri con música sonando                                                                                                                                                                                                  |           |
| D-03 | 3    | Botón de auriculares con cable y Bluetooth: play/pause                                                                                                                     | EarPods y auriculares Bluetooth                                                                                                                                                                                                             |           |
| D-04 | 3    | Desconectar auriculares pausa                                                                                                                                              | Quitar auriculares con música sonando                                                                                                                                                                                                       |           |
| D-05 | 1    | Mezcla sin clics audibles; CPU < 10 % con dos decks y EQ, con `.spectral` y con `.timeDomain`                                                                              | Instruments (Time Profiler) durante la batería de transiciones del spike                                                                                                                                                                    |           |
| D-06 | 3    | Álbum completo con pantalla bloqueada                                                                                                                                      | Álbum de ≥ 60 min, pantalla bloqueada, sin tocar el teléfono                                                                                                                                                                                |           |
| D-07 | 3    | AirPlay                                                                                                                                                                    | Enviar a un receptor AirPlay y volver                                                                                                                                                                                                       |           |
| D-08 | 4    | Radio de 2 h con pantalla bloqueada sin parar ni perder escuchas                                                                                                           | Radio de artista; comparar escuchas en el servidor con las pistas sonadas                                                                                                                                                                   |           |
| D-09 | 4    | Cambio Wi-Fi → datos y túnel sin red                                                                                                                                       | Desactivar Wi-Fi a mitad de pista; modo avión 30 s                                                                                                                                                                                          |           |
| D-10 | 6    | Beatmatch audible y estable                                                                                                                                                | Batería de transiciones de referencia con beatmatch                                                                                                                                                                                         |           |
| D-11 | 7    | Descarga de un álbum con la app suspendida y tras matarla: las pistas terminadas se reclaman sin volver a transferirse                                                     | Álbum de ≥ 10 pistas: iniciar la descarga y bloquear el teléfono 10 min; repetir saliendo a otra app pesada hasta que iOS mate Listen, y forzando el cierre desde el selector; reabrir y comparar pistas listas y peticiones en el servidor |           |
| D-12 | 1    | Constante c (≈ 0,24 s) de `setRate(_:time:atHostTime:)` y latencia de 8 ms de `.timeDomain`                                                                                | `testScheduledStartLeadByRate` y `testStartLatencyByRate` en el iPhone                                                                                                                                                                      |           |
| D-13 | 3    | `mediaServicesWereReset`: los decks se reconstruyen y la reproducción sigue donde estaba                                                                                   | Ajustes > Desarrollador > Restablecer servicios multimedia sonando                                                                                                                                                                          |           |
| D-14 | 3    | Con el motor nativo activo, un solo Now Playing y cada comando remoto actúa una vez                                                                                        | Pantalla de bloqueo, Centro de control y auriculares tras la tarea 3.3                                                                                                                                                                      |           |
| D-15 | 3    | El selector de salida abre AirPlay con el motor nativo y VoiceOver lee su etiqueta traducida                                                                               | Menú Salida > rutas del sistema con VoiceOver activo, en dos idiomas                                                                                                                                                                        |           |
| D-16 | 5    | Crossfade sin clics al empezar, en el relevo, al completar y al cancelar; lead de 500 ms suficiente                                                                        | Radio con Smart Mix; pausa, seek y siguiente a mitad de una mezcla                                                                                                                                                                          |           |
| D-17 | 5    | EQ sin clics audibles al mover bandas, al aplicar un preset y al activarla o desactivarla                                                                                  | Arrastrar bandas y cambiar presets con un tono y con música sonando                                                                                                                                                                         |           |
| D-18 | 5    | Android: una pista revocada en caché falla; en modo avión la pista cacheada suena; latencia de arranque desde caché con red lenta (la comprobación se repite en cada seek) | Precargar un álbum, revocar la sesión en el servidor y reproducir; modo avión y reproducir; perfil de red lenta, arrancar y hacer seek                                                                                                      |           |

---

## Fase 0: arreglos del Swift actual

Rama `fix/listen-ios-native-hardening`. Rutas relativas a `app/listen/ios/App/` salvo indicación.

### Tarea 0.1: target XCTest real

- Añadir el target `AppTests` (unit tests, host `App`) a `App.xcodeproj` y al esquema `App`.
- Migrar `AppTests/*Contract.swift` de ejecutables `@main` a `XCTestCase`, manteniendo los casos.
  El contrato de Keychain pasa a ejecutarse en el simulador.
- `build-ios.yml`: sustituir los cinco pasos `scripts/test-ios-*.sh` por
  `xcodebuild test -workspace App.xcworkspace -scheme App -destination 'platform=iOS Simulator,name=iPhone 13,OS=18.x'`
  (en CI, el destino disponible en `macos-15` más cercano al iPhone 13 con iOS 18 si no existe el
  exacto; registrar cuál). Borrar los scripts `test-ios-*.sh`.
- **Verificación:** `xcodebuild test` verde en local (si ya hay Xcode) y en CI con el mismo número
  de casos que antes.

### Tarea 0.2: proyecto y build

- `App/Info.plist:56`: `armv7` → `arm64`.
- Deployment target: ya alineado en 16.4 (proyecto, targets y Podfile). El `.v16` de
  `CapApp-SPM/Package.swift` lo gestiona el CLI de Capacitor y es el mínimo de los paquetes; no se
  toca.
- `SWIFT_VERSION` se queda en modo de lenguaje 5 (los valores válidos son 4, 4.2, 5 y 6) y se añade
  `SWIFT_STRICT_CONCURRENCY = targeted` a todos los targets. El código nuevo de `Playback/` pasa a
  `complete` por fichero cuando exista.
- **Verificación:** build de simulador en CI sin warnings nuevos de concurrencia en los ficheros
  tocados.

### Tarea 0.3: Cast en el hilo principal

- `CrateCastPlugin`: `@MainActor` en la clase (o `DispatchQueue.main` en cada método si Capacitor
  no lo admite en la versión instalada; comprobarlo en su código). `pendingOperations` solo en main.
  Asignar `request.delegate` antes de que pueda completarse la petición.
- Mover la configuración de `GCKCastContext` a `AppDelegate.didFinishLaunching`.
- Eliminar los 14 bloques `#if canImport(GoogleCast) … #else`: la app solo se compila desde el
  workspace que genera `pod install`, así que la rama sin SDK es código muerto.
- `queueInsert`, `queueRemove`, `queueReorder` y `queueJumpTo` resuelven `{ok: false, message}`
  (el contrato que ya espera `cast-sender.ts`) cuando falta el array o `mediaStatus`. `endSession`
  deja que `sessionChanged` lo emita solo el delegado `didEnd`.
- **Tests (XCTest):** cada método invocado desde una cola de fondo, como hace Capacitor, resuelve en
  main y sin colgarse; las mutaciones de cola sin argumentos resuelven `ok: false`. Verificado por
  mutación (sin el salto a main, el test falla). El bundle de tests enlaza su propia copia del SDK
  estático de Cast por `-ObjC`, así que los tests no llaman a GCK directamente, sino a través del
  plugin. El JS no cambia.
- **Pendiente:** D-01.

### Tarea 0.4: sesión de audio

El plugin se borra en el corte (4.3); aquí solo se corrige lo que cuelga o corrompe estado y las
máquinas de estado que reutiliza el motor.

- `CrateMediaSessionPlugin`: confinar todo el estado a main, incluido `handleRouteChanged`
  (`:275-282`) y los handlers de interrupción.
- Configurar la categoría una vez (en `load()`). Activar la sesión solo cuando JS informa de que
  está reproduciendo y nunca con una interrupción en curso (`:60`, `:194-204`). La regla vive en la
  máquina de estado pura `CrateMediaSessionActivationState`, que ya existía y reutilizará
  `AudioSessionCoordinator`. Como iOS no siempre envía `.ended`, tras una interrupción la sesión
  vuelve a activarse cuando JS ha pausado y el usuario reanuda. El selector de salida deja de
  activar la sesión.
- **Tests (XCTest):** la máquina de estado cubre: un `update` reproduciendo tardío durante la
  interrupción no activa; la reanudación del usuario sin `.ended` sí; `shouldResume` activa una
  vez. El plugin, cargado en el host, recibe llamadas desde una cola de fondo y notificaciones de
  interrupción y de ruta desde otro hilo, y responde en main. Verificado por mutación.
- Pasan a la fase 3 (`NowPlayingController`, `AudioSessionCoordinator`): `.longFormAudio`,
  `mediaServicesWereReset`, `togglePlayPauseCommand`, rate 0 en buffering, tipo de medio y
  posición en la cola, pausa al desconectar auriculares y selector de salida con textos traducidos.
  `suppressControl` y `showSystemOutputSwitcher` desaparecen con el plugin.
- **Pendiente:** D-02.

### Tarea 0.5: eventos retenidos

- Capacitor guarda los eventos retenidos en una lista sin límite y los reproduce todos. Solo se
  retiene `sessionChanged` de Cast (poco frecuente y necesario al engancharse a una sesión ya
  iniciada). No se retienen los comandos (`control`), `playbackState`, `protocolMessage` ni
  `routeChanged`, que JS lee al suscribirse con `getCurrentRoute()`. La política vive en
  `PluginEventRetention` y ambos plugins emiten a través de ella.
- **Tests:** XCTest de la política y de que un `control` emitido sin listener no llega a uno que se
  registra después (el fallo previo de la tarea 0.4 lo reproducía).

### Tarea 0.6: carátula offline

- `MediaSessionArtworkState.swift:22`: aceptar `file://` dentro del contenedor de la app,
  rechazando rutas fuera de él (resolver symlinks). El motor nativo la reutiliza con la carátula
  local de cada `EngineTrack`; el cambio en `use-media-session.ts` no se hace porque iOS deja de
  usarlo en el corte.
- **Tests:** XCTest de aceptación y rechazo de rutas.

### Tarea 0.7: integridad offline y compartir

- `verifyAssets` (nativo y fallback de `Filesystem`) solo informa. JS borra el fichero con
  `Filesystem.deleteFile` después de quitar sus entradas del índice dentro de la actualización
  atómica, y solo si ningún otro alias apunta a esa ruta; así una re-descarga concurrente nunca se
  No hace falta un método nativo de purga. Corrección: Android sí borra dentro de la
  verificación (`OfflineAssetVerifier.java:28-29`); se deja igual por ahora (borrar dos veces es
  inocuo) y se alinea con el contrato de solo informar en la fase 2, cuando haya JUnit.
- La comprobación de contención resuelve symlinks (`OfflineAssetIntegrity.isContained`) y la
  comparten la verificación, `excludeFromBackup` y la carátula offline.
- `CrateSocialSharePlugin`: todo en main. Meta exige desde enero de 2023 un Facebook App ID en
  `source_application`; Crate no tiene uno. **Bloqueado por decisión de Diego** (registrar o no una
  app de Meta); sin ID se mantiene el comportamiento actual.
- **Tests:** XCTest de contención con symlink y de que verificar no borra; Vitest de la poda con
  borrado, del caso de ruta compartida y de que el fallback no borra.

### Cierre de la fase 0

`xcodebuild test` y build de simulador verdes en CI; Vitest de Listen afectado verde; revisión
independiente del diff. Filas D-01 y D-02 añadidas a pendientes (D-03 y D-04 pasan a la fase 3).

Cerrada el 2026-12-12: 55 XCTest en simulador iPhone 13 iOS 18.2, build Release de simulador,
Vitest de Listen (4.564) y desktop (95), typecheck y lint verdes. La revisión independiente no
encontró defectos altos; se corrigieron sus dos medios (salida de la interrupción cuando ya estaba
pausado o sin `.ended`; `endSession` deja de observar la sesión antes de resolver) y dos bajos
(`getCapabilities` publica el estado actual de Cast; rechazo de rutas con `..`). Pendiente: la
alineación de Android citada arriba y el App ID de Meta. **Requisito de la fase 2:** este Mac no
tiene JDK ni Android SDK; hay que instalarlos para ejecutar JUnit.
---

## Fase 1: spike del deck

Rama `spike/listen-ios-native-deck`. El código del spike no se mergea tal cual: la fase 3 rehace lo
que sirva con tests.

### Tarea 1.1: banco de pruebas

- Pistas sintéticas generadas por un script (`app/listen/ios/App/AppTests/Fixtures/make-click-tracks.py`):
  clics a 120 y 126 BPM, 60 s, en FLAC 44,1 kHz y MP3 320, con marcas de inicio y fin sin silencio
  para medir huecos.
- Servidor HTTP local en el test (`Network.framework`, rangos HTTP y cabecera `Authorization`
  obligatoria) para servir esas pistas como lo hace Crate.
- Grabador de PCM en el tap: escribe en un buffer en anillo preasignado; el test lo vuelca a WAV
  después.

### Tarea 1.2: deck A (AVPlayer + tap)

- `NativeDeck` con `AVPlayer`, `AVURLAsset` con esquema propio y `AVAssetResourceLoaderDelegate`
  que añade `Authorization` y pide rangos al servidor local.
- Tap con ganancia por muestra y biquad low-shelf.
- Arranque sincronizado con `setRate(_:time:atHostTime:)`; tempo con `rate` y `.timeDomain`.

### Tarea 1.3: mediciones

- XCTest que ejecuta: gapless entre dos pistas; crossfade de 8 s equal-power; beatmatch 120 → 126
  con `incomingTempoRatio` y `beatPhaseOffsetMs`; mezcla de 30 s con rate 0,94 y 1,06. Analiza la
  captura y compara con los umbrales de simulador del diseño (§3).
- Comprobar qué formatos y contenedores devuelve la política de `delivery` real
  (`getEffectivePlaybackDeliveryPolicy` y el endpoint de stream) y que AVPlayer los reproduce con el
  tap activo.

### Tarea 1.4: informe

- `docs/plans/2026-12-11-listen-ios-native-playback-spike.md`: valores medidos, entorno (Xcode,
  runtime, Mac), limitaciones del simulador y recomendación A o B.
- **Parada:** Diego confirma A o B antes de la fase 3. Añadir D-05 a pendientes.

### Estado de la fase 1

Mediciones cerradas el 2026-12-12 (informe en
`docs/plans/2026-12-11-listen-ios-native-playback-spike.md`). Los cuatro umbrales de simulador se
cumplen; la recomendación es A con seis condiciones. Las que cambian fases posteriores:

- **Gapless.** Se hace con dos decks y relevo por `atHostTime`. `AVQueuePlayer` deja 272 ms de hueco con taps.
- **Duración.** `AVURLAssetPreferPreciseDurationAndTimingKey` es obligatorio.
- **Arranque con rate ≠ 1.** Lleva la corrección del ancla de `setRate(_:time:atHostTime:)` y se verifica con el `timebase` (fases 3 y 6).
- **Time-stretch.** `.spectral` en los decks con beatmatch si D-05 lo permite.
- **Formatos.** Riesgo de Ogg y Opus por la política de `delivery` (fase 3).

Diferencias con las tareas:

- El banco sirve también AAC en m4a, porque es lo que transcodifica `balanced`.
- No hay volcado a WAV: se analiza en memoria y los resultados van a JSON.
- Añadida D-12.

Pendiente: la decisión de Diego.

---

## Fase 2: gating nativo en JS, Android y servidor

Rama `refactor/listen-native-player-gating`. Puede ir en paralelo con la fase 1.

### Tarea 2.1: fixtures de contrato

- Extraer los payloads de cada método y evento de `CrateNativePlayback` a
  `src/lib/native-playback-contract.fixtures.json`.
- Vitest valida los tipos de `playback-engine.ts` y del cliente contra los fixtures. JUnit
  (`NativePlaybackContractFixturesTest`) parsea cada fixture con los parsers de
  `CrateNativePlaybackPlugin`.
- Tipar en `EngineEventMap` los eventos que Android ya emite: `continuationAuthorizationRequired`,
  `crossfadeChanged`, `eqChanged`.

### Tarea 2.2: `getCapabilities` en Android

- Añadir `getCapabilities()` a `CrateNativePlaybackPlugin.java` con
  `{platform:"android", contractVersion, crossfade, eq, beatmatch, bassHandoff, streamCache, nativePlayReporting}`
  según lo que ya soporta.
- **Tests:** JUnit del payload; fixture añadido.

### Tarea 2.3: runtime nativo en JS

- `src/lib/native-playback-runtime.ts`: `isNativePlayerAvailable`, `shouldUseNativePlayer`,
  `nativePlayerPlatform`, `nativeCapabilities` (cacheada tras `getCapabilities`; si el plugin no lo
  implementa, valores actuales de Android para no romper shells antiguos).
- Renombrar `android-native-engine.ts` → `native-playback-engine.ts`. Lo específico de Android
  (permisos de notificación, `CrateDevice`, entrega de assets offline) va a `android-native-*.ts`.
- Sustituir en los consumidores `shouldUseAndroidNativePlayer`/`isAndroidNativePlayerAvailable` y
  `target: "android-native"` → `"native"` (unos 30 ficheros en `src/contexts`, `src/hooks`,
  `src/components` y `src/lib`; lista con `tgrep -l "AndroidNative\|android-native" app/listen/src`).
- `offline-native-assets.ts:687-697`: decidir por `nativePlayerPlatform()`.
- `isNativeMixRuntime`, `SmartMixSettings`, `PlaybackSection`, `FullscreenPlayer`,
  `use-equalizer*` y `usePlayerBarController` leen `nativeCapabilities()`.
- `SmartMixCapabilities.androidBeatmatch`/`androidBassHandoff` → `nativeBeatmatch`/`nativeBassHandoff`,
  leyendo `native_*` del servidor con fallback a `android_*`.
- En iOS `isNativePlayerAvailable()` es false hasta la fase 3: ningún cambio visible.
- **Tests:** los Vitest existentes de cada consumidor siguen verdes sin cambiar aserciones de
  comportamiento (solo renombres); nuevos casos de `native-playback-runtime` para Android, iOS con
  plugin, iOS sin plugin y preferencia desactivada.

### Tarea 2.4: capacidades en servidor

- `app/crate/config.py`: `ios_beatmatch_enabled()` (default false).
- `app/crate/api/capabilities.py` y `schemas/capabilities.py`: publicar `native_beatmatch` y
  `native_bass_handoff` junto a los campos `android_*` existentes, más `ios_beatmatch`.
- **Tests:** pytest de la respuesta con los flags activados y desactivados; el contrato OpenAPI se
  regenera si el repo lo versiona.

### Tarea 2.5: retirar el desactivado del player nativo en Android

Decisión de Diego (2026-12-11): ninguna plataforma con motor nativo vuelve al motor web. Es el único
cambio funcional de la fase en Android.

- Borrar `NATIVE_PLAYER_DISABLED_KEY` (`src/lib/player-playback-prefs.ts:29,184`) y
  `setAndroidNativePlayerEnabled` (`src/lib/android-native-engine.ts:236-247`); no tiene UI, solo
  se activaba escribiendo en `localStorage`. `shouldUseNativePlayer()` pasa a ser
  `isNativePlayerAvailable()`.
- Al arrancar, borrar la clave `crate-native-player-disabled` de `localStorage`, igual que ya se
  hace con la clave antigua de crossfade.
- Borrar el evento `crate:native-player-pref-changed` y simplificar `use-native-mix-availability.ts`
  a un valor fijo por sesión.
- **Tests:** borrar los casos de `android-native-engine.test.ts:60-67` y los de
  `use-native-mix-availability.test.tsx` que despachan el evento; nuevo caso: con la clave antigua
  en `true`, Android usa el motor nativo y la clave desaparece.

### Cierre de la fase 2

Vitest de Listen completo, JUnit de Android y pytest de capacidades verdes. Prueba manual en un
dispositivo Android (Smart Mix, EQ, Android Auto, reanudación): mismo comportamiento que antes.

**Estado (2026-12-12).** Las tareas 2.1 a 2.5 están hechas en cinco commits locales.

Comprobaciones:

| Comprobación                    | Resultado                      |
| ------------------------------- | ------------------------------ |
| Vitest de Listen                | 4.590 tests pasan, 4 se saltan |
| JUnit                           | 530 tests (antes 521)          |
| pytest de capacidades           | 56 tests                       |
| typecheck, lint, i18n y desktop | En verde                       |

La revisión independiente no encontró defectos altos ni medios.

**Pendiente para cerrar la fase:** la prueba manual en un dispositivo Android.

**Desviaciones:**

- **`isNativePlayerAvailable`:** los consumidores lo importan desde `native-playback-engine`, que lo reexporta. Así los mocks existentes siguen valiendo.
- **Más renombres:** también se renombraron `nativeCrossfade` y `nativeLongBeatmatch`. Siguen leyendo `android_*` del servidor.
- **`PlaybackSettingsView`:** conserva la prop `androidNativePlayerEnabled` porque renombrarla toca `tools/crate-ui-showcase`.
- **Telemetría QoE:** sigue enviando `android_native`.

**Para la fase 3 (hallazgos bajos de la revisión, latentes hasta activar iOS):**

1. **Capacidades no reactivas.** `nativeCapabilities()` no provoca un nuevo render y devuelve por defecto los valores de Android. Antes de activar iOS hay que:
   - Exponerla como estado reactivo (store o contexto).
   - Usar por defecto `false` en plataformas que no sean Android.
   - Comprobar que `platform` coincide con `nativePlayerPlatform()`.
2. **Flags del servidor sin plataforma.** El cliente usa `native_beatmatch ?? android_beatmatch` sin mirar la plataforma y no lee `ios_beatmatch`. En iOS tiene que leer `ios_beatmatch` y añadirlo a `CapabilitiesResponse`. El crossfade nativo solo existe como `android_native_crossfade`: hay que decidir su equivalente para iOS.
3. **Caso de test poco realista.** El test "iOS sin plugin" borra la propiedad de un mock. El proxy de Capacitor nunca la omite: el fallback real es el `catch`.

---

## Fase 3: motor básico

Rama `feat/listen-ios-native-engine`. Estructura de §4 del diseño en `ios/App/App/Playback/`.

### Tarea 3.1: piezas puras

- `NativeQueueState`, `PlaybackCheckpointStore`, `NativeDurableEventLog` y la validación de
  revisiones, portadas desde sus equivalentes Java con los mismos casos de test (los tests JUnit
  son la especificación: `NativeQueueStateTest`, `PlaybackCheckpointStoreTest`).
- **Tests:** XCTest, uno por caso JUnit equivalente, más los fixtures de contrato.

### Tarea 3.2: deck y coordinador

- `NativeDeck` (según la decisión de la fase 1), `NativeStreamLoader` (auth por pista sin
  persistirla), `NativePlaybackCoordinator` con activo/standby, precarga y gapless.
- `AudioSessionCoordinator` y `NowPlayingController`, reutilizando las máquinas de estado de la
  fase 0 y con lo aplazado de la tarea 0.4: `.longFormAudio`, `mediaServicesWereReset`,
  `togglePlayPauseCommand`, rate 0 en buffering, tipo de medio, posición en la cola, pausa al
  desconectar auriculares y selector de salida AirPlay (método `showOutputPicker` del plugin, textos
  desde JS con claves de traducción). XCTest con notificaciones y comandos inyectados. Añadir D-03 y
  D-04 a pendientes.
- `NWPathMonitor` para recuperar tras perder la red; `error` con `networkRecoverable`.

### Tarea 3.3: plugin

- `CrateNativePlaybackPlugin` con todos los métodos y eventos del contrato salvo `setTransitionPlans`
  y `setContinuation` (devuelven `{accepted:false}` / no-op documentado) y `setEq` (estado guardado,
  sin efecto hasta la fase 5). `getCapabilities` refleja exactamente lo soportado.
- Registrar el plugin y activar `isNativePlayerAvailable()` en iOS solo cuando el build tiene
  `VITE_IOS_NATIVE_PLAYER=true`. Sirve para comparar con el motor web hasta el corte;
  `scripts/assert-release-mobile-config.mjs` falla si el flag aparece en un build de release.
- `use-media-session.ts` no publica nada con el player nativo activo.

**Estado (2026-12-12).** Hecha en tres commits locales:

- **Plugin.** `CrateNativePlaybackPlugin` se registra en `BridgeViewController.capacitorDidLoad`
  como el resto de plugins propios. Todos los métodos y `addListener`/`removeListener`/
  `removeAllListeners` saltan a main.
  - Eventos: un evento llega a JS solo si escucha ese nombre; si no, queda en el buffer de
    `drainEvents`. Capacitor no retiene ninguno. El sink del coordinador devuelve ahora si entregó
    el evento.
  - Al arrancar se restaura el checkpoint. `resumeAuthorizationRequired` se emite cuando JS se
    suscribe a ese evento, igual que Android al conectar su sink.
  - `getCapabilities`: `{platform:"ios", contractVersion:1}` con las seis capacidades a `false`.
- **Gating.** `VITE_IOS_NATIVE_PLAYER=true` y el plugin presente
  (`Capacitor.isPluginAvailable`). `assert-release-mobile-config.mjs` rechaza el flag, también si
  llega desde los `.env` del modo `capacitor`.
- **Selector de salida.** `showOutputPicker` va en `iosMethods` de los fixtures, no en `methods`,
  para que el contrato de Android no cambie. Etiqueta: `player.output.systemPicker`.
- **Offline.** iOS recibe el `file://` local, como Android: `NativeDeck` abre ficheros locales
  sin el loader.
- **Hallazgos de la fase 2.**
  - Capacidades reactivas con `useNativeCapabilities`, `false` por defecto fuera de Android y
    sin aceptar la respuesta de otra plataforma.
  - Flags por plataforma en `selectNativeSmartMixCapabilities`.
  - Test de iOS sin plugin con el proxy real.
- **Crossfade en iOS.** Usa el mismo flag de servidor (`android_native_crossfade`) y queda apagado
  por la capacidad del motor. La fase 5 decide si hace falta un `native_crossfade` neutro.
- **Media session.** `use-media-session.ts` ya no publicaba ni se suscribía a `control` con el
  motor nativo; ahora lo fija un test. Los targets remotos de `CrateMediaSessionPlugin` siguen
  registrados hasta el corte; sus `control` no tienen listener y se descartan (D-14).

Comprobaciones: XCTest 181 en verde (168 antes; 12 del plugin y 1 de telemetría), Vitest de
Listen 4.610 (4 se saltan), escritorio 95, JUnit 530, test del guard de release (7), typecheck, lint,
i18n y Prettier en verde.

Desviaciones:

- Los tests de Vitest que simulaban Android solo con `isNativePlayerAvailable` declaran ahora
  también `isAndroidNative`. Sin cambios en las aserciones.
- El stub de `@capacitor/core` del escritorio añade `isPluginAvailable`.
- La telemetría (`engine: "media3"`, `android_native`) no distingue iOS todavía.

### Tarea 3.4: pruebas de integración en simulador

- XCTest con el servidor local de la fase 1: `setQueue` → `play` → avance gapless → `trackChanged`
  una vez por pista; seek; next/previous; revisión antigua descartada; checkpoint escrito y
  reanudación en un coordinador nuevo; `drainEvents`/`getDurableEvents`/`ackEvents`.
- Prueba manual en simulador: álbum con el simulador bloqueado y la app en segundo plano; comandos
  desde la pantalla de bloqueo del simulador.
- Añadir D-06 y D-07 a pendientes.

**Estado (2026-12-12).** XCTest hecho; la prueba manual queda para Diego.

`NativePlaybackIntegrationTests` monta el motor real contra el servidor local de la fase 1:
`NativeDeck`, `NativeStreamLoader`, el coordinador y el plugin. Solo la sesión de audio, Now
Playing y el monitor de red son falsos. Los tonos (WAV y AAC en m4a, de 2–3 s) se generan en
`setUp`, así que los tests corren en CI sin `Fixtures/generated`. Los decks suenan a ganancia 0.
Son siete tests y unos 8,4 s de reproducción real:

- `setQueue` → `play` → dos relevos gapless por host time y un `trackChanged` por pista
  (`playlist`, `auto`, `auto`), también en el log durable.
- Seek, next y previous con decks reales.
- Ediciones con revisión antigua descartadas.
- Checkpoint sin credenciales, reanudado en un coordinador nuevo vía
  `resumeAuthorizationRequired`.
- `drainEvents`/`getDurableEvents`/`ackEvents` con el proceso muerto entre la lectura y el ack:
  los eventos vuelven (al menos una vez) y solo el ack los borra. También a través del plugin,
  reiniciándolo.

D-06 y D-07 ya estaban en la tabla de pendientes.

**Prueba manual en simulador (pendiente, Diego).** El agente no puede bloquear el simulador.
Pasos:

1. Build de desarrollo y sincronización: `cd app/listen && npm run build:cap:debug`. Desde el
   corte (tarea 4.3) el motor nativo es el único en iOS y no hace falta ningún flag.
2. `npm run cap:ios`. En Xcode: esquema `App`, configuración Debug, destino
   `Crate iPhone 13 iOS 18.2`. Ejecutar.
3. Iniciar sesión en un servidor con un álbum de al menos 4 pistas, mejor de más de 15 min.
   Comprobar en Safari > Desarrollo > Simulador > Listen que `Capacitor.isPluginAvailable("CrateNativePlayback")`
   devuelve `true` y que la pestaña Red no pide el audio desde la WebView (lo descarga el
   loader nativo).
4. Reproducir el álbum desde la primera pista y bloquear el simulador (Device > Lock, ⌘L).
   Esperar al menos dos cambios de pista sin tocar nada.
   - Esperado: el audio no se corta y el relevo no tiene hueco audible.
   - Esperado: al despertar la pantalla, Now Playing muestra la pista actual con carátula,
     duración y progreso correctos.
5. Con la pantalla bloqueada, desde el reproductor de la pantalla de bloqueo: pausa, play,
   siguiente, anterior y arrastrar la barra de progreso.
   - Esperado: cada comando actúa una sola vez, sin dos Now Playing (D-14).
   - Esperado: el progreso no avanza mientras está en pausa ni durante el buffering.
6. Desbloquear, ir a la pantalla de inicio (Device > Home, ⇧⌘H) y dejar sonar otro cambio de
   pista con la app en segundo plano. Volver a la app.
   - Esperado: la UI muestra la pista y la posición reales, sin saltos ni pistas duplicadas en
     el historial de escuchas.
7. Anotar aquí el resultado (fecha, build y desviaciones).

Resultado:

### Cierre de la fase 3

**Estado (2026-12-12).** Las tareas 3.1 a 3.4 están hechas en commits locales. Queda la prueba
manual en simulador de la tarea 3.4, que hace Diego.

La revisión independiente de 3.1–3.3 encontró tres medios y cinco bajos. Están corregidos, con
un test que falla sin cada arreglo (comprobado por mutación salvo donde se indica):

- **Medios:**
  - El relevo programado se cancela si el deck activo se para sin llegar al final, y se rearma
    al reanudar.
  - El nuevo deck activo no recibe `play()` si ya suena o tiene un arranque programado.
  - `setQueue` emite `trackChanged` con `reason: "playlist"` como Android.
- **Bajos:**
  - Un seek durante el seek inicial se aplica antes de `ready`.
  - `mediaServicesWereReset` usa la última posición del ticker.
  - El tap no hace retain ni release en el render: su almacenamiento es un estado con punteros
    C. Comprobado con un test estructural, no por mutación.
  - Credenciales solo a orígenes de confianza (`NativeTrustedOrigin`, como Android).
  - El test de caché recarga con el mismo loader tras revocar el token.
- **Telemetría QoE:** iOS envía `engine: "avplayer"` y el servidor lo acepta. Android sigue con
  `media3` y el `runtime` ya era `ios_native`.

Riesgo abierto: en el simulador iOS 18.2, `URLSession` quita `Authorization` en cualquier
redirección, también dentro del mismo origen. Los loaders de streams y de carátulas lo quitan
además explícitamente entre orígenes. `/api/catalog/tracks/{uid}/stream` responde con un 307
dentro del mismo origen y está en la lista de rutas nativas de `native-device-authorization.ts`.
Si el destino exige `Authorization`, iOS fallará donde Android no. Hay que comprobarlo antes de
la tarea 4.3: si falla, el loader debe volver a añadir la cabecera en redirecciones al mismo
origen.

Comprobaciones:

| Comprobación                           | Resultado                             |
| -------------------------------------- | ------------------------------------- |
| XCTest (`scripts/test-ios.sh`)         | 199 tests (181 antes)                 |
| Vitest de Listen                       | 4.613 tests pasan, 4 se saltan        |
| Escritorio                             | 95 tests                              |
| typecheck, lint, i18n:check y Prettier | En verde                              |
| pytest de telemetría y catálogo        | 33 tests                              |
| JUnit                                  | Sin cambios en Android ni en fixtures |

**Pendiente para Diego:**

- La prueba manual en simulador de la tarea 3.4.
- Las filas de dispositivo de la fase 3: D-03, D-04, D-06, D-07, D-13, D-14 y D-15.

---

## Fase 4: play reporting nativo y continuación

### Tarea 4.1: reporting y outbox

- `NativePlayReporter`, `NativePlayOutbox` (fichero en Application Support, excluido de backup),
  `source: "ios-native"`. JS no reporta cuando `isPlayReportedNatively()`.
- **Tests:** portar `NativePlayReporterTest`, `NativePlayOutboxTest` y `NativePlayReportingTest`;
  caso de kill entre `getDurableEvents` y `ackEvents`.

**Estado (2026-12-12).** Cerrada sin reporter nativo en iOS (opción A, decidida por Diego).

- **Por qué.** Sigue el invariante 4 del diseño: reporta quien es dueño de la revisión. En Android,
  `NativePlayReporter` solo reporta colas `native:`, que crean Android Auto y la voz a través del
  perfil de dispositivo (`DeviceProfileStore` con token `crv_`, `DeviceApiClient`). iOS no tiene
  ninguna fuente de colas `native:` ni perfil de dispositivo, así que un port literal no reportaría
  nada. Las colas que carga JS las sigue reportando el tracker de JS, como en Android.
- **Cuándo llega.** Con CarPlay o Siri, que son las primeras fuentes de colas `native:` en iOS.
- **Contrato.** `getCapabilities` sigue con `nativePlayReporting: false`. Un test de Vitest fija que
  `isPlayReportedNatively()` es `false` en iOS para colas de JS y `true` solo con revisiones
  `native:` (falla por mutación si deja de mirar la revisión). Sin cambios en servidor: el evento de
  escucha no tiene campo `source` y `app_platform` es texto libre.
- **Riesgo.** Con JS suspendido en segundo plano, las escuchas se reportan tarde, al volver la app a
  primer plano. No se pierden: `trackChanged` y `playEventCheckpoint` quedan como eventos durables y
  se reenvían con `getDurableEvents`; el kill entre `getDurableEvents` y `ackEvents` ya lo cubre
  `NativePlaybackIntegrationTests` (tarea 3.4). Lo comprueba D-08.

Comprobaciones: `native-playback-engine.test.ts` con 50 tests en verde.

### Tarea 4.2: continuación

- `NativeContinuationClient` con token `crv_`, `getAppendedTracks`, `nearQueueEnd`,
  `continuationAuthorizationRequired`. Política portada de `NativeContinuationPolicy`.
- **Tests:** portar `NativeContinuationClientTest` y `NativeContinuationPolicyTest` con un
  `URLProtocol` de test.
- Prueba en simulador: radio de 2 h con la app en segundo plano y Network Link Conditioner con
  cortes. Añadir D-08 y D-09.

**Estado (2026-12-12).** XCTest hecho; la prueba en simulador queda para Diego. D-08 y D-09 ya
estaban en la tabla de pendientes.

- **Piezas.** Tres piezas portadas en `Playback/`, con los tests de Android:
  - `NativeContinuationPolicy`: 22 casos de `NativeContinuationPolicyTest`.
  - `NativeContinuationClient` y `NativeContinuationConfig`: 28 casos. Son los de
    `NativeContinuationClientTest`, salvo el de configuración de dispositivo, más tres propios de
    iOS. Usan el `URLSession` real con un `URLProtocol` de test.
  - `NativeStreamAuthorization.choose`: 4 casos de `NativeStreamAuthorizationTest`.
- **Transporte.** `URLSession` efímero, sin caché, cookies ni almacén de credenciales. La cabecera
  `Authorization` solo va a orígenes de confianza (`NativeTrustedOrigin`) y en una redirección
  solo se mantiene dentro del mismo origen.
- **Token `crv_`.** Llega de JS con `setContinuation` y solo vive en memoria, como en Android (un
  campo `volatile` que el checkpoint no guarda). `NativeContinuationConfig` no lo muestra en
  `description` ni en `dump`.
- **Coordinador.** Hace lo mismo que el servicio de Android:
  - El relleno solo se pide en segundo plano, cuando quedan 3 pistas o menos. El plugin observa
    `didEnterBackground` y `willEnterForeground`, el equivalente de `handleOnStop` y `handleOnStart`.
  - Backoff de 10, 30, 60 y 300 s. Un 401/403, `auth_required` o un token caducado emiten
    `continuationAuthorizationRequired` una vez y paran. `exhausted` para hasta que JS mande una
    configuración nueva.
  - Un resultado de otra revisión o generación se descarta.
  - `getAppendedTracks` devuelve las pistas añadidas sin URLs ni credenciales, con el cursor de la
    sesión, y `appendedSequence` va en `getQueue`.
  - Las pistas añadidas usan el bearer de sesión de su origen hasta un minuto antes de que caduque
    y después el token de continuación.
  - Una cola terminada espera el relleno hasta 60 s y sigue en la primera pista añadida.
  - `nearQueueEnd` ya se emitía.
- **`NativeContinuationServiceContractTest`.** Se portan seis de sus nueve casos a
  `NativeContinuationCoordinatorTests`, que tiene 19 tests. Los otros tres solo comprueban el foco
  de audio y la parada del servicio, que no existen en iOS.
- **JS y contrato.** Sin cambios: JS ya llamaba a `setContinuation` y `getAppendedTracks` con el
  motor nativo. No hay métodos ni eventos nuevos. XCTest valida los fixtures de `setContinuation`
  y `getAppendedTracks`, y el test de eventos del plugin ya cubre
  `continuationAuthorizationRequired`.

Desviaciones respecto a Android:

- No se piden planes de transición en segundo plano (`fetchPlans` está portado y probado) ni se
  instalan los que trae la continuación: iOS no hace crossfade hasta la fase 5.
- No hay continuación con token de dispositivo (`Config.forDevice`), porque iOS no tiene colas
  `native:` ni perfil de dispositivo (tarea 4.1).
- Android envía el bearer a cualquier `apiBase`; iOS solo a orígenes de confianza.
- Al agotar la espera de 60 s, Android suelta el foco y para el servicio. iOS renuncia a la
  intención de reproducir y mantiene la sesión y Now Playing, como ya hacía al terminar una cola.

Riesgo: con la app en segundo plano, iOS la suspende poco después de que el audio pare. La espera
de 60 s tras el final solo sirve mientras la app siga viva. El relleno real se pide antes, con
3 pistas por delante. Lo comprueban D-08 y D-09.

Comprobaciones: XCTest con 276 tests en verde (74 nuevos). Se comprobó por mutación
lo siguiente; cada mutación rompe al menos un test:

- Token a origen no fiable y redirección a otro origen.
- Relleno en primer plano y resultado de una generación antigua.
- Espera tras el final e `isPlaying` en una cola terminada.
- Credencial de las pistas añadidas.
- Cableado del plugin: `setContinuation`, ciclo de vida y `afterSequence`.
- Política (primer plano), margen de caducidad y deduplicación.

JUnit y Vitest sin cambios: no se tocó ni Android ni JS.

**Revisión de la fase 4 (2026-12-12).** Seis hallazgos, todos confirmados en el código y
corregidos. Cada uno tiene un test que falla sin el arreglo (comprobado por mutación):

- **Alto: reanudar a mano no cerraba la espera del final.** El plazo de 60 s quedaba vencido para
  siempre y el relleno no volvía a pedirse. Ahora, como Android con cualquier estado distinto de
  `ENDED`, salir del final borra el plazo y su temporizador. Pasa en `loadActive`, `seekTo`,
  `resetDecks` y `setRepeat`.
- **Medio: un `setRepeat` durante la espera del final daba un falso «playing» sin audio.** Si la
  cola sigue con intención de sonar, ahora salta a la siguiente pista (con `all`, la primera). Si
  no, queda en pausa como antes.
- **Medio: la credencial del stream se elegía una vez, al cargar.** Ahora se resuelve en cada
  petición del loader, como el `ResolvingDataSource` de Android. `NativeStreamCredentials` guarda,
  solo en memoria y sin describirse, el bearer de sesión por origen y el token de continuación.
  Solo se envía a orígenes de confianza.
- **Bajo: el reloj monótono no contaba el tiempo dormido.** Ahora usa
  `clock_gettime_nsec_np(CLOCK_MONOTONIC)`, que sí lo cuenta, como `elapsedRealtime`. Nada
  dependía de `systemUptime`: el audio se programa con host time. El test solo detecta la
  regresión si la máquina ha dormido desde el arranque.
- **Bajo: una redirección sin petición original se seguía.** Ahora no se sigue, como en los demás
  loaders.
- **Bajo: el stub de los tests copiaba `Authorization` en la redirección.** Ahora la quita, como
  `URLSession`, así que el test comprueba de verdad que se restaura dentro del mismo origen.

XCTest: 282 tests en verde.

**Prueba en simulador (pendiente, Diego).** Network Link Conditioner no se puede automatizar.

1. Instalar Additional Tools for Xcode y activar Network Link Conditioner en el Mac. El simulador
   usa la red del Mac.
2. Build de desarrollo (`cd app/listen && npm run build:cap:debug`, `npm run cap:ios`). Desde el
   corte el motor nativo es el único en iOS.
   Ejecutar en `Crate iPhone 13 iOS 18.2`.
3. Iniciar una radio de artista y pasar la app a segundo plano (Device > Home, ⇧⌘H).
4. Dejarla sonar al menos 30 min, mejor 2 h.
   - Esperado: la cola crece sola, sin cortes.
   - Esperado: en Safari > Desarrollo la WebView no hace peticiones a `/api/playback/continuation`
     mientras está en segundo plano.
5. Durante la reproducción, activar el perfil «100% Loss» 60 s y volver a «Wi-Fi».
   - Esperado: la pista cargada sigue sonando.
   - Esperado: el relleno reintenta y la cola sigue creciendo cuando vuelve la red.
6. Volver a primer plano.
   - Esperado: la cola de la UI muestra las pistas añadidas (`getAppendedTracks`).
   - Esperado: el historial tiene una escucha por pista sonada, sin duplicados.
7. Anotar aquí el resultado (fecha, build y desviaciones).

Resultado:

### Tarea 4.3: corte — el motor nativo sustituye al web en iOS

Diseño §8.3. Un solo commit de corte tras 4.1 y 4.2 verdes.

- `isNativePlayerAvailable()` true siempre en iOS; borrar `VITE_IOS_NATIVE_PLAYER` y su
  comprobación de release.
- Borrar `CrateMediaSessionPlugin.swift`, su registro y el camino iOS de
  `src/lib/native-media-session.ts`. Las piezas reutilizadas (`MediaSessionInterruptionState`,
  `MediaSessionArtworkState`, `AudioSessionActivationState`, `ArtworkDownsampler`) se mueven a
  `Playback/` con sus tests.
- Borrar las ramas de iOS del camino web: localizar con
  `tgrep -n "isIosRuntime\|isIOS\|ios" app/listen/src/lib/gapless-* app/listen/src/lib/mobile-audio-mode.ts app/listen/src/contexts`
  y decidir rama a rama; lo que solo existía para iOS se borra junto con sus tests. Lo compartido con
  Android web-fallback o con la PWA se queda.
- `build-ios.yml`: quitar del paso de contratos los tests JS que desaparezcan.
- **Verificación:** Vitest de Listen completo, `xcodebuild test`, build de simulador; en simulador,
  arranque en frío, álbum, radio, offline con modo avión y reanudación tras kill con el motor
  nativo como único camino.

**Estado (2026-12-12).** Hecha en un commit local de corte. Queda la prueba manual en simulador
(ver «Cierre de la fase 4»).

- **Gating.** `isNativePlayerAvailable()` es true en iOS siempre que el shell registre
  `CrateNativePlayback`. Un shell sin el plugin no tiene motor nativo, pero no existe: el bundle
  JS va con su shell. `VITE_IOS_NATIVE_PLAYER` desaparece del runtime, de `vite-env.d.ts`, de
  sus tests y de `assert-release-mobile-config.mjs`, que vuelve a su versión anterior al flag
  (sin `releaseMobileEnv` ni `loadEnv`). Android no cambia.
- **Swift borrado.** `CrateMediaSessionPlugin.swift`, su registro en `BridgeViewController`,
  `CrateMediaSessionPluginTests` (7 tests) y `RemoteCommandConfigurationTests` (1 test). Este
  último comprobaba que el plugin viejo configuraba los comandos remotos al cargar; el motor
  nativo los registra al reclamar la sesión y ya lo cubre `NowPlayingControllerTests`.
- **Swift movido a `Playback/`, con los tipos renombrados sin el prefijo del plugin borrado.**
  Los cuatro los usa el motor:
  - `MediaSessionInterruptionState` y `AudioSessionActivationState` (mismo fichero, como antes),
    desde `AudioSessionCoordinator`.
  - `MediaSessionArtworkState`, desde `NowPlayingController`.
  - `ArtworkDownsampler`, desde `NowPlayingController`.
    Sus tests siguen en `AppTests/` con los nombres nuevos.
- **Salida de audio en iOS.** El menú de salida pedía capacidades y ruta actual al plugin viejo;
  sin él, el destino AirPlay quedaba no disponible. Ahora:
  - Las capacidades de iOS son fijas en JS (selector de rutas sí, conmutador de Android no).
  - `getCurrentRoute` es un método nuevo de `CrateNativePlayback` en `iosMethods` (fixtures,
    Vitest y XCTest). El contrato de Android no cambia. El nombre de la ruta es el del sistema;
    si no hay, JS usa su texto por defecto.
  - Desviación: iOS no emite `routeChanged`. El menú relee la ruta al abrirse y al recuperar el
    foco la ventana; con el menú abierto no se actualiza solo al cambiar de salida.
- **JS borrado.** `src/lib/native-media-session.ts` y su test: con el motor nativo en Android e
  iOS ya no lo usaba nadie. Con él se van, en `use-media-session.ts`, el listener de `control`,
  la marca de intención de reproducir y el envío de Now Playing al plugin, y en
  `use-player-transport-controls.ts` las llamadas a `cancelNativeMediaSessionResume` y
  `markNativeMediaSessionPlayingIntent`, junto con `PlayerPauseOptions.preserveNativeResume`.
  En Android esas llamadas ya no tenían efecto: `cancelPendingResume` es un no-op en
  `CrateMediaSessionPlugin.java` y el resto se saltaba con el motor nativo. Se borran sus tests
  (2 de interrupción en `use-media-session.test.tsx`, uno de motor nativo que ya cubre el de
  shells nativos, y 3 de intención en `use-player-queue-actions.test.ts`).
- **JS que se queda.** `native-media-session-bridge.ts` queda solo con el enrutado de salida de
  Android (`getOutputCapabilities`, `getCurrentRoute`, `showSystemOutputSwitcher`,
  `routeChanged`); `CrateMediaSessionPlugin.java` no cambia.
- **Ramas de iOS del camino web: ninguna se borra.** Todas son de `isIosRuntime` o
  `isIosBrowser`, que incluyen la PWA en Safari de iOS, y esa sigue en el motor web:
  - `mobile-audio-mode.ts` (`isMobileAudioRuntime`) y sus usos en `gapless-player.ts`
    (`persistentHTML5Audio`, `loadLimit`) y `player-smart-transition.ts`.
  - `use-media-session.ts`: acciones de la Media Session web sin saltos de 10 s en Safari de
    iOS.
  - `offline-assets.ts` (límite de almacenamiento de Safari), `capacitor-init.ts` (altura del
    viewport y teclado), `gapless-player-audio-recovery.ts` (estado `interrupted` de WebKit, que
    también afecta a Tauri en macOS).
  - `playback-qoe.ts` y `listen-device.ts` usan `isIosNative` para telemetría e identidad, no
    para el motor.
    El refill y el tracker de escuchas de JS tampoco eran solo de iOS: el tracker sigue
    reportando las colas de JS en iOS (tarea 4.1) y el refill lo usan web, Tauri y las colas de JS.
- **CI.** `build-ios.yml` deja de pasar `native-media-session.test.ts` al paso de contratos y
  pasa `native-output-router.test.ts` y `native-playback-contract.test.ts`. `build-android.yml`
  también lo pasaba y se quita. No se ejecutó ningún workflow.
- **Documentación.** `smart-mix-operations.md` apuntaba al plugin borrado en su lista de fuentes;
  ahora apunta a `Playback/CrateNativePlaybackPlugin.swift`. Los pasos manuales de las tareas 3.4
  y 4.2 ya no usan el flag.

### Cierre de la fase 4

**Estado (2026-12-12).** Las tareas 4.1 a 4.3 están hechas en commits locales. El motor nativo es
el único camino de reproducción en iOS. Quedan las pruebas manuales en simulador de las tareas 3.4,
4.2 y 4.3, que hace Diego, y las filas de dispositivo D-08 y D-09.

Comprobaciones (suite completa, una vez al final):

| Comprobación                                    | Resultado                                                  |
| ----------------------------------------------- | ---------------------------------------------------------- |
| XCTest (`xcodebuild test`, iOS 18.2)            | 276 tests (282 antes: −8 del plugin viejo, +2 de la ruta)  |
| Vitest de Listen                                | 4.603 tests pasan, 4 se saltan                             |
| Escritorio (typecheck y Vitest)                 | 95 tests                                                   |
| typecheck, lint, i18n:check y Prettier          | En verde                                                   |
| `build` y `check:bundle`                        | 228.337 bytes gzip de JS inicial (presupuesto 307.200)     |
| Tests de scripts (`node --test`)                | 20 tests                                                   |
| JUnit (`testDebugUnitTest`, fixtures cambiados) | 530 tests                                                  |
| Build de simulador Debug y Release              | En verde (Release con `CRATE_ALLOW_DEFAULT_CAST_RECEIVER`) |
| Arranque en frío en `Crate iPhone 13 iOS 18.2`  | Sin cierre; pantalla de servidor y plugin cargado          |

El agente no pudo probar en simulador lo que necesita un servidor con sesión, el modo avión ni
matar la app con música sonando.

**Prueba manual en simulador (pendiente, Diego).** Con el motor nativo como único camino:

1. Build y sincronización: `cd app/listen && npm run build:cap:debug`, `npm run cap:ios`. En
   Xcode: esquema `App`, Debug, `Crate iPhone 13 iOS 18.2`.
2. **Arranque en frío.** Borrar la app del simulador, instalarla y abrirla.
   - Esperado: sin cierre; tras iniciar sesión, la home carga.
   - Esperado: en Safari > Desarrollo, `Capacitor.isPluginAvailable("CrateNativePlayback")` es
     `true` y la WebView no pide audio.
3. **Álbum.** Reproducir un álbum de al menos 4 pistas, bloquear (⌘L) y esperar dos cambios de
   pista.
   - Esperado: relevos sin hueco; Now Playing con carátula, duración y progreso; un solo Now
     Playing y cada comando de la pantalla de bloqueo actúa una vez.
   - Esperado: el menú de salida muestra la ruta actual y abre el selector de AirPlay.
4. **Radio.** Iniciar una radio de artista y pasar la app a segundo plano (⇧⌘H) 10 min.
   - Esperado: la cola crece sola y, al volver, la UI muestra las pistas añadidas y el historial
     tiene una escucha por pista.
5. **Offline con modo avión.** Descargar un álbum, activar el perfil «100% Loss» de Network Link
   Conditioner (el simulador no tiene modo avión) y reproducirlo.
   - Esperado: suena desde el fichero local, con carátula, y no aparecen errores de red en la UI.
6. **Reanudación tras kill.** Con una pista sonando en mitad, matar la app (Device > App
   Switcher, deslizar hacia arriba) y abrirla de nuevo.
   - Esperado: la cola, la pista y la posición se restauran y play sigue donde estaba.
7. Anotar aquí el resultado (fecha, build y desviaciones).

Resultado:

**Pendiente para Diego:**

- Las pruebas manuales en simulador de las tareas 3.4 y 4.2 y la de arriba.
- Las filas de dispositivo de las fases 3 y 4, en especial D-08, D-09 y D-14.

---

## Fase 5: crossfade con planes, EQ y caché de streams

### Tarea 5.1: planes y envolvente

- `NativeTransitionPlan` (validación), `MixEnvelope` (equal-power y dj-blend),
  `NativeMixController` sin tempo ni bass. `setTransitionPlans` acepta planes `gapless` y
  `adaptive`; `beatmatch` cae a `adaptive` con `fallbackReason`.
- `getCapabilities`: `crossfade: true`.
- **Tests:** portar `NativeTransitionPlanTest`, `NativeMixControllerTest` y los casos sin tempo de
  `NativeMixLifecycleTest`; XCTest de integración con la captura de PCM comparando la envolvente con
  el plan.

**Estado (2026-12-12).** Hecha en commits locales; JS ya activaba Smart Mix por capacidades.

- **Piezas.** En `Playback/`:
  - `NativeTransitionPlan` (completo): valida como Android y `forCurrentEngine()` convierte un
    `beatmatch` en el crossfade `adaptive` de la misma ventana (ratio 1, sin bass handoff) con
    `fallbackReason: "beatmatch_unsupported"`. No es un fallback de cliente, así que
    `serverPlannedEdgesAhead` lo sigue contando. `resolve` descarta, plan a plan, los de aristas
    no adyacentes y los inválidos.
  - `MixEnvelope`: equal-power, dj-blend y staging con la misma matemática que
    `NativeMixAudioProcessor`. Como en Android, dj-blend solo se aplica a un beatmatch
    enganchado, así que hasta la fase 6 no suena.
  - `NativeMixTrigger` y `NativeMixState`: portados sin el preroll de beatmatch.
  - `NativeMixController`: la ejecución de una transición (envolventes, relevo en
    `handoffProgress`, completado, cancelación, estancamiento de 3 s, fallos y falta de búfer de un
    deck). Deja siempre un único deck audible sin envolvente.
- **Envolvente en el tap.** `DeckTapParameters` publica la envolvente con un seqlock sobre
  atómicos C: el tap la toma solo si lee la misma secuencia par antes y después, y si no, espera
  al bloque siguiente. No reserva memoria ni usa locks. El progreso vuelve etiquetado con su
  secuencia, para que el 1 de una envolvente anterior no complete la nueva.
  - La envolvente empieza en un tiempo de item. Se ancla en el primer bloque con `timeRange`
    válido y después avanza por frames de salida, así que el jitter de ±6 ms solo afecta al ancla.
    Solo vale a rate 1; la fase 6 tiene que escalarlo por el rate.
  - Hallazgo de la prueba de integración: un deck arrancado con `atHostTime` renderiza primero un
    bloque de cebado y después unos 260 ms de audio anterior a su cue. El tap mantiene el progreso
    en 0 hasta su tiempo de inicio, así que ese audio queda en silencio en el deck entrante. La
    primera versión anclaba el cebado en 0 y adelantaba 340 ms la mezcla; la prueba lo detectó.
  - Al quitar la envolvente, el tap mantiene el nivel y vuelve a la ganancia en el bloque
    siguiente.
- **Coordinador.** Un ticker (20 ms durante la mezcla, hasta 1 s antes) evalúa el plan de la
  arista actual con `NativeMixTrigger`. Si no hay plan, usa un crossfade de `crossfadeMs` con
  `missing_plan`.
  - Antes de la mezcla, el standby se coloca en el `incomingCueMs` del plan. La mezcla no
    empieza hasta que termina ese seek.
  - El entrante arranca por `atHostTime` 500 ms después (`mixStartLeadMs`). La envolvente
    saliente empieza en el tiempo de item que el saliente tiene en ese instante.
  - El relevo cambia de deck activo y emite un `trackChanged` `auto`. Se emiten
    `transitionStarted`, `transitionProgress` (cada 250 ms), `transitionEnded`,
    `transitionCancelled` y `mixStateChanged`, y `getState` devuelve `mixState`.
  - Un plan solo se aplica a la arista y la revisión para las que se hizo:
    `setTransitionPlans` con una revisión antigua devuelve `accepted: false`, y una cola nueva
    o una edición que rompe la arista borra los planes.
  - Next, previous, jumpTo, seek, pause, stop, repeat one y `setCrossfadeMs(0)` cancelan la
    mezcla. Un next con el standby colocado en un cue vuelve a 0.
  - Un álbum en orden (mismo álbum y artista, la regla de Android), repeat one y una arista que
    cayó a gapless siguen con el relevo gapless. Si el plan ya no cabe, el standby vuelve a 0
    antes de armar ese relevo.
  - Se fusionan los planes que trae el relleno de la continuación.
- **Plugin.** `setTransitionPlans` responde `{accepted}`. `getCapabilities` devuelve
  `crossfade: true` y el resto sigue en `false`.
- **JS.** Sin cambios de lógica: `selectNativeSmartMixCapabilities` ya cruzaba
  `android_native_crossfade` con `engine.crossfade`, y `isNativeMixRuntime` leía la capacidad.
  Se actualizan los tests (iOS informa `crossfade: true` y el runtime de mezcla se activa tras
  `getCapabilities`) y el comentario. Decisión: no hay un `native_crossfade` neutro;
  `android_native_crossfade` sigue siendo el único flag de servidor para todos los motores.
  `ios_beatmatch` no cambia.
- **Contrato.** No hay métodos ni eventos nuevos: los fixtures ya tenían los eventos de
  transición. XCTest valida contra ellos los planes de `setQueue` y `setTransitionPlans`, el
  `mixState` y las claves de los eventos de transición. Sin cambios en JUnit.

Tests:

- `NativeTransitionPlanTests` (11): los 7 de Android, con el fixture compartido
  `transition_plans_v2.json`, más 4 de iOS.
- `MixEnvelopeTests` (14): los 7 de `NativeMixEnvelopeTest` sobre el tap a 1 kHz, más el ancla,
  el seqlock, la etiqueta del progreso y el grabador.
- `NativeMixControllerTests` (25): los casos de ejecución de `NativeMixControllerTest` y los
  casos sin tempo de `NativeMixLifecycleTest`.
- `NativeMixCoordinatorTests` (19): los casos de cola y standby de Android, más el álbum en orden,
  el transporte manual y las revisiones.
- `NativePlaybackContractFixturesTests` (+2): los planes de los fixtures y el `mixState`.
- `NativeMixIntegrationTests` (1, unos 7 s): dos `NativeDeck` reales con `DeckTapRecorder`
  ejecutan un plan de 3 s con cue entrante de 1 s. Los tiempos salen del contenido, situado en
  host time con la regresión del spike. Umbrales y medidas:

  | Medida                                         | Umbral   | Medido       | Justificación                                                                      |
  | ---------------------------------------------- | -------- | ------------ | ---------------------------------------------------------------------------------- |
  | Arranque relativo entre decks (cruces a −3 dB) | ≤ 10 ms  | −1,7 ms      | Umbral del diseño (§3); el spike midió 0,31 ms y el ancla tiene ±6 ms              |
  | Curva de cada deck frente a `MixEnvelope`      | ≤ 0,5 dB | 0,02/0,06 dB | Ventanas de 100 ms donde la ganancia esperada supera 0,1; el spike midió ≤ 0,45 dB |
  | Potencia sumada                                | ≤ 0,5 dB | 0,005 dB     | Mismo umbral del spike                                                             |

  Además comprueba el silencio antes del cue entrante, el silencio de los extremos, un relevo
  `auto` y `transitionEnded`.

Comprobado por mutación: 23 mutaciones en Swift y una en JS, cada una rompe al menos un test.
Cubren el álbum en orden, la revisión antigua, la arista ajena, next/seek/pause, el cue al
saltar, el rebobinado del fallback y antes del gapless, el beatmatch, repeat one, el relevo
único, la ejecución cancelada, el búfer antes del arranque, el seqlock, la etiqueta del
progreso, el nivel al quitar la envolvente, el ancla del cebado, la capacidad, el
estancamiento, las ediciones de cola, el arranque por host time y, en JS, que el runtime de
mezcla dependa de la capacidad y no de la plataforma. En la primera pasada sobrevivieron cuatro
mutantes; se cerraron con tres tests nuevos (Smart Mix apagado con el standby colocado, repeat
one sin fallback y ediciones de cola detrás de la arista).

| Comprobación                             | Resultado                             |
| ---------------------------------------- | ------------------------------------- |
| XCTest (`xcodebuild test`, suite entera) | 348 tests (276 antes)                 |
| Vitest afectados                         | 88 tests en 5 ficheros                |
| typecheck y lint de Listen               | En verde                              |
| JUnit                                    | Sin cambios en Android ni en fixtures |

Desviaciones respecto a Android:

- **Standby.** El coordinador prepara el standby y la cola, y el controlador solo ejecuta la
  mezcla, porque en iOS el mismo standby sirve para el gapless. Los casos de cola y standby de
  Android están en `NativeMixCoordinatorTests`.
- **Sin equivalente en iOS.** No hay margen de búfer de 1 s (AVPlayer no expone el búfer por
  delante del cue; se exige el seek completado). Tampoco hay backoff de 10 s del standby fallido
  (iOS lo recarga en la siguiente preparación) ni ducking por foco: las interrupciones pausan y
  cancelan la mezcla.
- **Falta de búfer.** Es un `bufferingChanged(true)` de un deck que ya sonaba; antes de su
  `atHostTime` no cuenta.
- **Arranque.** El entrante arranca a un host time 500 ms por delante y no con `play()`
  inmediato.
- **Rampa al quitar la envolvente.** Dura un bloque del tap (unos 86 ms), no 50 frames.
- **Planes en segundo plano.** Todavía no se piden con `fetchPlans`; solo se instalan los que
  trae el relleno.

Riesgos:

- **Lead de 500 ms.** Si en el dispositivo el tap renderiza más de 500 ms por delante, el saliente
  recogería la envolvente tarde y daría un pequeño salto (D-16).
- **Relevo y completado.** Dependen del progreso que publica el tap entrante, que va por delante
  de lo audible; el saliente se descarga cuando su tap también ha llegado al final.
- **CPU y clics.** Los clics audibles y la CPU con dos decks mezclando siguen en D-05 y D-16.

### Tarea 5.2: EQ

- `NativeEqState` de 10 bandas (32 Hz-16 kHz) con rampas, aplicado en el tap de cada deck.
- **Tests:** respuesta en frecuencia de la captura con ruido rosa frente a las ganancias; sin
  discontinuidades al cambiar la EQ.

**Estado (2026-12-12).** Hecha en un commit local.

- **Filtros.** Los de `PcmBusEqualizer`, el ecualizador que usa Android con el bus PCM: un biquad
  peaking RBJ por banda (32 Hz–16 kHz), Q 1,41 y ganancias limitadas a ±12 dB. Sin preamp ni
  limitador, como en Android. `NativeEqController` (el `Equalizer` del sistema) no se porta,
  porque Android no lo usa con el bus activo.
- **Qué ganancias se aplican.** `NativeEqState.resolve` sigue a `applyEqForCurrentTrack`:
  - las `eqGains` de la pista si las trae y, si no, las globales;
  - plano si la EQ está apagada.

  El coordinador lo aplica en `setEq`, en `setQueue` y en cada `trackChanged`, también en el
  relevo de una mezcla, y emite `eqChanged` con las claves del fixture. iOS no tiene
  `audioSessionId` y envía 0, el valor «sin sesión» de Android.

- **Publicación.** `NativeEqParameters` calcula en main los coeficientes de doce frecuencias de
  muestreo (8–192 kHz) y los publica en un doble búfer de `CrateAtomicDoubles`. Es un tipo nuevo
  del puente C11: un array de dobles atómicos relajados con barreras de liberación y adquisición.
  Una generación atómica indica la ranura viva.
  - El tap lee la cabecera y los coeficientes de su frecuencia. Solo los acepta si la generación
    no cambió durante la lectura; si cambió, lo intenta en el bloque siguiente.
  - No reserva memoria ni usa locks. Los búferes del tap se reservan al crear `DeckAudioTap`.
  - Los dos decks comparten una instancia, así que aplican la misma EQ, como el bus de Android.
- **Rampas.** El tap interpola los cinco coeficientes de cada banda muestra a muestra desde donde
  están hasta el objetivo, con una curva smoothstep, y conserva el estado del filtro.
  - Cada par `(a1, a2)` intermedio es combinación convexa de dos estables, así que el filtro sigue
    siendo estable durante la rampa.
  - Un cambio a mitad de rampa parte de los coeficientes interpolados.
  - El primer bloque de un tap aplica el objetivo directamente, sin rampa.
  - Plano y terminado, el tap filtra 100 ms más y después se salta la EQ y borra su estado.
- **JS.** La UI ya se activaba con `nativeEngine.eq` (`FullscreenPlayer`, `usePlayerBarController`
  y `PlaybackSection`) y no depende de WebAudio. Había un fallo: `useEqualizerRuntime` solo
  enviaba la curva al montar o al cambiar la EQ. En iOS la capacidad llega después, con
  `getCapabilities`, así que la EQ guardada no se aplicaba hasta tocarla. Ahora el efecto depende
  de `useNativeCapabilities().eq`. `ExtendedPlayer` se monta con `useIsDesktop` (ancho ≥ 768 px, así que
  también en iPad, en un iPhone en horizontal y en tablets Android) y sigue con
  `canUseWebAudioEffects`: ahí el botón de la EQ no aparece con el motor nativo, ni en iOS ni en
  Android. Queda como hueco conocido; arreglarlo cambia Android.
- **Contrato.** Sin métodos ni eventos nuevos: `setEq` y `eqChanged` ya estaban en los fixtures.
  `getCapabilities` devuelve `eq: true`.

Tests:

- `NativeEqTests` (18):
  - los 6 de `PcmBusEqualizerTest` sobre el tap a 48 kHz;
  - los 3 de `NativeEqControllerTest` en forma de iOS: decks que comparten parámetros, la EQ que
    sigue tras un cambio de pista y el apagado a plano;
  - 9 propios: bandas y Q, coeficientes, resolución, frecuencias, ranuras, canales, primer
    bloque, ausencia de clics y `eqChanged` frente al fixture.
- `NativeEqIntegrationTests` (2, unos 12 s), con un `NativeDeck` real y la captura del tap:

  | Medida                                                             | Umbral                       | Medido             | Justificación                                                                                                                                    |
  | ------------------------------------------------------------------ | ---------------------------- | ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
  | Respuesta con ruido rosa frente a la cascada analítica (19 puntos) | ≤ 0,25 dB                    | 0,18 dB            | Estimador H1 sobre captura y fuente alineadas a la muestra; el spike midió ≤ 0,001 dB de error de ganancia, el resto es el borde de las ventanas |
  | Bandas con ganancia (±6/±9 dB) frente a su ganancia                | ≤ 1,5 dB                     | Dentro             | Con Q 1,41 las bandas a dos octavas aún suman en torno a 1 dB                                                                                    |
  | Cuarta diferencia con 0 → +12 → −12 dB → plano durante la pista    | ≤ 1,05 × la meseta de +12 dB | 1,00 × (4,09·10⁻⁴) | Un tono limpio de amplitud A da A·(2π·f/fs)⁴; un escalón s da hasta 3s                                                                           |

- Vitest: `use-equalizer-runtime-native.test.tsx` (2) y el test de capacidades de iOS.

Comprobado por mutación: 16 mutaciones en Swift y una en JS, cada una rompe al menos un test.
Cubren coeficientes por subbloque en vez de por muestra, rampa lineal en vez de smoothstep (solo
la detecta la prueba con deck real), sin rampa, primer bloque con rampa, sin bypass, estado
compartido entre canales, Q, frecuencia de muestreo, ganancias de pista, aplicación en el cambio
de pista y en `setEq`, EQ apagada que sigue sonando, deck sin EQ, rampa mínima, capacidad, ranura
del doble búfer y, en JS, el reenvío al llegar la capacidad.

Desviaciones respecto a Android:

- **Forma de la rampa.** Android sube en dB de forma lineal y cambia los coeficientes por bloque
  de su bus. iOS los mueve muestra a muestra con smoothstep, porque un bloque del tap dura unos
  86 ms, casi toda la rampa de 80 ms. Con coeficientes por subbloque de 32 muestras la cuarta
  diferencia subía 6 veces, y con rampa lineal un 9 %. El primer bloque de una rampa sube menos
  que en Android; el test portado lo refleja.
- **Rampa mínima de 20 ms.** Android aplica `rampMs: 0` de golpe; iOS lo convierte en 20 ms para
  que nunca haya escalón.
- **Bypass.** Android se salta la banda en cuanto llega a 0 dB; iOS filtra 100 ms más antes de
  saltarse la EQ, para que no quede el resto del estado como escalón.
- **Frecuencias no publicadas.** Un tap a una frecuencia que no está entre las doce usa la más
  cercana, con las bandas algo desplazadas. Las bandas por encima del 45 % de la frecuencia de
  muestreo quedan planas (16 kHz a 32 kHz o menos).

Riesgos:

- **Clics y CPU en el iPhone.** No se pueden medir en el simulador. D-05 ya cubre la CPU con dos
  decks y EQ; D-17 cubre los clics al mover la EQ.
- **Formato del tap.** Solo se ecualiza Float32, como la ganancia. Hasta 8 canales; los demás
  pasan sin EQ.

### Tarea 5.3: caché de streams

- `NativeStreamCache` LRU de 1 GiB en Caches, misma política que `NativeStreamCache.java`. Nunca
  sirve tras 401/403.
- **Tests:** portar `NativeStreamCacheTest`; caso de revocación.

**Estado (2026-12-12).** Hecha en un commit local.

- **Política de Android.** La caché de Android no es de lectura y escritura del reproductor:
  - Solo escribe el prefetcher, con pistas enteras: la actual, la siguiente y una más en red no
    medida (`NativeStreamPrefetchPlan`).
  - Solo guarda respuestas estables: `X-Crate-Variant-Status` vacío o `ready`
    (`StableStreamResponseDataSource`), y nunca pistas de más de 250 MiB.
  - El reproductor lee de la caché lo que hay y pide el resto a la red sin escribirlo.
  - LRU de 1 GiB en el directorio de caché. Solo entran streams `http(s)`; las descargas offline
    son ficheros locales.

  iOS hace lo mismo con tres piezas en `Playback/`:
  - `NativeStreamCache`: entradas completas (fichero de audio y metadatos con longitud y tipo),
    recencia por la fecha de modificación, que cada lectura renueva. Vive en
    `Caches/crate-stream-cache`, excluida de la copia de seguridad.
  - `NativeStreamPrefetcher`: descarga una pista cada vez con un `URLSession` efímero, sin caché,
    cookies ni almacén de credenciales. Un plan nuevo cancela la descarga en curso salvo que sea
    el mismo plan. El coordinador lo pide en cada checkpoint (cambio de cola o de cursor) y cuando
    el deck activo está listo, como `schedulePrefetch`; no lo pide mientras espera la
    autorización de una cola restaurada.
  - `NativeStreamLoader`: si la caché tiene la pista entera, sirve los rangos desde disco en
    bloques de 256 KiB. Nunca escribe en la caché.

- **Claves.** `NativeStreamCacheKeys` es el port de Android: URL sin `token`, `media_ticket`,
  `access_token`, `exp`, `expires`, `signature` ni `sig`, con los parámetros ordenados y `delivery`
  incluido. En disco cada entrada se llama por el SHA-256 de la clave, así que ni la URL ni un
  token llegan al sistema de ficheros. Los metadatos solo guardan longitud y tipo.
- **401/403.** Al hacer esta tarea, Android servía lo cacheado sin preguntar al servidor: una
  pista revocada que ya estaba en caché sonaba, y el 401 solo aparecía en los rangos que faltaban.
  Eso incumplía el invariante 7 del diseño. iOS comprueba antes de servir, y Android pasó a hacer
  lo mismo en `e20989440`. Antes de servir una entrada, el loader pide `bytes=0-1` con las
  credenciales de la pista (5 s de plazo):
  - 2xx: sirve la caché. Si la longitud no coincide, son otros bytes: borra la entrada y sigue por
    red, el equivalente de «dropsACachedCopyOfDifferentBytes».
  - 401/403: falla la carga con ese estado, como un stream sin caché, y borra la entrada. Una
    pista revocada no suena desde la caché.
  - Servidor inalcanzable u otro estado: sirve la caché. Lo descargado sigue sonando sin red.
  - Android hace ya la misma comprobación (`CachedStreamAuthorizationDataSource`, una por
    apertura de una clave cacheada, 5 s de plazo).
- **Capacidad.** `getCapabilities` devuelve `streamCache: true`, como Android. JS no la usa.
- **Red no medida.** `NativeNetworkPathMonitor` expone `isUnmetered` (ni cara ni restringida por
  el modo de datos reducidos); antes de arrancar es `false`, como Android sin red activa.

Tests (`NativeStreamCacheTests`, 22):

- 10 de los 11 de `NativeStreamCacheTest`: claves (3), respuestas estables (2 de cabeceras y 3 con el
  servidor: variante en preparación, respuesta estable y copia de otra longitud) y el plan (2).
  `anExplicitKeyWins` no aplica: iOS no tiene `DataSpec.key`.
- 12 de iOS, casi todos con el servidor local de la fase 1 (`SpikeHTTPServer` gana `setHeaders` y acepta
  query):
  - desalojo LRU al llegar al límite, con una entrada usada que sobrevive;
  - 1 GiB en Caches excluido de la copia;
  - ni token ni URL en disco;
  - tope de 250 MiB (con un tope reducido);
  - una comprobación autorizada y el audio desde disco;
  - revocación: `revoke()` hace que la carga falle con 401 y borra la entrada;
  - servidor caído: la pista cacheada carga;
  - sin caché, streaming como antes y sin escritura;
  - un `NativeDeck` real suena desde la caché con el servidor parado;
  - un deck que arranca a 4 s suena con el audio de ese punto: los rangos salen del offset pedido;
  - el coordinador planifica actual y siguiente (y una más en red no medida), salta ficheros
    offline y cancela al cerrar;
  - el coordinador no planifica con una cola restaurada pendiente de autorización.

Comprobado por mutación: 22 mutaciones en Swift, cada una rompe al menos un test. Cubren el 401
aceptado, la copia revocada que se queda, servir sin comprobar, fallar sin red, la longitud
distinta, el offset de los bloques, los parámetros volátiles, el orden de la query, la variante
inestable, el tope de tamaño, el LRU sin renovar, el desalojo, la copia de seguridad, la red no
medida (plan y coordinador), el plan con autorización pendiente, el plan en el checkpoint, el
cierre, el deck sin caché, el prefetch sin credenciales y la capacidad. En la primera pasada
sobrevivieron el offset (se añadió el test del arranque a 4 s) y cada uno de los dos topes de
tamaño por separado, porque se cubren entre sí (en cabeceras y al escribir); quitarlos juntos
rompe el test.

Desviaciones respecto a Android:

- **Frecuencia de la comprobación.** Las dos plataformas comprueban con el servidor antes de
  servir la caché. iOS lo hace una vez por pista (por loader). Android la repite en cada seek,
  porque Media3 reabre el `DataSource` en cada uno.
- La caché guarda solo pistas enteras, no tramos sueltos. En Android el reproductor puede
  aprovechar tramos de una descarga cortada; en iOS una descarga cortada no deja nada.
- La recencia del LRU es la fecha de modificación del fichero, no el índice de `SimpleCache`.

Riesgos:

- Con una red que responde muy despacio, la comprobación espera hasta 5 s antes de servir la
  caché.
- Una revocación a mitad de una pista ya autorizada no corta el audio servido desde disco, igual
  que el audio ya en el búfer de un stream.

### Cierre de la fase 5

**Estado (2026-12-12).** Las tareas 5.1 a 5.3 están hechas en commits locales. `getCapabilities`
de iOS devuelve `crossfade`, `eq` y `streamCache` a `true`; `beatmatch`, `bassHandoff` y
`nativePlayReporting` siguen a `false`. Quedan la prueba manual en simulador y las filas de
dispositivo D-05, D-16 y D-17.

Comprobaciones (suite completa, una vez al final):

| Comprobación                           | Resultado                                                                 |
| -------------------------------------- | ------------------------------------------------------------------------- |
| XCTest (`xcodebuild test`, iOS 18.2)   | 390 tests en verde (348 tras 5.1; +20 de EQ, +22 de caché)                |
| Vitest de Listen                       | 4.606 tests pasan, 4 se saltan (559 ficheros)                             |
| typecheck, lint e i18n:check de Listen | En verde                                                                  |
| `build` y `check:bundle`               | 228.333 bytes gzip de JS inicial (presupuesto 307.200)                    |
| Escritorio (typecheck y Vitest)        | 95 tests                                                                  |
| JUnit (`testDebugUnitTest`)            | 537 tests en verde, con la comprobación de caché de Android (`e20989440`) |
| Build de simulador Debug               | En verde                                                                  |

**Revisión de la fase 5 (2026-12-12).** Ocho hallazgos, todos confirmados en el código: siete
arreglos y dos huecos de test. Cada arreglo tiene un test que falla sin él: de 15 mutaciones
sobreviven solo la de la prueba de carga de la EQ (abajo); otras dos sobrevivían en la primera
pasada y se cerraron endureciendo los tests.

- **Medio: la mezcla perdía la arista frente al relevo gapless.** `armHandoffIfNeeded` armaba el
  relevo 2 s antes del final aunque hubiera una mezcla pendiente. Con un plan de menos de unos
  1,4 s la mezcla ya no arrancaba. Con un standby listo tarde y `incomingCueMs > 0`, el relevo y
  el trigger se disputaban el cue (0 y el cue, una y otra vez) hasta el fallback. Ahora, mientras
  hay un plan pendiente para la arista, el relevo no se arma ni rebobina. El trigger decide, y en
  su fallback rebobina a 0 y arma el relevo. 4 tests en `NativeMixCoordinatorTests`.
- **Medio: el prefetcher repetía cada 30 s lo que no podía cachear.** Ahora recuerda, hasta que
  cambia la revisión de la cola, los 401/403, las pistas por encima del tope y las respuestas sin
  longitud total. Una variante en preparación se reintenta con backoff: 60 s, doblando hasta
  15 min.
- **Bajo: restos de una ejecución cortada.** Al abrir la caché se borran los `.part` y los
  ficheros de datos o metadatos sin pareja, y se desaloja hasta el límite.
- **Bajo: bytes de dos versiones.** El loader abre el fichero cacheado una vez, al pasar la
  comprobación, y lee todos los bloques de ese descriptor.
- **Bajo: respuestas truncadas.** El prefetcher no guarda una respuesta sin longitud total
  conocida. La comprobación trata una longitud desconocida (`bytes 0-1/*`) como otros bytes:
  borra la copia y va por red.
- **Bajo: capacidad.** `streamCache` solo es `true` si la caché se pudo abrir.
- **Bajo: índices de la transición.** Insertar, borrar o mover pistas delante de la arista que
  se mezcla corrige `outgoingIndex` e `incomingIndex` de los eventos de transición.
- **Huecos de test.**
  - Comprobación sin respuesta: el servidor acepta la conexión y no contesta. El plazo es
    inyectable y la copia suena tras 0,5 s.
  - Prueba de carga de la EQ: un hilo publica 200.000 veces mientras otro renderiza. Es solo de
    humo: la mutación que quita la segunda lectura de la generación sobrevive, porque la carrera
    es demasiado estrecha para provocarla. La garantía sigue siendo el argumento del doble búfer.

`SpikeHTTPServer` gana tres comportamientos por fichero: no contestar, respuesta sin
`Content-Length` y `Content-Range` sin total.

XCTest completo: 404 tests en verde (390 antes; +5 de mezcla, +1 de EQ y +8 de caché).

**Prueba manual en simulador (pendiente, Diego).**

1. Build y sincronización: `cd app/listen && npm run build:cap:debug`, `npm run cap:ios`. En
   Xcode: esquema `App`, Debug, `Crate iPhone 13 iOS 18.2`. Iniciar sesión en un servidor con el
   flag `android_native_crossfade` activo.
2. **Crossfade con Smart Mix.** Activar Smart Mix con un crossfade de 6–8 s y lanzar una radio de
   artista (pistas de álbumes distintos).
   - Esperado: en cada cambio de pista, la saliente baja mientras la entrante sube, sin hueco ni
     salto de volumen; la UI muestra la transición y después la pista nueva una sola vez.
   - Esperado: un álbum en orden sigue sin mezcla (gapless).
   - Esperado: pausa, seek y siguiente a mitad de una mezcla la cancelan y dejan una sola pista
     sonando.
3. **EQ.** Con una pista sonando, abrir el ecualizador desde el reproductor a pantalla completa.
   - Esperado: el panel está disponible (antes no lo estaba en iOS).
   - Esperado: subir 32–125 Hz a +12 dB cambia el sonido de forma clara, y bajar 4–16 kHz lo
     apaga; el cambio entra en unos 80 ms, sin clics en los auriculares del Mac.
   - Esperado: apagar la EQ vuelve al sonido plano y al reabrir la app la EQ guardada se aplica
     sin tocarla.
   - Esperado: durante un crossfade de Smart Mix las dos pistas suenan con la misma EQ.
4. **Caché.** Reproducir un álbum online al menos hasta la mitad de la primera pista (el
   prefetcher descarga la actual y la siguiente). Activar el perfil «100% Loss» de Network Link
   Conditioner y volver a reproducir la primera pista desde el principio; después la segunda.
   - Esperado: las dos suenan enteras sin red, como en Android. Con «100% Loss» la ruta de red
     sigue activa, así que cada pista arranca tras unos 5 s, el plazo de la comprobación con el
     servidor.
   - Esperado: en una red no medida (la Wi-Fi del Mac) también se precarga la tercera; la cuarta
     falla como cualquier stream sin red.
   - Esperado: con la red de vuelta, revocar la sesión en el servidor y reproducir de nuevo la
     primera pista: no suena desde la caché, falla con 401 como un stream sin caché.
5. Anotar aquí el resultado (fecha, build y desviaciones).

Resultado:

**Pendiente para Diego:**

- La prueba manual de arriba y las de las fases 3 y 4.
- Las filas de dispositivo de la fase 5: D-05 (CPU con dos decks y EQ), D-16 (clics del
  crossfade), D-17 (clics de la EQ) y D-18 (comprobación de caché en Android).

---

## Fase 6: beatmatch y bass handoff

- Tempo con `incomingTempoRatio`, arranque con `beatPhaseOffsetMs` vía `atHostTime`, bass handoff
  con el biquad del tap. Solo con `ios_beatmatch_enabled` y la capacidad del servidor.
- `getCapabilities`: `beatmatch`, `bassHandoff`.
- **Tests:** portar los casos de beatmatch de `NativeMixControllerTest` y `NativeMixLifecycleTest`;
  batería de transiciones de referencia en simulador con los umbrales del diseño. Añadir D-10.

### Estado de la fase 6

**Estado (2026-12-13).** Hecha en commits locales. `getCapabilities` de iOS devuelve `beatmatch` y
`bassHandoff` a `true`; solo `nativePlayReporting` sigue a `false`.

- **Semántica de Android.** El controlador porta el beatmatch de `NativeMixController.java`:
  - **Cues** (`NativeTransitionPlan`): `startIncomingCueMs = incomingCueMs + round(beatPhaseOffsetMs × ratio)`;
    `prepareIncomingCueMs` queda 1.000 ms de reloj antes, a la velocidad del entrante;
    `withPrerollRoom` retrasa los dos cues si no cabe ese margen. El coordinador aplica
    `withPrerollRoom` a cada plan pendiente, como `pendingTransitionPlan`.
  - **Preroll.** Entre 2,5 s y 50 ms antes del cue, con el standby en el cue de preparación, el
    entrante arranca muteado a `incomingTempoRatio` en el host time en que su cue de inicio
    coincide con el cue saliente. Mientras dura, el ticker va cada 20 ms y mide la fase.
  - **Enganche.** Al llegar el trigger, el beatmatch se engancha solo con 3 muestras o más y la
    mediana de las 9 últimas dentro de 10 ms. Enganchado: tempo, dj-blend si el plan lo pide y
    bass handoff si es `balanced`; la envolvente entrante dura `round(durationMs × ratio)` de
    tiempo de item. Si no engancha, el entrante vuelve a rate 1 y la misma ventana suena como
    crossfade equal-power, sin graves ni dj-blend. `mixState` dice `beatmatch` solo enganchado.
  - **Tempo.** La mezcla no toca el rate. Al completar, o al cancelar tras el relevo, la pista
    nueva se queda en el ratio y el coordinador lo lleva a 1 en 4 s, con pasos de 500 ms
    (`startTempoRestore`). Cancelar antes del relevo descarga el entrante.
  - **Bass handoff** (`DeckBassHandoff`, port de `BassHandoffFilter`): low shelf RBJ a 150 Hz con
    S = 1 y −24 dB. Los dos decks cruzan sus cortes en el 12,5 % de la mezcla centrado en
    `handoffProgress`, con coseno alzado, y los coeficientes se recalculan cada 10 ms. Al quitar
    la envolvente a mitad de corte, el corte vuelve a 0 dB en 100 ms, el filtro sigue 50 ms y se
    salta. En el tap va después de la EQ, la ganancia y la envolvente, con estado por canal
    reservado al crear el tap. Sus parámetros (`handoffAt`, NaN para ninguno, y el rate) viajan
    en el seqlock de la envolvente. El tap no reserva memoria ni usa locks.
  - **Fallbacks.** Un plan `beatmatch` que no engancha no lleva `fallbackReason` nativo, como en
    Android: solo cambia `mixState`. `forCurrentEngine(supportsBeatmatch: false)` conserva la
    conversión a `adaptive` con `beatmatch_unsupported` para un motor sin tempo, pero iOS ya no
    la usa (`engineSupportsBeatmatch`).
- **Envolvente y rate.** El tap avanza la envolvente `rate / sampleRate` de tiempo de item por frame
  de salida (el rate se publica con la envolvente), así que la duración se expresa en tiempo de
  item como en Android, cuyo procesador cuenta frames de entrada antes de Sonic. Cierra la nota
  de la tarea 5.1.
- **Arranque y fase.**
  - `NativeDeck.setRate` mueve `defaultRate` y, si suena, `rate`. `unload` vuelve a 1.
  - El arranque usa la corrección de `NativeStartSchedule` (fase 1).
  - `hostTime(ofItemMs:)` e `itemMs(atHostTime:)` devuelven tiempo de contenido: con
    `.timeDomain` a rate ≠ 1 restan el adelanto de 8 ms del contenido sobre el timebase. A rate
    1 y con `.spectral` no cambian.
  - La fase se mide con los dos timebases en el mismo host time.
- **Algoritmo de time-stretch (D-05): `.spectral`.** Es una sola constante,
  `NativeStartSchedule.stretchAlgorithm`, que usan todos los decks. Motivo, con la batería de
  abajo:
  - `.timeDomain` queda dentro del umbral, pero con 1,6 ms de margen a 0,952 (medianas de −8,2 y
    −8,4 ms, máximo 10,3 ms).
  - `.timeDomain` además pierde 1,2–1,7 dB a 55 Hz en el deck estirado.
  - `.spectral` deja la fase en ±4 ms (máximo 5,4 ms) y no cambia el nivel.
  - Contra: `.spectral` procesa también a rate 1, así que añade CPU y unos 7 ms de latencia,
    iguales en los dos decks, a toda la reproducción. Las pruebas de integración de gapless, EQ,
    crossfade y caché pasan igual con él.
  - Si D-05 muestra que el iPhone 13 no lo aguanta, se cambia la constante a `.timeDomain`; la
    batería sigue en verde con él.
- **Gating.** Sin cambios en JS. Con el flag apagado, quien garantiza que iOS no reciba planes
  `beatmatch` es el planificador del servidor, por petición:
  - `selectNativeSmartMixCapabilities` ya exigía en iOS `ios_beatmatch` (de
    `CRATE_IOS_BEATMATCH_ENABLED`) más la capacidad del motor, y `native_bass_handoff` para los
    graves.
  - JS manda `allowBeatmatch` con ese valor en cada petición de planes (`smart-mix.ts`), y la
    continuación nativa lo recibe en `setContinuation` (`native-playback-engine.ts`) y lo reenvía
    en cada relleno.
  - Con `allowBeatmatch: false`, el planificador devuelve `adaptive` con `fallbackReason`
    (`_beatmatch_fallback_reason` en `smart_mix/planner.py`) y la evaluación rechaza un
    `beatmatch` (`beatmatch_not_allowed`).
  - El motor ya no convierte planes `beatmatch` por su cuenta: no conoce el flag del servidor.
  - Android no cambia.
  - Se actualiza el fixture de capacidades de iOS en `native-playback-runtime.test.ts`.
- **Contrato.** Sin métodos ni eventos nuevos; JUnit no se toca.

Tests:

- `NativeBeatmatchControllerTests` (26): los casos de beatmatch de `NativeMixLifecycleTest`
  (`NativeMixControllerTest` no tiene ninguno) más los de iOS. Sin equivalente:
  - `theHeldStartUsesTheMedianOfItsEstimates`: iOS programa una vez desde el timebase.
  - `aPrerollRebuffersTheHeldDeckAtItsTempoRatio`: son ticks de ExoPlayer; se cubre el orden
    mute, tempo y arranque.
  - `aDeckThatCannotChangeSpeedDoesNotPreroll`: el rate de AVPlayer no falla; la negativa de iOS
    es no poder programar el arranque.
- `NativeTransitionPlanTests` (+3): cues, `withPrerollRoom` y el motor que conserva el beatmatch.
- `NativeMixCoordinatorTests` (+5: seis de beatmatch, uno de ellos reescrito): preroll en el cue de preparación, enganche
  con ticks de 20 ms, rampa de tempo y su corte al cambiar de pista, pausa durante el preroll,
  preroll desfasado, beatmatch sin margen y cues desplazados por `withPrerollRoom`.
- `DeckBassHandoffTests` (15): los 8 de `BassHandoffFilterTest`, el caso de graves de
  `NativeMixAudioProcessorTest` y 6 de iOS (envolvente sin graves, liberación al quitarla, canales
  entrelazados, envolvente a rate 1,04, límites del cruce y corte que sigue la mezcla dentro de un
  bloque largo).
- `DeckAudioTapTests` (+2): adelanto del contenido y algoritmo de todos los decks.
- Ajustados a la fase 6: plugin, fixtures de contrato y el test del controlador que ya no pasa
  por `forCurrentEngine()`.
- `NativeBeatmatchIntegrationTests` (1 + 1 opcional, unos 45 s): la batería de abajo.

**Batería de transiciones de referencia** (simulador `Crate iPhone 13 iOS 18.2`, Xcode 27.2,
M4 Pro). Cuatro transiciones por el coordinador y dos `NativeDeck` reales contra el servidor local
de la fase 1. Pistas generadas en el test, de 14 s: clics de 5 ms a 3 kHz en cada pulso sobre
55 Hz y 700 Hz. Planes de 4 s con cue saliente a 6 s y entrante a 2 s:

| Caso      | Ratio | Offset | Curva       | Graves                                |
| --------- | ----- | ------ | ----------- | ------------------------------------- |
| 120 → 126 | 0,952 | 0 ms   | equal-power | `balanced` en 0,5                     |
| 126 → 120 | 1,05  | 40 ms  | dj-blend    | `balanced` en 0,5                     |
| 120 → 120 | 1     | 20 ms  | equal-power | `balanced` en 0,5 (desde la revisión) |
| 120 → 126 | 0,952 | 100 ms | dj-blend    | `balanced` en 0,35                    |

Método, basado en el contenido como en el spike (§2):

- Clics detectados en la captura de cada tap, filtrada con un paso alto a 1,5 kHz y situada en
  host time con la regresión de los callbacks.
- Fase: cada clic entrante contra donde lo pone el plan. El ítem `startIncomingCueMs` suena con el
  ítem `outgoingCueMs` saliente y el entrante avanza `ratio` veces más rápido; los clics salientes
  sitúan su ítem en host time.
- Envolvente y graves: nivel a 700 Hz y 55 Hz (Goertzel, ventanas de 100 y 200 ms) frente a
  `MixEnvelope` y frente a la envolvente por la ganancia analítica del shelf al corte del plan.
  - Cada curva se cuadra antes con el desplazamiento (±100 ms) que mejor la ajusta. Por eso estas
    medidas no ven el desfase entre decks; lo mide aparte el cruce de los graves.
  - El deck estirado se mide contra su propio nivel justo después de la mezcla.
  - Los decks a rate 1 se comprueban en todas las ventanas; el estirado, en la mediana.
- Desfase entre envolventes, sin desplazamientos ajustados:
  - Cruce de los graves: el momento en que el nivel a 55 Hz de cada deck pasa por el corte medio
    (−12 dB). Cada tap lo calcula con su propio progreso, así que en los dos decks debe caer a la
    vez (`bothDecksSwapAtTheSameMoment` de Android). Desde la revisión, cada cruce se compara con
    el del mismo modelo de ventana (véase «Revisión de la fase 6»).
  - Cruces a 700 Hz por 0,5: solo informativos. Con esa pendiente, 0,26 dB de error de nivel mueven
    el cruce unos 40 ms.

Solo la fase tiene umbral del diseño (§3). Los demás umbrales son propios de esta batería; los de
la revisión están en «Revisión de la fase 6».

Resultados con `.spectral` (dos ejecuciones; el peor valor de las dos). Umbral: (D) del diseño,
(P) propio de la batería:

| Medida                                   | Umbral        | 120→126          | 126→120          | 120→120        | 120→126 dj       |
| ---------------------------------------- | ------------- | ---------------- | ---------------- | -------------- | ---------------- |
| Beatmatch enganchado                     | sí            | sí               | sí               | sí             | sí               |
| Fase, mediana                            | ≤ 10 ms (D)   | −3,6 ms          | 3,5 ms           | 0,5 ms         | −4,0 ms          |
| Fase, máximo                             | informativo   | 4,7 ms           | 4,8 ms           | 0,8 ms         | 5,4 ms           |
| Fase según los timebases (preroll)       | informativo   | −3,0 ms          | 2,9 ms           | 0,0 ms         | −3,0 ms          |
| Envolvente saliente, peor ventana        | ≤ 1 dB (P)    | 0,20 dB          | 0,14 dB          | 0,12 dB        | 0,18 dB          |
| Envolvente entrante, mediana (peor)      | ≤ 0,5 dB (P)  | 0,03 (0,64) dB   | 0,19 (0,95) dB   | 0,01 (0,07) dB | 0,09 (0,14) dB   |
| Potencia sumada a 700 Hz, mediana (peor) | ≤ 0,25 dB (P) | 0,02 (0,07) dB   | 0,08 (0,39) dB   | 0,01 (0,03) dB | 0,04 (0,10) dB   |
| Graves saliente, peor ventana            | ≤ 2,5 dB (P)  | 1,29 dB          | 0,56 dB          | 0,15 dB        | 0,94 dB          |
| Graves entrante, mediana (peor)          | ≤ 1,25 dB (P) | 0,03 (2,42) dB   | 0,07 (1,26) dB   | 0,03 (0,18) dB | 0,04 (0,79) dB   |
| Potencia de graves, mediana (peor)       | ≤ 0,5 dB (P)  | 0,04 (1,90) dB   | 0,05 (0,31) dB   | 0,03 (0,05) dB | 0,06 (0,34) dB   |
| Corte antes / después del cruce          | ≤ −15 dB (P)  | −22,6 / −23,0 dB | −22,8 / −22,9 dB | —              | −22,5 / −22,8 dB |

Las peores ventanas de los graves están en el propio cruce, donde la ventana de 200 ms promedia
un corte que cambia cada 10 ms.

Cruce de los graves, entrante menos saliente, en cinco ejecuciones antes de la revisión, sin
corregir el sesgo de la ventana (por eso valían −5 a −11 ms; véase la revisión):

| Caso       | Ejecuciones                           |
| ---------- | ------------------------------------- |
| 120→126    | −8,0, −7,1, −6,0, −6,8 y −6,2 ms      |
| 126→120    | −6,3, −5,0, −6,9, **−10,6** y −9,6 ms |
| 120→126 dj | −6,1, −7,3, −8,6, −6,5 y −8,9 ms      |

Los cruces a 700 Hz dieron entre 1 y 89 ms (informativos, véase arriba).

Ejecución que no pasó los umbrales de las peores ventanas, antes de cambiarlos a la mediana (caso
126→120 con `.spectral`): envolvente entrante 2,04 dB en la peor ventana, graves entrantes 3,98
dB, potencia de graves 1,63 dB y desplazamiento ajustado entre decks de −34 ms. Las medianas de esa
ejecución quedaban en 0,19 dB (envolvente) y 0,17 dB (graves).

Con `.timeDomain` (`TEST_RUNNER_CRATE_BEATMATCH_BOTH_ALGORITHMS=1`, una ejecución):

| Caso       | Mediana | Máximo  | Pérdida a 55 Hz |
| ---------- | ------- | ------- | --------------- |
| 120→126    | −8,2 ms | 9,0 ms  | −1,3 dB         |
| 126→120    | −3,5 ms | 4,2 ms  | −1,2 dB         |
| 120→120    | 1,1 ms  | 1,5 ms  | —               |
| 120→126 dj | −8,4 ms | 10,3 ms | −1,3 dB         |

- La medida por timebase se separaba del contenido unos 11 ms a 0,952.
- En otra ejecución las medianas fueron −7,3, −0,6, 2,0 y −6,3 ms.

Hallazgos:

- **Adelanto del `timeRange`.** A rate 1 y con `.timeDomain`, el `timeRange` del tap va unos 29 ms
  por delante del contenido (±4 ms); a 0,952, unos 18 ms. Como la envolvente se ancla en él,
  empieza antes de lo que marca la rejilla de pulsos.
- **Desfase entre envolventes (corregido en la revisión: era del estimador).** La primera versión
  de esta nota atribuía al ancla de la envolvente un desfase de 5–11 ms en el cruce de los graves.
  Era un sesgo del estimador del test, no del motor (véase «Revisión de la fase 6»).
- **El estirador cambia el nivel.** `.timeDomain` pierde 1,2–1,7 dB a 55 Hz en el deck estirado y
  hace caer un tono puro unos dB en ventanas sueltas.

Comprobado por mutación: 27 mutaciones en Swift, cada una rompe al menos un test. Cubren:

- **Controlador:** umbral y número de muestras del enganche, duración por el ratio, graves y
  dj-blend solo enganchados, rate 1 al no enganchar, fase con la velocidad y sin medir antes de
  moverse, antelación del arranque y su mínimo, tempo al completar y al cancelar tras el relevo,
  deck en marcha no rearrancado y `mixState`.
- **Tap:** rate de la envolvente, liberación de los graves, graves aplicados, roles del cruce y
  coeficientes cada 10 ms.
- **Coordinador:** rampa de tempo, cancelación del preroll, ticks de 20 ms, cue de preparación y
  `withPrerollRoom`.
- **Plan y plugin:** capacidad, cue de inicio con el ratio y motor que conserva el beatmatch.

En la primera pasada sobrevivieron dos: coeficientes una vez por bloque (los tests usaban bloques
de 10 ms) y `withPrerollRoom` en el coordinador. Se cerraron con dos tests nuevos.

Desviaciones respecto a Android:

- **Arranque programado.** El entrante se programa una vez con `setRate(_:time:atHostTime:)` desde
  el timebase saliente. Android re-estima un frame del bus en cada tick y usa la mediana de 15;
  aquí no hay ticks de rebuffer.
- **Fase.** Se mide con los timebases de los dos decks en el mismo host time, no con las
  posiciones.
- **Preroll.** Los ticks van cada 20 ms durante el preroll; en Android solo los que caen hasta el
  trigger. Un preroll cuyo arranque quedaría a menos de 400 ms no empieza: es el ancla de c (fase
  1); la transición suena como crossfade.
- **Cancelación del preroll.** Cualquier cancelación de la mezcla cancela también el preroll y
  vuelve a preparar el standby en 0. También lo hacen el fin de la pista activa, un fallo de
  cualquiera de los dos decks y una edición que cambia el standby. Android solo lo cancela en
  `cancelNativeTransition`.
- **Inicio de la envolvente entrante.** Empieza en el tiempo de item que el deck ya en marcha
  tiene en el host time del inicio de la mezcla.
- **Bass handoff en Float32.** El tap de iOS es Float32, así que se aplica siempre. Android solo
  lo aplica a PCM16 y en float lo salta (`bass=unsupported`).
- **Rampa de tempo.** Se para si ese deck deja de ser el activo con esa pista, porque iOS reutiliza
  los decks.
- **Time-stretch.** `.spectral` de AVFoundation en lugar de Sonic.

Riesgos:

- **CPU de `.spectral`.** Corre siempre en los dos decks (D-05). La alternativa probada es
  `.timeDomain`, con menos margen de fase.
- **Constante c.** Y la latencia del estirador en el dispositivo (D-12). Si c cambia, el preroll
  arranca desfasado: el enganche lo detecta (mediana de 10 ms) y la transición suena como
  crossfade. No hay corrección en bucle cerrado durante la mezcla, como en Android; es una
  diferencia con la condición 4 del spike, no con Android.
- **Sin prueba con deck real del adelanto de 8 ms.** El adelanto de `.timeDomain` en
  `NativeDeck` no tiene prueba con deck real mientras la constante sea `.spectral`; solo el test
  unitario de `NativeStartSchedule`.
- **Audibilidad.** Clics, estabilidad y tempo audibles quedan en D-10.

### Cierre de la fase 6

**Estado (2026-12-13).** Hecha en commits locales. Queda la prueba manual en simulador, que hace
Diego, y las filas de dispositivo D-05 (CPU con `.spectral`), D-10 (beatmatch audible) y D-12
(constante c).

Comprobaciones (suite completa, una vez al final):

| Comprobación                           | Resultado                                                                   |
| -------------------------------------- | --------------------------------------------------------------------------- |
| XCTest (`xcodebuild test`, iOS 18.2)   | 457 tests en verde, 1 omitido (la batería con el otro algoritmo); 404 antes |
| Batería en la suite completa           | Medianas −3,0, 3,2, 0,5 y −1,9 ms; máximo 3,9 ms                            |
| Vitest de Listen                       | 4.606 tests pasan, 4 se saltan (559 ficheros)                               |
| typecheck, lint e i18n:check de Listen | En verde                                                                    |
| `build` y `check:bundle`               | 228.333 bytes gzip de JS inicial (presupuesto 307.200)                      |
| Escritorio (typecheck y Vitest)        | 95 tests                                                                    |
| JUnit (`testDebugUnitTest`)            | 537 tests en verde (sin cambios en Android ni en fixtures)                  |
| Build de simulador Debug               | En verde                                                                    |

D-10 ya estaba en la tabla y sigue siendo la comprobación de dispositivo de esta fase. D-05 decide
`NativeStartSchedule.stretchAlgorithm`. No hacen falta filas nuevas.

**Prueba manual en simulador (pendiente, Diego).**

1. **Servidor.** `ios_beatmatch` exige el beatmatch nativo: activar
   `CRATE_ANDROID_BEATMATCH_ENABLED` y `CRATE_IOS_BEATMATCH_ENABLED`, y
   `CRATE_ANDROID_BASS_HANDOFF_ENABLED` para los graves. Comprobar que `/api/capabilities`
   devuelve `smart_mix.ios_beatmatch: true` y `native_bass_handoff: true`.
2. **Build.** `cd app/listen && npm run build:cap:debug`, `npm run cap:ios`. En Xcode: esquema
   `App`, Debug, `Crate iPhone 13 iOS 18.2`. Iniciar sesión.
3. **Ajustes.** En Ajustes > Reproducción, con Smart Mix y un crossfade de 6–8 s, deben aparecer
   y activarse Beatmatch y Bass handoff. Sin el flag del servidor no aparecen.
4. **Beatmatch.** Lanzar una radio de artista con pistas de tempo parecido (electrónica o
   house). En Safari > Desarrollo > Simulador > Listen, comprobar que los planes llegan con
   `mode: "beatmatch"`.
   - Esperado: en las transiciones con beatmatch los pulsos de las dos pistas coinciden durante
     toda la mezcla, sin flanger ni ecos de bombo. `mixStateChanged` lleva `mode: "beatmatch"`.
   - Esperado: con bass handoff, durante la mezcla solo suena un bajo, el de la saliente hasta la
     mitad y el de la entrante después, sin hueco ni suma de graves.
   - Esperado: después de la mezcla, la pista nueva vuelve a su tempo en unos 4 s, sin saltos de
     tono.
   - Esperado: pausa, seek o siguiente durante los 2,5 s previos a la mezcla o durante ella dejan
     una sola pista sonando a su tempo.
5. **Sin el flag.** Desactivar `CRATE_IOS_BEATMATCH_ENABLED` y reiniciar la app.
   - Esperado: las mezclas son crossfades a tempo original y `mixState` dice `crossfade`.
6. Anotar aquí el resultado (fecha, build y desviaciones).

Resultado:

**Revisión de la fase 6 (2026-12-13).** Una revisión independiente encontró los puntos de abajo,
todos comprobados en el código. Cada arreglo tiene un test que falla sin él: 11 mutaciones, todas
detectadas; una sobrevivió en la primera pasada y se cerró con un test.

- **Alto: plan cambiado durante el preroll.** `isPrerolling(for:)` comparaba solo la arista, y
  `setTransitionPlans` no cancelaba el preroll. Un relleno que pasaba la arista a `adaptive`
  mezclaba con el preroll del plan viejo:
  - `mixState` decía `beatmatch`;
  - la envolvente entrante iba al 1,04;
  - la pista nueva se quedaba en 1,04.

  Arreglo:
  - el preroll pertenece a su plan exacto;
  - `setTransitionPlans` y cada tick lo cancelan si el plan pendiente cambió;
  - `beginTransition` exige un `beatmatch` con el ratio del preroll y lo usa;
  - sin enganche, todo entrante que no esté a rate 1 vuelve a 1.

- **Medio: la rampa de tempo no se coordinaba.** Ahora termina en rate 1 antes de un preroll, de
  una mezcla y de cargar una pista. Antes, un `jumpTo` a la misma pista la dejaba en torno a 0,97
  hasta 4 s.
- **Medio: umbrales relajados de la batería.** Vuelven a ser estrictos:
  - Decks a rate 1 (todos los salientes y el caso 120→120): todas las ventanas. Envolvente
    ≤ 0,5 dB, potencias ≤ 0,25 dB y graves ≤ 2,5 dB.
  - Deck estirado: mediana. El propio `.spectral` a 1,05 hunde el tono puro hasta 5 dB en
    ventanas sueltas (p90 de 1,3–2,8 dB), y eso no depende de la envolvente.
  - Ventanas que solapan el cruce de los graves: puerta propia sobre la potencia de graves sumada
    (peor ≤ 1,5 dB a rate 1, mediana ≤ 1 dB estirado). Un hueco da unos −6 dB y un bajo doble unos
    +3 dB.
  - El caso 120→120 lleva ahora bass handoff, para separar el arranque del estirador.
- **Cruce de graves: era el estimador.** El corte es lineal en dB, así que es convexo en
  amplitud. El Goertzel de 200 ms lo promedia por encima del valor instantáneo, y el umbral del
  cruce era instantáneo: el entrante cruzaba antes y el saliente después, aunque los dos
  progresos fueran idénticos.
  - Ahora el modelo promedia la amplitud como el Goertzel (media, no RMS) y cada cruce se compara
    con el cruce del modelo.
  - Corregido, el desfase entre decks queda entre −1,9 y 4,6 ms en 5 ejecuciones y 4 casos (sin
    corregir, −6 a −11 ms, también a 120→120). Vuelve el umbral de 10 ms.
  - No hace falta medir el adelanto del `timeRange` por deck.
- **Bajo: trigger antes del arranque programado.** Si llega antes de que el preroll arranque,
  el entrante entra desde el cue de preparación, hasta 1 s antes. Se mantiene: Android hace lo
  mismo (`releaseHold` suelta el deck en el cue de preparación; caso
  `aPrerollThatNeverStartedReleasesTheHeldDeck`) y el encargo pide su semántica.
- **Bajo: ventana del preroll.** El ticker inactivo dormía hasta 1 s y la ventana útil es de
  unos 1,1 s. Un plan `beatmatch` recibe ahora una comprobación justo donde se abre el preroll
  (en el coordinador; `NativeMixTrigger` sigue siendo el port de Android).
- **Bajo: Now Playing.** Publica el rate del deck activo, también en cada paso de la rampa.

Batería tras la revisión (`.spectral`, 5 ejecuciones):

| Medida                                 | Umbral                       | Peor valor |
| -------------------------------------- | ---------------------------- | ---------- |
| Fase, mediana                          | ≤ 10 ms (D)                  | 6,2 ms     |
| Cruce de graves corregido              | ≤ 10 ms (P)                  | 4,6 ms     |
| Envolvente saliente, peor ventana      | ≤ 0,5 dB (P)                 | 0,35 dB    |
| Ventanas del cruce, potencia de graves | ≤ 1,5 dB a rate 1, peor (P)  | 1,21 dB    |
| Ventanas del cruce, potencia de graves | ≤ 1 dB estirado, mediana (P) | 0,75 dB    |
| Corte                                  | ≤ −15 dB (P)                 | −22,4 dB   |

Tests nuevos:

- `NativeBeatmatchControllerTests`: plan exacto del preroll y plan que dejó de ser beatmatch.
- `NativeMixCoordinatorTests`: plan cambiado durante el preroll; rampa antes del siguiente preroll
  y del siguiente crossfade; `jumpTo` a la misma pista; Now Playing con el tempo; comprobación en
  la apertura de la ventana.

XCTest completo: 465 tests en verde, 1 omitido (457 antes de la revisión).

**Pendiente para Diego:**

- La prueba manual de arriba y las de las fases 3 a 5.
- Las filas de dispositivo D-05 (CPU de `.spectral`; si no cabe, cambiar
  `NativeStartSchedule.stretchAlgorithm` a `.timeDomain`), D-10 y D-12.

**Fallo intermitente de la batería (2026-12-14).** `testTheReferenceBatteryStaysInPhaseAndHandsTheBassOver`
fallaba de vez en cuando en la puerta de las ventanas del cruce del caso 120→120 (peor ventana
≤ 1,5 dB): se vieron 1,78 y 1,62 dB. Era la medida, no el motor.

- **Causa.** Los graves de cada deck se leían en `center + shiftOut` y `center + shiftIn`, los
  desplazamientos que mejor cuadran el tono de 700 Hz de cada deck con su envolvente. Esa curva es
  plana y el ajuste se desvía: entre decks, los desplazamientos difieren de 2 a 96 ms según la
  ejecución (en 126→120, el entrante sale en +74 ms o en −36 ms). En las ventanas del cruce el
  corte se mueve unos 75 dB/s, así que esa diferencia basta para descuadrar la potencia sumada.
- **Pruebas.**
  - 12 ejecuciones aisladas antes del arreglo: 1 fallo (1,66 dB en 120→120) y 6 de 12 por encima
    de 1,3 dB en ese caso. La peor ventana del cruce sigue a la diferencia entre los dos
    desplazamientos con correlación 0,96–1,00 en los cuatro casos (120→120: 16 ms da 0,48 dB y
    46 ms da 1,66 dB; 126→120 llega a 3,81 dB, oculto por su puerta de mediana).
  - En esas mismas ejecuciones, el cruce de los graves sin desplazamientos (`bassSwapDeltaMs`)
    queda entre −4,9 y 4,5 ms: los dos decks cambian el bajo a la vez.
  - Simulación (`DeckBassHandoff` con coeficientes cada 10 ms y dos decks exactamente
    sincronizados, medidos con el estimador del test): sin desplazamiento, la peor ventana da
    0,13 dB; con 40 ms de diferencia entre decks, 1,36–1,41 dB; con 60 ms, 2,1 dB. Es lo medido.
- **Arreglo, solo en el test.** Los graves de los dos decks se leen con un único desplazamiento,
  `bassAnchorMs`: la media de los cruces de graves de los dos decks frente a los del modelo, que
  ya se medían para `bassSwapDeltaMs` y tienen pendiente de sobra (precisión de unos pocos ms).
  Sale entre 3,4 y 6,6 ms y tiene puerta propia, ≤ 20 ms (un relevo desplazado en los dos decks
  un 0,5 % de una mezcla de 4 s), para que el desplazamiento común no se trague un relevo movido.
  El tono sigue con sus desplazamientos. Ningún umbral existente cambia.
- **Después.** 12 ejecuciones aisladas, 12 en verde. Peor ventana del cruce: 0,02–0,19 dB en los
  cuatro casos (antes, 0,32–3,81). Queda algo de correlación con la diferencia de desplazamientos
  del tono (0,87, 0,11, −0,16 y 0,31 según el caso), pero a esa escala no importa. Graves
  salientes ≤ 0,60 dB (umbral 2,5), cortes ≤ −22,3 dB.
- **Pendiente de CI.** La puerta de 20 ms de `bassAnchorMs` se calibró solo en el simulador local
  (3,4–6,6 ms). La primera ejecución de `build-ios.yml`, con otro Xcode y el simulador de
  iPhone 13, tiene que confirmarla.
- **Mutaciones en el camino de render** (`DeckBassHandoff.process`; en `cutDb` no sirven porque el
  modelo del test usa la misma función). Las tres fallan:
  - relevo del entrante 40 ms tarde: `bassSwapDeltaMs` de 38–42 ms (≤ 10), `bassAnchorMs` de
    25–28 ms (≤ 20) y la ventana del cruce de 120→120 en 1,51 dB;
  - relevo de los dos decks 40 ms tarde: solo lo detecta la puerta nueva, con 44–47 ms; las
    ventanas del cruce quedan en 0,05–0,17 dB;
  - saliente sin corte: graves salientes a 22 dB, corte después del cruce a 0 dB, potencia de
    graves y ventanas del cruce (8,7 dB) fuera.

---

## Fase 7: descargas offline en segundo plano

- Plugin de descargas con `URLSession` de configuración `background`, reanudable, que entrega en las
  mismas rutas que hoy usa `offline-native-assets.ts` y verifica con `OfflineAssetIntegrity`.
  `handleEventsForBackgroundURLSession` en `AppDelegate`.
- **Tests:** XCTest de la máquina de estados de descarga; Vitest del consumidor. Prueba en
  simulador con la app en segundo plano. Añadir D-11.

### Estado de la fase 7

**Hecha (2026-12-13)** en commits locales: `bfeb56e39`, `1dae9ee79`, `e2405da32` y `d58dd5cb2`
(aborto al ocultar la app, abajo).

Piezas nativas (`ios/App/App/OfflineDownloads/`):

- **`OfflineDownloadManager`.** Una `URLSession` de configuración `background` con el
  identificador `app.cratemusic.crate.offline-downloads`. No pertenece al plugin: el sistema
  puede relanzar la app por eventos de la sesión antes de que el bridge registre los plugins.
  `AppDelegate` la activa al arrancar. `handleEventsForBackgroundURLSession` guarda el completion
  handler, y `urlSessionDidFinishEvents` lo llama en main.
- **Cada descarga tiene una clave estable:** perfil, asset, política, `stream_url` y huella del
  origen. La clave viaja en el `taskDescription` de la tarea, que el sistema conserva entre
  relanzamientos.
- **`didFinishDownloadingTo`.** Comprueba el status (solo 2xx) y el tamaño con
  `OfflineAssetIntegrity`. Mueve el fichero de forma síncrona a un fichero retenido en
  `offline-media/.downloads/`, excluido de la copia de seguridad.
- **Entrega.** `download` reclama ese fichero, lo mueve a la ruta de staging que pide
  `offline-native-assets.ts` (la misma que usaba `Filesystem.downloadFile`) y lo vuelve a
  verificar allí. El renombrado, la verificación final y el índice siguen en JS sin cambios.
- **Fallos tipados hacia JS:** `unauthorized`, `forbidden`, `not_found`, `server_error`,
  `http_error`, `integrity`, `network`, `cancelled`, `storage`, `interrupted`, `superseded` e
  `invalid_request`. Un no-2xx o un tamaño erróneo no deja fichero ni en la ruta ni retenido.
- **Reanudación.** Un error de transporte se reanuda con resume data o se reinicia si es
  transitorio, hasta 3 intentos. Una cancelación del sistema (cierre forzado, segundo plano
  desactivado) también se reanuda. La resume data vive solo en memoria.
- **Reconciliación.** Al relanzar, la sesión se recrea con el mismo identificador y `getAllTasks`
  se cruza con el estado persistido. Un registro en marcha sin tarea pasa a `interrupted`, una
  tarea sin registro se adopta y un resultado sin reclamar caduca a los 7 días con su fichero.
  Las peticiones esperan a que termine la reconciliación.
- **Sin eventos retenidos.** Lo que terminó o falló sin JS se consulta con `getDownloads`, o se
  reclama al pedir la misma clave. `PluginEventRetention` no cambia.

Consumidor JS:

- `offline-native-downloads.ts` envuelve el plugin `CrateOfflineDownloads`.
- Gating: `isIosNative`, fuera de Tauri y con `Capacitor.isPluginAvailable`. Sin el plugin, y en
  Android, web y Tauri, el camino es el de antes.
- La sincronización encola todas las pistas pendientes al empezar
  (`startBackgroundTrackDownloads`, dentro del presupuesto de almacenamiento). JS deja de iniciar
  transferencias con la app oculta (`offlineTransfersAllowed`) y la cola de concurrencia 2 solo
  tendría dos en vuelo. El bucle por pista las reclama al volver a primer plano.
- Abortar la sincronización cancela esas claves. Borrar el perfil cancela las suyas, y revocar la
  sesión las cancela todas, porque llevan el token antiguo.
- `use-offline-synchronization.ts` abortaba la transferencia tras 10 s con la app oculta, y ese
  aborto habría cancelado el lote. Con el plugin de iOS ya no aborta; en Android, web y Tauri
  sigue igual.
- Al relanzar, la sincronización rehidrata los elementos en `downloading` y vuelve a pedir sus
  pistas con la misma clave: lo que terminó sin JS se reclama sin transferirse de nuevo.
- Revocar la sesión cancela solo las descargas del perfil de ese servidor (revisión, abajo). Solo
  ocurre cuando falla el refresco (`onSessionRejected`), no en cada 401.

Credenciales y redirecciones:

- **Mismos headers que hoy.** La petición lleva los de `getApiAuthHeaders()`, `Authorization`
  incluido, igual que `Filesystem.downloadFile`. La postura no empeora.
- **Lo que guarda el sistema.** `nsurlsessiond` guarda la petición mientras la tarea vive. El
  token de acceso de Listen dura 1 h (`LISTEN_ACCESS_TOKEN_EXPIRY_HOURS`); el refresh token
  nunca viaja.
- **Lo que guarda el plugin.** Su almacén (`crate-offline-downloads.json` en Application
  Support) solo guarda claves, tamaños y fallos: ni URLs ni headers.
- **Tareas que esperan más de 1 h.** Pueden recibir 401. Es un fallo tipado y la siguiente
  sincronización la repite con un token nuevo.
- **Origen no confiable.** `Authorization` solo se envía a un origen de confianza
  (`NativeTrustedOrigin`), la misma regla que los streams del motor nativo. Sin excepción ATS, el
  http de LAN ya estaba bloqueado.
- **Redirects en el delegado.** `willPerformHTTPRedirection` aplica
  `NativeTrustedOrigin.redirect`.
- **Redirects en segundo plano.** Las sesiones background siguen los redirects sin llamar al
  delegado (`NSURLSession.h`). La ruta de stream offline (`_stream_track`) sirve el fichero sin
  redirigir, así que hoy no afecta.

Riesgos:

- **Pistas que acaban a la vez.** Con la app suspendida, el sistema despierta la app para
  entregar los ficheros, pero el WebView no avanza el índice hasta volver a primer plano.
- **Cierre forzado.** Forzar el cierre desde el selector cancela las tareas por diseño de iOS. El
  gestor las reanuda al relanzar si el sistema entrega resume data; sin verificar en simulador
  ni en dispositivo (paso 3 de la prueba manual y D-11).
- **Transferencia duplicada al relanzar.** Una tarea que terminó en `nsurlsessiond` con sus
  eventos aún pendientes no cuenta como viva en la reconciliación y pasa a `interrupted`. Si JS
  la pide en esa ventana, se descarga otra vez y los eventos tardíos se descartan. Cuesta una
  descarga, no corrompe nada.
- **Resultados sin reclamar.** Si el presupuesto falla por pista después de encolar el lote, el
  resultado queda retenido hasta reclamarlo o hasta que caduque.

### Cierre de la fase 7

**Estado (2026-12-13).** Hecha en commits locales. Quedan la prueba manual en simulador, que
hace Diego, y D-11, que se amplía a la app matada.

Comprobaciones (suite completa, una vez al final):

| Comprobación                           | Resultado                                                                  |
| -------------------------------------- | -------------------------------------------------------------------------- |
| XCTest (`xcodebuild test`, iOS 18.2)   | 490 tests en verde, 1 omitido (465 antes; +9 de la máquina, +16 de gestor) |
| Vitest de Listen                       | 4.625 tests pasan, 4 se saltan (563 ficheros)                              |
| typecheck, lint e i18n:check de Listen | En verde                                                                   |
| `build` y `check:bundle`               | 229.286 bytes gzip de JS inicial (presupuesto 307.200)                     |
| Escritorio (typecheck y Vitest)        | 95 tests                                                                   |
| JUnit                                  | No se ejecuta: ni Android ni las fixtures de contrato cambian              |
| Build de simulador Debug               | En verde (lo compila `xcodebuild test`)                                    |

Tests nuevos:

- `OfflineDownloadMachineTests` (pura): status e integridad, códigos de fallo, reintentos,
  reclamación, reconciliación y `Authorization` por origen.
- `OfflineDownloadManagerTests` contra el servidor local, con una sesión `default` inyectable y la
  misma lógica de delegado:
  - descarga correcta y excluida de la copia de seguridad;
  - tamaño erróneo, 401 y 404 sin dejar ficheros;
  - redirect same-origin (conserva el token) y cross-origin (lo quita);
  - conexión cortada que se reanuda con `Range` (`SpikeHTTPServer` tiene ahora `truncateOnce`);
  - encolado y reclamación sin segunda petición, también tras «relanzar» el gestor;
  - registro perdido con el proceso;
  - cancelación;
  - almacén sin token ni URL;
  - fichero retenido dañado antes de reclamarlo;
  - completion handler de eventos en main.

  Las sesiones background reales quedan como `TEST_GAP:`.

- Vitest:
  - `offline-native-downloads.test.ts`;
  - `offline-native-assets-ios.test.ts`: misma ruta de staging, misma clave al encolar y al
    reclamar, fallo sin publicar, camino de `Filesystem` sin el plugin, cancelación por perfil;
  - `offline-assets-background.test.ts`: sin el plugin no espera ni encola;
  - `offline-identity-downloads.test.ts`;
  - dos casos nuevos en `use-offline-manifest-sync.test.ts`.

Comprobado por mutación: 19 mutaciones en Swift y 12 en JS.

- En la primera pasada sobrevivieron cuatro en Swift:
  - las dos de la verificación al entregar, que se cerraron con el test del fichero retenido
    dañado;
  - la que retenía cuerpos de error;
  - la que no borraba el retenido al fallar. Ese borrado era redundante y se quitó; sin él, la
    mutación anterior se detecta.
- Detectadas, entre otras:
  - sin comprobación de status;
  - sin integridad al terminar;
  - `Authorization` restaurado cross-origin o sin política de redirect;
  - reclamación que siempre descarga de nuevo;
  - reconciliación que no marca lo perdido;
  - sin resume data;
  - token a origen no confiable;
  - sin exclusión de copia;
  - URL en el almacén;
  - ruta fuera de la raíz.
- En JS, todas detectadas: entre otras, el consumidor de vuelta a `Filesystem`, la sincronización
  sin encolar o sin cancelar al abortar, la clave inestable, el gating sin plugin, el encolado sin
  comprobar el plugin (en Android esperaría y estimaría el presupuesto) y el aborto al ocultar la
  app.

**Prueba manual en simulador (pendiente, Diego).**

1. **Build.** `cd app/listen && npm run build:cap:debug`, `npm run cap:ios`. En Xcode: esquema
   `App`, Debug, `Crate iPhone 13 iOS 18.2`. Iniciar sesión contra un servidor https (o el local
   por loopback en Debug).
2. **Segundo plano.** Activar la descarga offline de un álbum de ≥ 10 pistas y, en cuanto
   empiece, pulsar Inicio (Cmd+Shift+H) y esperar 5 min.
   - Esperado: en los logs del servidor siguen llegando las peticiones `.../stream` de todas las
     pistas con la app en segundo plano.
   - Esperado: al volver, el álbum pasa a listo sin repetir peticiones. Safari > Desarrollo >
     Simulador > Listen: `CrateOfflineDownloads.getDownloads()` queda vacío.
3. **App matada.** Repetir y, a mitad de descarga, matar el proceso desde Xcode (Stop) o con
   `xcrun simctl terminate booted app.cratemusic.crate`.
   - Esperado: si iOS trata la terminación como cierre forzado, cancela las tareas; al relanzar
     se reanudan (peticiones con `Range` en el servidor) o se repiten, y el álbum termina. No se
     ha comprobado cuál de las dos vías usa cada forma de matar el proceso: anotarlo.
   - Esperado: con `simctl terminate`, las tareas siguen en `nsurlsessiond`. Al relanzar, lo ya
     terminado se reclama sin una segunda petición.
4. **401.** Con una descarga en marcha, revocar la sesión desde otro dispositivo o Ajustes >
   Sesiones.
   - Esperado: el álbum queda en error, sin ficheros `.part` en
     `Documents/offline-media/<perfil>/` ni en `offline-media/.downloads/`. Comprobarlo con
     `xcrun simctl get_app_container booted app.cratemusic.crate data`.
5. **Cancelación.** Quitar el álbum de offline a mitad de descarga.
   - Esperado: las peticiones paran y no quedan ficheros retenidos.
6. Anotar aquí el resultado (fecha, build y desviaciones).

Resultado:

**Revisión de la fase 7 (2026-12-13).** Una revisión independiente encontró los puntos de abajo.
Se comprobaron todos en el código y ninguno resultó falso. Arreglos en `61060e54a` (JS) y
`83d00bf21` (Swift). Cada arreglo tiene un test que falla sin él: 22 mutaciones, todas detectadas.
Dos, el cableado de los helpers puros en el gestor, sobrevivieron en la primera pasada y se
cerraron con dos tests que llaman al delegado antes de la reconciliación.

- **Medio: una sincronización se colgaba sin red.** Una sesión background espera conectividad
  (`timeoutIntervalForResource` de 7 días, que no se baja), y la cola serie de offline quedaba
  bloqueada.
  - Ahora JS deja de esperar con el evento `offline`, si empieza sin red o tras 30 min
    (`NATIVE_DOWNLOAD_DETACH_MS`), y rechaza con `detached`.
  - El nuevo `detach` nativo quita la espera sin cancelar la tarea. La siguiente sincronización
    la reclama, y la sincronización no cancela las claves desvinculadas.
- **Medio: pista repetida en una playlist.** El manifiesto no deduplica por `position`, y el
  segundo `download()` de la misma clave dejaba el primero en `superseded`. Con el plugin, la
  sincronización transfiere una vez por asset y `enqueueNativeTrackDownloads` deduplica. Android
  no cambia.
  - Fuera de alcance, ya existía: con pistas repetidas, `readyCount` (claves únicas) nunca
    iguala `manifestTracks.length` y el elemento no pasa a `ready`.
- **Medio: reconciliación.** Una tarea relanzada por un reintento antes de que respondiera
  `getAllTasks` pasaba a `interrupted`. Ahora cuentan como vivas también las seguidas por el
  gestor (`OfflineDownloadMachine.liveTasks`).
- **Medio: revocación.** Cancelaba las descargas de todos los servidores. Ahora solo las del
  `profileKey` de la identidad revocada (`cancelNativeBackgroundDownloadsForProfile`, la misma
  que usa `clearNativeOfflineAssets`). Una cancelación nativa llega a JS como `AbortError`.
- **Bajo: carrera en el relanzamiento.** La limpieza de huérfanos podía borrar un fichero movido
  cuya finalización aún no había corrido. Ahora conserva esas claves
  (`OfflineDownloadMachine.heldKeys`).
- **Bajo: fichero tardío de una tarea cancelada.** Ya no se retiene.
- **Bajo: claves sin reclamar.** Al terminar la sincronización se cancelan las encoladas que no
  se reclamaron, por ejemplo por el presupuesto, salvo las desvinculadas.
- **Bajo: red móvil y modo de datos reducidos.** Listen no tiene preferencia de datos móviles, y
  WebKit no expone `navigator.connection`. En iOS, `waitForOfflineTransferPermission` solo
  mira visibilidad y `onLine`, igual que el camino de `Filesystem.downloadFile`. La sesión fija
  `allowsExpensiveNetworkAccess` y `allowsConstrainedNetworkAccess` a `true` de forma explícita,
  documentado. No hay test: la configuración de la sesión background no se ejercita.
- **Bajo: completion handlers.** Se llaman todos los pendientes, no solo el último.
- **Especulativo, aceptado: almacén ilegible.** Por corrupción, o antes del primer desbloqueo
  tras un reinicio. Ahora `load()` distingue «no existe» de «no legible». Si no es legible, el
  gestor sigue en memoria sin limpiar ficheros retenidos ni sobrescribir el almacén. La clase de
  protección se mantiene en `completeUntilFirstUserAuthentication`, la de los ficheros de la app.
- **Tests.**
  - Los de redirect llevan un `TEST_GAP:` explícito: solo ejercitan la sesión `default`.
  - `testADownloadInFlightIsAttachedNotRestarted` demuestra ahora `.attach`: el servidor
    retrasa la respuesta (`SpikeHTTPServer.Behavior.delay`), y la mutación `attach → start` lo
    rompe.

Tras la revisión:

- XCTest completo: 498 tests en verde, 1 omitido.
- Vitest de Listen: 4.634 pasan, 4 se saltan (563 ficheros).
- lint en verde; `check:bundle` en 229.459 bytes gzip; escritorio con 95 tests.

**Inestabilidad ajena a la fase 7.** La batería de beatmatch
(`testTheReferenceBatteryStaysInPhaseAndHandsTheBassOver`) falló en una de dos ejecuciones
completas: potencia de graves de 1,62 dB con umbral 1,5, caso `120-120-unity-offset20-bass`.

- Aislada falla de forma intermitente con y sin `OfflineDownloadManager.shared.activate()` en
  `AppDelegate`: 3 de 6 con la activación y 2 de 7 sin ella. No depende de esta fase.
- No se relaja ningún umbral; queda para revisar en la fase 6.

---

## Cierre del plan

- Suite completa: `make dev-test`, `xcodebuild test` en simulador y workflow `build-ios.yml` verde.
- Documentación: actualizar `docs/technical/smart-mix-operations.md` (paridad de iOS),
  `ios-release-and-cast.md` y `listen-mobile-device-matrix.md`.
- La tabla de pendientes de dispositivo se ejecuta en cuanto haya un iPhone 13 con iOS 18; cada
  fallo se corrige en el motor nativo, sin volver al web.

## Estado del cierre

**Estado (2026-12-14).** Cierre local hecho salvo el XCTest completo, sin push ni workflows.
Commits: `0111a6d86` (batería de beatmatch determinista, véase «Fallo intermitente de la batería»
en la fase 6), `e69954738` (documentación) y `822f2013e` (formato de ruff de
`test_build_ios_workflow.py`, que `ruff format --check` rechazaba).

Documentación:

- `smart-mix-operations.md`: «Listen iOS: paridad del motor nativo» (crossfade con planes, EQ,
  beatmatch, bass handoff, capacidades, `CRATE_IOS_BEATMATCH_ENABLED` y `ios_beatmatch`,
  `allowBeatmatch` y rollback) y la fila de iOS de la tabla de consumidores.
- `ios-release-and-cast.md`: «Motor de reproducción nativo» y «Descargas offline en segundo
  plano»; la parte de CI y Cast no se toca.
- `listen-mobile-device-matrix.md`: las filas D-01..D-18, con su fase y sin prioridad de release.
- `check:docs` de `app/docs`: 74 documentos canónicos, en verde.

Suites (una vez, al final):

| Comprobación                                 | Resultado                                                                     |
| -------------------------------------------- | ----------------------------------------------------------------------------- |
| Batería de beatmatch aislada, 12 ejecuciones | 12 en verde (antes del arreglo, 11 de 12)                                     |
| XCTest completo (`xcodebuild test`)          | **Pendiente.** Se interrumpió: el audio de los tests sonaba por los altavoces |
| Vitest de Listen                             | 4.720 tests pasan, 4 se saltan (572 ficheros)                                 |
| lint, typecheck e i18n:check de Listen       | En verde                                                                      |
| `build` y `check:bundle` de Listen           | 231.272 bytes gzip de JS inicial (presupuesto 307.200)                        |
| Escritorio (typecheck, build y Vitest)       | En verde; 95 tests (18 ficheros)                                              |
| Admin y `@crate/ui` (lint, typecheck, build) | En verde; 2.852 tests de admin (265 ficheros)                                 |
| JUnit (`testDebugUnitTest --rerun`)          | 537 tests en verde (Android cambia respecto a `main`)                         |
| Go readplane (test y vet, en contenedor)     | 13 paquetes en verde                                                          |
| pyright 1.1.411 y ruff 0.15.22               | 0 errores; ruff check y format en verde tras `822f2013e`                      |
| pytest (8 grupos como CI)                    | 18.442 pasan, 84 se saltan; 40 fallos y 240 errores del entorno (abajo)       |
| Rust: media-worker y crate-cli (`rust:1.88`) | 97 y 155 tests en verde                                                       |

`make dev-test` no corre tal cual en este Mac:

- No hay `uv` ni `cargo` en el host.
- Su paso de pytest usa la imagen `musicdock-worker`, que no existe; la que construye es
  `crate-worker`. Esa imagen tampoco trae las dependencias de test.

Se ejecutaron las partes equivalentes:

- **Backend.** pytest en `crate-worker` con `requirements-test.txt`, contra el stack de
  `docker-compose.test.yaml`, en los 8 grupos de CI (`--splits 8`).
- **pyright y ruff.** Con las versiones del workflow.
- **Rust.** Con la imagen del `Dockerfile`.
- **Sin ejecutar: shell Tauri.** No hay `cargo` en el host, y en Linux necesita WebKitGTK. La
  rama no cambia Rust.

Los 280 fallos de pytest son del contenedor:

- 123 de Testcontainers, que no tiene socket de Docker;
- 119 por falta de `git`;
- 38 por falta de `make`.

Ninguno está en un fichero de test que cambie la rama, y los mismos 280 fallan igual en `main`
(40 fallos y 240 errores), en el mismo contenedor.

Queda:

- **XCTest completo** en simulador, en cuanto se pueda volver a reproducir audio.
- **Puerta nueva de la batería en CI.** `bassAnchorMs` ≤ 20 ms solo se ha calibrado en el
  simulador local (3,4–6,6 ms); la primera ejecución de `build-ios.yml` tiene que confirmarla.
- **Workflow `build-ios.yml` en CI.** Necesita push, que hace Diego.
- **Tabla de dispositivo.** D-01..D-18, en `listen-mobile-device-matrix.md`, más las pruebas
  manuales en simulador de las fases 3 a 7.
- **App ID de Meta para Instagram Stories.** Pendiente.
