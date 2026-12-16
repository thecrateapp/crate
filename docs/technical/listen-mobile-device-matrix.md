# Listen mobile physical-device matrix

This matrix is a release-blocking checklist for native Listen builds. It must
be completed against the exact signed candidate and compatible backend before
promotion beyond the internal cohort.

Do not record account names, tokens, OAuth callback URLs or local media paths.
Attach screenshots or redacted logs to the release evidence instead.

## Candidate

| Field                    | Value   |
| ------------------------ | ------- |
| App version / build      | Pending |
| Commit                   | Pending |
| Backend version          | Pending |
| Test node                | Pending |
| Tester / date            | Pending |
| Automated mobile CI      | Pending |
| Signed artifact checksum | Pending |

`Pending` is not a pass. A release remains blocked until every P0 row is
recorded as `Pass` on the required platforms.

## Platforms

| ID  | Required target                                    | Device / OS | Result  |
| --- | -------------------------------------------------- | ----------- | ------- |
| A24 | Android API 24 physical device or release emulator | Pending     | Pending |
| AC  | Current Android physical device                    | Pending     | Pending |
| CA  | Chrome Android on the current physical device      | Pending     | Pending |
| IP  | Current supported iPhone                           | Pending     | Pending |
| ID  | iPad when the release declares iPad support        | Pending     | Pending |

## Authentication and identity

Run the applicable rows on A24, AC and IP. Repeat server switching on AC and
IP with a first-party and a self-hosted HTTPS node.

| Priority | Scenario                                                          | A24 | AC  | IP  | Evidence |
| -------- | ----------------------------------------------------------------- | --- | --- | --- | -------- |
| P0       | Password login from a clean install                               |     |     |     |          |
| P0       | Google/Apple OAuth cold-start callback and one-time code exchange |     |     |     |          |
| P0       | Upgrade migrates the existing token to Keystore/Keychain          |     |     |     |          |
| P0       | Home, followed artists, liked tracks and saved albums match web   |     |     |     |          |
| P0       | Followed playlists match web                                      |     |     |     |          |
| P0       | Switch server without leaking credentials or media tickets        |     |     |     |          |
| P0       | Expired access token refreshes without an empty-state flash       |     |     |     |          |
| P0       | Logout/revocation clears secrets and protected cached state       |     |     |     |          |
| P1       | Disabled exchange shows a recoverable compatibility error         |     |     |     |          |

The Collection parity row must exercise both routing paths: playlists are
served by FastAPI, while Home and the artist/album/track user collections may
be served by the Go readplane.

## Playback, background and routes

| Priority | Scenario                                                        | A24 | AC  | CA  | IP  | Evidence |
| -------- | --------------------------------------------------------------- | --- | --- | --- | --- | -------- |
| P0       | Two tracks advance without a duplicate skip or stalled queue    |     |     |     |     |          |
| P0       | Lock-screen controls and metadata survive a track transition    |     |     |     |     |          |
| P0       | Bluetooth/car controls survive a track transition               |     |     |     |     |          |
| P0       | Pause/resume after backgrounding has no pop or stale playback   |     |     |     |     |          |
| P0       | Android HTTPS playback sends bearer auth without query secrets  |     |     | NA  | NA  |          |
| P0       | Offline track starts with the server unavailable                |     |     |     |     |          |
| P0       | Process death restores safe queue metadata without stream URLs  |     |     | NA  |     |          |
| P1       | Noisy-audio/headset removal pauses predictably                  |     |     |     |     |          |
| P1       | AirPlay/output route selection updates without losing the queue | NA  | NA  | NA  |     |          |

## Offline, artwork and sharing

| Priority | Scenario                                                       | A24 | AC  | IP  | Evidence |
| -------- | -------------------------------------------------------------- | --- | --- | --- | -------- |
| P0       | Album download pauses in background and resumes in foreground  |     |     |     |          |
| P0       | Integrity mismatch is removed and repaired on the next sync    |     |     |     |          |
| P0       | Download concurrency remains bounded and UI remains responsive |     |     |     |          |
| P0       | Album and artist artwork render on Home and Collection         |     |     |     |          |
| P1       | Lock-screen artwork is sharp and memory remains bounded        |     |     |     |          |
| P1       | Cast discovery is visible only when the native SDK is present  |     |     |     |          |
| P1       | Instagram story generation restores UI after success/failure   |     |     |     |          |

## Install, upgrade and rollback

| Priority | Scenario                                                                   | A24 | AC  | IP  | Evidence |
| -------- | -------------------------------------------------------------------------- | --- | --- | --- | -------- |
| P0       | First stable-signed Android install documents the one-time debug uninstall |     |     | NA  |          |
| P0       | Stable-signed release upgrades the previous stable-signed candidate        |     |     |     |          |
| P0       | Cold-start deep link reaches the exact OAuth callback                      |     |     |     |          |
| P0       | Backend exchange flag rollback leaves existing sessions working            |     |     |     |          |
| P1       | Reinstall produces a new device-local credential envelope                  |     |     |     |          |

The first production-signed Android build cannot update a previously
debug-signed beta because Android requires matching signing identities. That
transition must fail safely, then succeed after one documented
uninstall/reinstall. Verify that server-side library data is preserved and
warn that device-local offline downloads and app settings are removed. Every
later candidate signed by the stable release key must upgrade in place.

## Motor nativo de iOS y descargas en segundo plano

Filas del plan `docs/plans/2026-12-11-listen-ios-native-playback-plan.md` («Pendientes de
dispositivo»), que solo se pueden comprobar en un iPhone: el motor nativo (`CrateNativePlayback`)
es el único camino de reproducción en iOS y el simulador no mide CPU, clics audibles ni rutas
físicas. Referencia: iPhone 13 con iOS 18 (columna IP). D-18 es de Android (columna AC). Se
marcan en la columna de la plataforma y se copia el resultado a la tabla del plan.

| ID   | Fase | Comprobación                                                                                                 | Procedimiento                                                                                                              | AC  | IP  | Evidencia |
| ---- | ---- | ------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- | --- | --- | --------- |
| D-01 | 0    | Cast: conectar, cola, saltos y desconexión sin cuelgues ni promesas pendientes                               | Chromecast en la misma red; checklist de `ios-release-and-cast.md`                                                         | NA  |     |           |
| D-02 | 0    | Llamada y Siri: pausa y reanuda una vez, sin recuperar la sesión durante la llamada                          | Llamada entrante y Siri con música sonando                                                                                 | NA  |     |           |
| D-03 | 3    | Botón de auriculares con cable y Bluetooth: play/pause                                                       | EarPods y auriculares Bluetooth                                                                                            | NA  |     |           |
| D-04 | 3    | Desconectar auriculares pausa                                                                                | Quitar auriculares con música sonando                                                                                      | NA  |     |           |
| D-05 | 1    | Mezcla sin clics; CPU < 10 % con dos decks y EQ, con `.spectral` y con `.timeDomain`                         | Instruments (Time Profiler) durante una mezcla; si `.spectral` no cabe, cambiar `NativeStartSchedule.stretchAlgorithm`     | NA  |     |           |
| D-06 | 3    | Álbum completo con la pantalla bloqueada                                                                     | Álbum de ≥ 60 min, pantalla bloqueada, sin tocar el teléfono                                                               | NA  |     |           |
| D-07 | 3    | AirPlay                                                                                                      | Enviar a un receptor AirPlay y volver                                                                                      | NA  |     |           |
| D-08 | 4    | Radio de 2 h con la pantalla bloqueada sin parar ni perder escuchas                                          | Radio de artista; comparar las escuchas del servidor con las pistas sonadas                                                | NA  |     |           |
| D-09 | 4    | Cambio de Wi-Fi a datos y túnel sin red                                                                      | Desactivar la Wi-Fi a mitad de pista; modo avión 30 s                                                                      | NA  |     |           |
| D-10 | 6    | Beatmatch audible y estable, con bass handoff                                                                | Radio de electrónica con `CRATE_IOS_BEATMATCH_ENABLED`; pulsos alineados, un solo bajo y vuelta al tempo en unos 4 s       | NA  |     |           |
| D-11 | 7    | Descarga de un álbum con la app suspendida y tras matarla: lo terminado se reclama sin volver a transferirse | Álbum de ≥ 10 pistas; bloquear 10 min; repetir hasta que iOS mate Listen y forzando el cierre; comparar con las peticiones | NA  |     |           |
| D-12 | 1    | Constante c (≈ 0,24 s) de `setRate(_:time:atHostTime:)` y latencia de 8 ms de `.timeDomain`                  | `testScheduledStartLeadByRate` y `testStartLatencyByRate` en el iPhone                                                     | NA  |     |           |
| D-13 | 3    | `mediaServicesWereReset`: los decks se reconstruyen y la reproducción sigue donde estaba                     | Ajustes > Desarrollador > Restablecer servicios multimedia, con música sonando                                             | NA  |     |           |
| D-14 | 3    | Un solo Now Playing y cada comando remoto actúa una vez                                                      | Pantalla de bloqueo, Centro de control y auriculares                                                                       | NA  |     |           |
| D-15 | 3    | El selector de salida abre AirPlay y VoiceOver lee su etiqueta traducida                                     | Menú Salida > rutas del sistema con VoiceOver, en dos idiomas                                                              | NA  |     |           |
| D-16 | 5    | Crossfade sin clics al empezar, en el relevo, al completar y al cancelar; lead de 500 ms suficiente          | Radio con Smart Mix; pausa, seek y siguiente a mitad de una mezcla                                                         | NA  |     |           |
| D-17 | 5    | EQ sin clics al mover bandas, al aplicar un preset y al activarla o desactivarla                             | Arrastrar bandas y cambiar presets con un tono y con música                                                                | NA  |     |           |
| D-18 | 5    | Una pista revocada en caché falla; en modo avión la cacheada suena; latencia desde caché con red lenta       | Precargar un álbum, revocar la sesión y reproducir; modo avión y reproducir; perfil de red lenta, arrancar y hacer seek    |     | NA  |           |

La columna Fase es la fase del plan que añadió la fila. Estas filas aún no tienen prioridad de
release: el plan las deja fuera de las puertas de sus fases y del corte al motor nativo (riesgo
aceptado, plan §Restricciones globales). Antes de promocionar una build de iOS fuera de la cohorte
interna hay que asignarles P0 o P1 aquí, y las P0 pasan a bloquear como el resto de la matriz.

## Sign-off

Release sign-off requires:

1. all P0 rows green;
2. no unexplained crash, ANR, playback transition or auth failure;
3. automated gates green on the same commit;
4. signed artifact checksums attached to the release;
5. the previous compatible client and the OAuth exchange kill switch kept
   available throughout the rollback window.
