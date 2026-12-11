# Listen iOS: motor de reproducción nativo y paridad con Android

Fecha: 2026-12-11. Estado: **diseño pendiente de aprobación**. No se escribe código hasta que Diego
apruebe este diseño y el plan de implementación que se derive de él. La fase 0 (arreglos del Swift
actual) forma parte de ese plan.

## 1. Problema

La app de Capacitor de iOS no tiene motor de reproducción. El audio suena en un `<audio>` HTML5
(Gapless-5) dentro del WKWebView y Swift solo publica la pantalla de bloqueo, Cast, Keychain,
la integridad offline y el compartir en redes (unas 1.700 líneas). Android, en cambio, tiene un
servicio nativo con Media3/ExoPlayer que es dueño de la reproducción (unas 25.000 líneas con
tests).

Consecuencias verificadas en el código:

| Capacidad                               | Android                                                                     | iOS hoy                                                                                      |
| --------------------------------------- | --------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Motor                                   | `CrateNativePlaybackService`, dos decks Media3                              | `GaplessWebEngine` (`src/lib/playback-engine-factory.ts:9`)                                  |
| Smart Mix (planes, beatmatch, bass)     | `NativeMixController`, `NativeMixAudioProcessor`, `PcmBusMixer`             | No existe                                                                                    |
| Crossfade                               | Nativo                                                                      | Forzado a 0 en móvil (`src/contexts/player-smart-transition.ts:62-67`)                       |
| EQ                                      | 10 bandas nativas                                                           | Desactivado: sin WebAudio en móvil (`src/lib/player-playback-prefs.ts:142-147`)              |
| Cola y continuación en segundo plano    | `NativeQueueState`, `NativeContinuationClient`                              | Solo JS; depende de que WebKit no suspenda el proceso web                                    |
| Play reporting                          | `NativePlayReporter`, `NativePlayOutbox`, `NativeDurableEventLog`           | Tracker JS y cola en `localStorage`; sin reporte con Cast                                    |
| Reanudar tras matar la app              | `PlaybackCheckpointStore`                                                   | No                                                                                           |
| Caché de streams                        | `NativeStreamCache` (1 GiB)                                                 | No                                                                                           |
| Coche y voz                             | Android Auto, `VoiceSearchResolver`                                         | No                                                                                           |
| Descargas offline                       | Robustas                                                                    | `Filesystem.downloadFile` en primer plano (`src/lib/offline-native-assets.ts:452`)           |

Smart Mix no está detrás de un flag: el runtime de mezcla, la preferencia de crossfade, el
crossfade efectivo, la petición de planes y la continuación solo aceptan `android-native`, y el
motor web no sabe ejecutar planes. `smart-mix-design.md:44` deja fuera "changing the web/iOS/desktop
engines" y `smart-mix-operations.md` remite la paridad de iOS a R5.

## 2. Objetivo

Un motor nativo de iOS que implemente **el mismo contrato `CrateNativePlayback`** que Android, de
forma que la capa JS de Listen trate ambos como "player nativo" y que Smart Mix, crossfade, EQ,
continuación en segundo plano, play reporting nativo y reanudación funcionen en iOS sin una segunda
lógica musical. La política musical sigue en Python (planner); Swift valida y ejecuta planes
tipados, igual que Java.

### 2.1 No objetivos

- Cambiar el planner, el analizador o el formato de `EngineTransitionPlan`.
- Reescribir la capa JS del player. Solo se generaliza el gating Android → nativo.
- Cambiar los motores web y desktop (Tauri).
- CarPlay y Siri en este diseño: dependen de la distribución (§9) y van en una fase posterior con
  su propio diseño.
- Migrar Google Cast de CocoaPods a SPM. Se anota como riesgo (§10).

### 2.2 Invariantes (heredados de Android)

1. Pulsar play no espera a análisis, planes ni telemetría. Sin plan, gapless o crossfade
   conservador.
2. Un álbum en orden sigue siendo gapless. Next, seek y pause manuales no se convierten en una
   transición planificada.
3. Una sola sesión de audio, un solo Now Playing; la cola avanza una vez. La precarga silenciosa no
   cuenta como reproducción.
4. Todo comando y evento lleva `revision`; JS descarta revisiones antiguas. Las revisiones `native:`
   son de nativo y nativo reporta sus plays.
5. Los eventos durables se reenvían antes que los vivos y se confirman con `ackEvents`.
6. El checkpoint y los eventos nunca guardan URLs firmadas, tickets ni credenciales.
7. El audio ya cargado sigue sonando sin red; una revocación (401/403) no se convierte en acceso
   desde caché.

## 3. Decisión principal: cómo se construye un deck

Smart Mix exige dos fuentes simultáneas, envolvente de ganancia por muestra, tempo sin cambiar el
tono, arranque alineado a fase, filtro de graves por deck y EQ global. Hay dos caminos reales:

| Criterio                         | A. Dos `AVPlayer` + `MTAudioProcessingTap` (recomendado)                                                         | B. `AVAudioEngine` con dos `AVAudioPlayerNode` y decodificación propia                         |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| Streaming HTTP, buffering, FLAC  | Lo resuelve AVFoundation                                                                                          | Hay que escribir descarga progresiva y decodificación (`AudioFileStream`/`AVAudioConverter`)   |
| Autorización y caché             | `AVAssetResourceLoaderDelegate` con esquema propio: añade la cabecera y escribe en la caché de disco              | Integrado en el descargador propio                                                             |
| Envolvente, bass handoff         | Tap por deck: ganancia y biquad sobre el PCM antes de la salida                                                   | Nodos de mezcla y `AVAudioUnitEQ` por deck                                                     |
| Tempo con tono estable           | `rate` con `audioTimePitchAlgorithm = .timeDomain`                                                                | `AVAudioUnitTimePitch`                                                                         |
| Arranque alineado a fase         | `setRate(_:time:atHostTime:)` con `automaticallyWaitsToMinimizeStalling = false`                                  | `play(at: AVAudioTime)` con precisión de muestra                                               |
| EQ global                        | Tap en cada deck con el mismo estado de EQ                                                                        | Un `AVAudioUnitEQ` en el bus                                                                   |
| Segundo plano y sistema          | Camino estándar de Apple para música                                                                              | Funciona, pero interrupciones y reconfiguración del engine son manuales                        |
| Coste                            | Medio                                                                                                             | Alto (equivale a reescribir lo que ExoPlayer da en Android)                                    |

**Decisión:** A, con un spike de medición como puerta (fase 1). Si el spike no cumple los umbrales,
se pasa a B sin cambiar el contrato, porque `NativeDeck` (§4) aísla la implementación.

Referencia: **iPhone 13 con iOS 18**. Hoy solo hay simulador de Xcode, sin iPhone físico. Por eso
los umbrales se separan en dos grupos:

**Medibles en simulador** (puerta real del spike). Se miden sobre la captura de PCM que escriben los
taps (equivalente al `PcmBusRecorder` de Android), con pistas sintéticas de clics a BPM conocido
servidas por un servidor HTTP local del test:

- Hueco entre dos pistas de un álbum en gapless: ≤ 1 bloque de 10 ms sin muestras a cero ni
  discontinuidad en la captura.
- Error de fase en un arranque `atHostTime` con beatmatch: ≤ 10 ms frente al plan, medido entre los
  clics de las dos pistas en la captura.
- El tap aplica ganancia y biquad en FLAC y MP3 servidos por HTTP progresivo a través del resource
  loader. Conocido: los taps no funcionan con HLS; Crate no sirve HLS a Listen (comprobar en el
  spike la política de `delivery`).
- Una mezcla de 30 s con rate 0,94–1,06 con `.timeDomain`: la deriva de los clics frente al plan
  ≤ 10 ms al final de la mezcla.

**Pendientes de dispositivo** (no bloquean el desarrollo, sí la activación por defecto, §8.2):
ausencia de clics audibles en el hardware, CPU media < 10 % sin drops con dos decks y EQ en un
iPhone 13, pantalla apagada durante horas, interrupciones reales (llamada, Siri), auriculares con
cable y Bluetooth, AirPlay y cambios de red reales. El simulador usa la CPU y la salida de audio
del Mac, así que no sirve para estos casos.

## 4. Arquitectura nativa

Módulos Swift en `app/listen/ios/App/App/Playback/`, con nombres paralelos a Android para facilitar
la revisión cruzada. Cada pieza pura (sin AVFoundation) vive en su propio fichero y tiene tests
XCTest.

```text
CrateNativePlaybackPlugin (CAPPlugin, @MainActor)
  └─ NativePlaybackCoordinator (dueño único del estado; actor principal)
       ├─ NativeQueueState            cola, revisiones, native-owned, appendedSequence        [puro]
       ├─ NativeMixController         decks activo/standby, disparo y ejecución de planes
       │    ├─ NativeDeck ×2          AVPlayer + AVPlayerItem + tap; precarga en standby
       │    ├─ NativeTransitionPlan   validación del plan frente a pista, duración y capacidades [puro]
       │    ├─ MixEnvelope            curvas equal-power y dj-blend, bass handoff             [puro]
       │    └─ DeckAudioTap           ganancia, biquad de graves y EQ sobre el PCM (C/Swift, sin locks)
       ├─ NativeEqState               10 bandas, rampas                                        [puro]
       ├─ NativeStreamLoader          AVAssetResourceLoaderDelegate: auth + caché de disco
       ├─ NativeStreamCache           LRU 1 GiB, misma política que Android                    [puro]
       ├─ NativeContinuationClient    token crv_, refill en segundo plano                      [puro + URLSession]
       ├─ NativePlayReporter          checkpoints y eventos de escucha
       ├─ NativePlayOutbox            cola persistente (fichero en Application Support)        [puro]
       ├─ NativeDurableEventLog       eventos durables con secuencia y ack                     [puro]
       ├─ PlaybackCheckpointStore     reanudación tras kill, sin URLs ni credenciales          [puro]
       ├─ NowPlayingController        MPNowPlayingInfoCenter + MPRemoteCommandCenter
       └─ AudioSessionCoordinator     categoría, activación, interrupciones, rutas, media reset
```

Reglas:

- **Un solo hilo de estado.** El coordinador y el plugin son `@MainActor`. Los taps de audio no
  tocan estado compartido: leen parámetros publicados con atómicos (ganancia objetivo, coeficientes)
  y nunca reservan memoria ni bloquean.
- **El tiempo musical lo marca el reloj de audio.** El disparo de una transición se programa con
  `addBoundaryTimeObserver` y `atHostTime`, no con timers de JS ni de la UI.
- **Now Playing y comandos remotos pasan a nativo** cuando el motor nativo está activo; JS deja de
  publicarlos, igual que en Android (`src/contexts/use-media-session.ts:69,222`). El
  `CrateMediaSessionPlugin` actual desaparece en el corte (§8.3); sus máquinas de estado
  (interrupción, carátula) pasan a `NowPlayingController` y `AudioSessionCoordinator`, y el selector
  de salida AirPlay pasa al plugin nativo de reproducción.
- **Audio session.** Categoría `.playback`, modo `.default`, política `.longFormAudio`
  (route sharing de AirPlay). Se activa al reproducir, no en cada actualización. Se observan
  interrupciones, cambios de ruta (pausa al desconectar auriculares) y `mediaServicesWereReset`
  (reconstruir decks).
- **Red.** `NWPathMonitor` sustituye a la política de recuperación de red de Android: reintenta al
  volver la red y emite `error` con `networkRecoverable`.

## 5. Contrato JS↔nativo

El plugin iOS se registra con el mismo nombre, `CrateNativePlayback`, y expone los mismos métodos y
eventos que `src/lib/android-native-engine.ts:91-180`:

- Estado: `getState`, `getQueue`, `drainEvents`, `getDurableEvents`, `ackEvents`.
- Cola: `setQueue`, `appendTracks`, `insertTrack`, `removeTrack`, `reorderTrack`,
  `getAppendedTracks`.
- Transporte: `play`, `pause`, `stop`, `seekTo`, `jumpTo`, `next`, `previous`.
- Ajustes: `setRepeat`, `setCrossfadeMs`, `setVolume`, `setPlaybackRate`, `setEq`.
- Smart Mix: `setTransitionPlans` → `{accepted}`, `setContinuation`.
- Eventos: los de `EngineEventMap` (`src/lib/playback-engine.ts:184-211`) más
  `continuationAuthorizationRequired`, `crossfadeChanged` y `eqChanged`, que Android ya emite y
  ahora se tipan en JS.

Cambio aditivo en ambos plugins: `getCapabilities()` devuelve
`{platform, contractVersion, crossfade, eq, beatmatch, bassHandoff, streamCache, nativePlayReporting}`.
JS deja de deducir capacidades de la plataforma y las lee del motor. Android lo implementa
devolviendo lo que ya soporta; no cambia su comportamiento.

`checkPermissions`/`requestPermissions` (notificaciones) no aplican en iOS y devuelven `granted`.
Los métodos de Android Auto (`CrateDevice`) no forman parte de este contrato.

Los fixtures de contrato (payloads de ejemplo de cada método y evento) se extraen a
`app/listen/src/lib/native-playback-contract.fixtures.json` y se validan en Vitest, en JUnit y en
XCTest para que las tres partes no diverjan.

## 6. Cambios en JS (Listen)

El gating actual está repartido en unos 30 ficheros con `shouldUseAndroidNativePlayer()`,
`isAndroidNativePlayerAvailable()` y `target: "android-native"`. Se generaliza sin cambiar
comportamiento en Android:

1. Nuevo `src/lib/native-playback-runtime.ts`: `isNativePlayerAvailable()`,
   `shouldUseNativePlayer()`, `nativePlayerPlatform()` y `nativeCapabilities()`. El preference key
   de desactivar el player nativo se conserva.
2. `android-native-engine.ts` pasa a `native-playback-engine.ts`: el cliente del plugin no depende
   de la plataforma. Lo específico de Android (permisos de notificación, `CrateDevice`, entrega de
   assets offline) queda en módulos con nombre de plataforma.
3. `target: "android-native"` → `target: "native"` en `player-engine-adapter.ts`, `player-utils.ts`
   y los consumidores. La resolución de URLs y assets offline se decide por `nativePlayerPlatform()`
   donde difiera (`offline-native-assets.ts:687-697`).
4. `registerNativeMixRuntime`, `isNativeMixRuntime` y `SmartMixSettings` leen
   `nativeCapabilities()`.
5. `SmartMixCapabilities.androidBeatmatch`/`androidBassHandoff` → `nativeBeatmatch` y
   `nativeBassHandoff`, intersectados con la capacidad del motor.
6. `use-media-session.ts` se salta cuando hay player nativo, en cualquier plataforma.
7. Ninguna plataforma con motor nativo vuelve al motor web. En Android se borra la preferencia
   `crate-native-player-disabled` (no tenía UI; solo se activaba a mano en `localStorage`) en la
   fase 2. En iOS, tras el corte (§8.3), el motor nativo es el único. `shouldUseNativePlayer()`
   desaparece y queda `isNativePlayerAvailable()`. `GaplessWebEngine` sigue existiendo
   para la web (PWA) y el escritorio (Tauri), que no tienen motor nativo; se le quitan las ramas
   específicas de iOS.

Este paso se hace en una fase propia (fase 2), antes de que exista el motor iOS, con la suite de
Vitest de Listen en verde y sin cambios funcionales en Android.

## 7. Cambios en servidor

- `app/crate/api/capabilities.py`: la capacidad `android_beatmatch` se publica también como
  `native_beatmatch` (y bass handoff si aplica). Se mantiene `android_beatmatch` como alias mientras
  haya clientes Android distribuidos que lo lean. `config.py` gana el flag
  `ios_beatmatch_enabled()` para activar iOS por separado durante el rollout.
- Continuación, planes y play events ya son endpoints compartidos; no cambian. El `source` de los
  eventos nativos distingue `ios-native` para la observabilidad.
- Tests pytest de la respuesta de capacidades con ambos nombres.

## 8. Fases

El plan de implementación detallará tareas, tests y evidencias. Orden y puertas:

| Fase | Alcance                                                                                                     | Puerta de salida                                                                          |
| ---- | ----------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| 0    | Arreglos del Swift actual y target XCTest real (§8.1)                                                       | XCTest en simulador verde en CI; Cast, interrupciones y auriculares quedan pendientes de dispositivo |
| 1    | Spike del deck (§3)                                                                                         | Umbrales de simulador medidos y registrados; decisión A o B confirmada por Diego          |
| 2    | Generalizar el gating JS y `getCapabilities` en Android (§6) y capacidades en servidor (§7)                 | Vitest, JUnit y pytest verdes; Android sin cambios funcionales en dispositivo Android     |
| 3    | Motor básico: cola, gapless, segundo plano, Now Playing, comandos remotos, interrupciones, checkpoint       | Un álbum completo con pantalla apagada sin huecos; reanudación tras kill                  |
| 4    | Play reporting nativo con outbox y eventos durables; continuación nativa; **corte** (§8.3)                  | Radio de 2 h con pantalla apagada sin parar ni perder escuchas; motor web retirado de iOS |
| 5    | Crossfade adaptativo con planes y EQ; caché de streams                                                      | Planes aceptados y ejecutados; EQ sin clics; caché respeta 401/403                        |
| 6    | Beatmatch y bass handoff, detrás de `ios_beatmatch_enabled`                                                 | Error de fase dentro del umbral en la batería de transiciones de referencia               |
| 7    | Descargas offline con `URLSession` en segundo plano                                                         | Descarga de un álbum con la app suspendida                                                |

CarPlay, Siri/App Intents, Live Activities y play reporting con Cast quedan fuera y se diseñan
después de la fase 4.

Las puertas que mencionan pantalla apagada, auriculares o duración se validan en simulador
(bloqueo con el simulador, app en segundo plano, Network Link Conditioner del Mac) y quedan además
registradas como pendientes de dispositivo (§8.2).

### 8.2 Validación sin iPhone físico

Mientras no haya un iPhone 13 disponible:

- Cada fase cierra con su puerta en simulador y deja las comprobaciones de dispositivo en una tabla
  de pendientes del plan, con el procedimiento exacto para ejecutarlas.
- Durante las fases 3 y 4 el motor nativo convive con el web detrás del flag de build
  `VITE_IOS_NATIVE_PLAYER`, solo en builds de desarrollo y para poder comparar. El flag desaparece
  en el corte.
- Riesgo aceptado (decisión de Diego, 2026-12-11): el corte se hace con validación en simulador.
  Lo que solo se ve en dispositivo (tabla de pendientes) se comprobará en cuanto haya un iPhone, sin
  vuelta atrás al motor web; los fallos se corrigen en el motor nativo.

### 8.3 Corte: el motor nativo sustituye al web en iOS

Al cerrar la fase 4 el motor nativo cubre todo lo que hace hoy el camino web en iOS (reproducción,
segundo plano, Now Playing, offline, play reporting, continuación) y además reanuda tras kill. En
ese momento, en el mismo cambio:

- El motor nativo pasa a ser el único en iOS: `isNativePlayerAvailable()` es true siempre en iOS y
  se borra el flag `VITE_IOS_NATIVE_PLAYER`.
- Se borran `CrateMediaSessionPlugin.swift` y su cliente JS para iOS; lo que se reutiliza ya vive
  en el motor (§4).
- Se borran las ramas de iOS del camino web: `isIosRuntime` y similares en `GaplessWebEngine`,
  `mobile-audio-mode.ts`, `gapless-player.ts`, el refill y el tracker de JS cuando solo existían
  para iOS. Los tests de esas ramas se borran con ellas.
- `GaplessWebEngine` se mantiene para web y Tauri.

Crossfade, EQ y Smart Mix llegan después (fases 5 y 6) sobre un motor que ya es el único.

### 8.1 Fase 0: arreglos del Swift actual

Defectos encontrados en la revisión del 2026-12-11. Rutas relativas a `app/listen/ios/App/App/`.

**Hilos y concurrencia**

- `CrateCastPlugin.swift`: todas las llamadas a `GCKCastContext`, `sessionManager` y
  `GCKRemoteMediaClient` (`:96-345`) se ejecutan en el hilo de Capacitor; Google exige el hilo
  principal. Marcar el plugin `@MainActor` o despachar a main.
- `CrateCastPlugin.swift`: `pendingOperations` se escribe en el hilo del bridge (`:438`) y se borra
  en callbacks de main (`:684-711`). Unificar en main y asignar `request.delegate` antes de que la
  petición pueda completarse.
- `CrateMediaSessionPlugin.swift`: `handleRouteChanged` (`:275-282`) quita una vista fuera de main.
- `CrateMediaSessionPlugin.swift`: `lastKnownIsPlaying`, `interruptionState`, `activationState` y
  `artworkState` se modifican desde tres hilos. Confinar a main.
- `CrateSocialSharePlugin.swift:56`: `canOpenURL` fuera de main.

**Comportamiento**

- `CrateMediaSessionPlugin.swift:60`: `update()` vuelve a activar la sesión de audio cada segundo,
  también durante una interrupción. Activar solo al pasar a reproducir y nunca con la interrupción
  en curso. Configurar la categoría una vez, no en cada `update()` (`:194-204`).
- Promesas que nunca se resuelven: `queueInsert`, `queueRemove`, `queueReorder` (`:179,197,211`) y
  `queueJumpTo` sin `mediaStatus` (`:269`) en `CrateCastPlugin.swift`. Rechazar con error tipado.
- `retainUntilConsumed: true` en todos los eventos: un `play` de la pantalla de bloqueo o un
  `audio-interruption-resume` antiguos pueden reproducirse al volver el listener. Retener solo
  eventos de estado idempotentes; los comandos no se retienen. Los `playbackState` frecuentes de
  Cast no se retienen.
- `endSession` emite `sessionChanged` dos veces (`:330` y el delegado `:675`).
- Falta `togglePlayPauseCommand`: el botón único de auriculares con cable y algunos Bluetooth no
  hace nada.
- Now Playing: publicar `playbackRate = 0` mientras hay buffering, el tipo de medio y la posición
  en la cola.
- Carátula offline: `MediaSessionArtworkState.swift:22` solo acepta http/https y JS envía siempre
  la URL remota (`src/contexts/use-media-session.ts:229`). Aceptar `file://` del contenedor de la
  app y enviar la ruta local cuando la pista está descargada.
- Observar `AVAudioSession.mediaServicesWereResetNotification`.
- `CrateOfflineIntegrityPlugin.swift:63`: `verifyAssets` borra ficheros. Separar verificar y
  purgar, y resolver symlinks en la comprobación de ruta.
- Los textos del selector de salida ("Choose output", "Close") están en inglés literal: pasarlos
  desde JS con las claves de traducción de Listen.
- iOS ignora `suppressControl` y `showSystemOutputSwitcher` que manda el bridge: implementarlos o
  quitarlos del contrato.
- Instagram Stories: comprobar en la documentación vigente de Meta si exige `source_application`
  y añadirlo si es así.

**Proyecto y build**

- `Info.plist:56`: `UIRequiredDeviceCapabilities` = `armv7` → `arm64`.
- Alinear el deployment target (16.4 en el proyecto y el Podfile, `.v16` en `CapApp-SPM`).
- `SWIFT_VERSION` 5.0 → 5.10 o superior con comprobación de concurrencia `complete` en los
  ficheros nuevos y `targeted` en el resto.
- El bloque `#if canImport(GoogleCast) … #else` repetido 14 veces se sustituye por un único punto
  de entrada que rechaza las llamadas cuando el SDK no está.
- Configurar el contexto de Cast en `didFinishLaunching`, no en `load()` del plugin.
- Target XCTest real en `App.xcodeproj`, con los contratos actuales de `AppTests/` migrados a
  `XCTestCase` y ejecutados con `xcodebuild test` en un simulador iOS en `build-ios.yml`. El
  contrato de Keychain pasa a ejecutarse contra el Keychain de iOS.

Cada arreglo lleva su test: XCTest para la lógica pura y para el confinamiento a main (aserciones
de `Thread.isMainThread` con dobles de los SDK), Vitest para los cambios en JS.

## 9. Distribución

La distribución de iOS sigue la propuesta de AltStore (`2026-10-21-crate-ios-altstore-distribution.md`).
Este diseño solo usa capacidades disponibles con cualquier firma: background audio, Keychain y
`URLSession` en segundo plano. CarPlay necesita un entitlement que Apple concede a la cuenta del
editor; con la firma gratuita de AltStore Classic no está disponible. Por eso queda fuera.

## 10. Riesgos

| Riesgo                                                                   | Mitigación                                                                                          |
| ------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------- |
| Los taps no ofrecen la precisión o la estabilidad necesarias             | Spike con umbrales (fase 1); `NativeDeck` permite cambiar a AVAudioEngine sin tocar el contrato     |
| La política de `delivery` sirve formatos que AVPlayer no reproduce       | Comprobar en el spike los formatos reales; el servidor ya transcodifica por perfil                  |
| Divergencia del contrato entre Android e iOS                             | Fixtures compartidos validados en Vitest, JUnit y XCTest                                            |
| Regresión en Android al generalizar el gating                            | Fase 2 separada, sin cambio funcional y con prueba en dispositivo                                   |
| Google Cast solo por CocoaPods                                           | Fuera de alcance; comprobar el estado de CocoaPods trunk y la disponibilidad del SDK por SPM aparte |
| Pruebas de audio en CI imposibles                                        | Lógica pura en XCTest; la parte de audio se valida en dispositivo con grabación de salida (`TEST_GAP:` en el código) |

## 11. Preguntas abiertas

1. ¿Se mantiene el alias `android_beatmatch` hasta una versión concreta o indefinidamente?

Resueltas el 2026-12-11: la referencia es un iPhone 13 con iOS 18; el motor nativo sustituye al
web en iOS al cerrar la fase 4, sin fallback, aunque la validación de dispositivo quede pendiente
(§8.2, §8.3).
