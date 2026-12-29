# Crate Desktop en macOS: plan de mejoras

**Objetivo:** corregir los defectos de la app de escritorio en macOS, cerrar los riesgos de la cadena
de release y acercar el Mac a lo que ya tienen Linux y las apps móviles. Las fases van de más a menos
urgente; cada una se puede cerrar y publicar sola.

**Origen:** análisis de solo lectura del 2026-12-29 (shell Rust, frontend en Tauri, build y
seguridad) sobre `main` en `710a0df9d`. Entre ese commit y `6eaa1f1f5` solo cambió una línea de
`app/listen/src/contexts/player-types.ts`, así que las referencias siguen siendo válidas.

**Stack:** Tauri 2 (Rust, objc2), React 19 + Vitest en `app/listen` y `app/listen-desktop`,
GitHub Actions (`.github/workflows/build-desktop.yml`), Sentry.

## Restricciones globales

- Las reglas de `app/listen-desktop/AGENTS.md` mandan sobre este plan. En particular:
  - firma ad-hoc en todos los builds de macOS, sin Developer ID ni notarización;
  - no cambiar el `identifier` (`app.cratemusic.crate.desktop`);
  - no rotar la clave del updater ni debilitar el ACL del llavero (riesgo aceptado R11);
  - mantener `"backgroundThrottling": "disabled"`;
  - todo comando nativo nuevo lleva función en `src-tauri/src`, registro en `lib.rs`, capability si
    hace falta y test en Rust;
  - el código de Listen que distingue escritorio usa `isTauriRuntime`.
- Linux y Windows no cambian de comportamiento salvo que la tarea lo diga. Una tarea que toque código
  compartido ejecuta los tests de las tres plataformas que le afecten.
- Una rama por fase desde `main`, commits por tarea con Conventional Commits y sin atribución de IA.
- Tests por tarea: `cargo test --locked --manifest-path app/listen-desktop/src-tauri/Cargo.toml`,
  `npm run --workspace=app/listen-desktop test`, `npm run --workspace=app/listen-desktop typecheck`
  y los Vitest de `app/listen` afectados. Lo que no se pueda automatizar va a `SMOKE.md`.
- Estado de cada hallazgo:
  - **Confirmado en código:** revisado en el fuente.
  - **Por verificar:** deducido del código o de la documentación, falta probarlo en un Mac. La fase
    0 lo decide antes de tocar nada.

## Fase 0: verificación en un Mac

Antes de corregir, confirmar en un build release (arm64) lo que el análisis no pudo probar. Cada
punto termina con "se reproduce" o "no se reproduce" y una nota en este plan.

| Id   | Comprobación                                                                                                                           | Afecta a |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------- | -------- |
| V-01 | "Siguiente" desde la bandeja y desde el menú Playback salta una o dos pistas.                                                          | 1.1      |
| V-02 | "Quit Crate" desde la bandeja: ¿se registra la escucha en curso?                                                                       | 1.1      |
| V-03 | Teclas multimedia y Centro de control: ¿una acción por pulsación? ¿Hay dos entradas de Now Playing durante la fase HTML5 de una pista? | 1.4      |
| V-04 | Cerrar la ventana en pantalla completa: ¿queda un Space negro?                                                                         | 1.3      |
| V-05 | Clic derecho en zona vacía: ¿sale el menú de WebKit (Reload/Back)?                                                                     | 4.6      |
| V-06 | Memoria de WebContent con una mezcla de 1 h en cola (Monitor de Actividad).                                                            | 1.2      |
| V-07 | Red (Monitor de Actividad o `nettop`): ¿cada pista se descarga dos veces?                                                              | 3.1      |
| V-08 | `pmset -g assertions` mientras suena: ¿coreaudiod impide el reposo por inactividad?                                                    | 5.6      |
| V-09 | `createMediaElementSource` en WKWebView: ¿falla o funciona enrutar HTML5 por WebAudio?                                                 | 3.1      |
| V-10 | App abierta desde Descargas sin moverla (App Translocation): ¿funciona el updater?                                                     | 2.6      |
| V-11 | `sentry` 0.44: ¿`auto_session_tracking` está desactivado por defecto? (en el código fuente del crate)                                  | 2.5      |

**Hecho cuando:** la tabla tiene resultado en cada fila y las tareas afectadas se ajustan o se
descartan.

## Fase 1: defectos de comportamiento

### 1.1 Un solo manejador de menú en macOS

- **Hallazgo (confirmado en código):** en macOS se registran `Builder::on_menu_event`
  (`src-tauri/src/lib.rs:1532`) y `TrayIconBuilder::on_menu_event` (`lib.rs:1473`), los dos con
  `handle_playback_menu_event`. Según la documentación de Tauri, el del tray también es global, así
  que cada clic se procesa dos veces: "Siguiente" salta dos pistas y el segundo "Quit" entra por
  `graceful_exit.rs:35-37` y sale sin esperar a Listen.
- **Cambio:** registrar el manejador una sola vez en macOS (quitar el del tray con `cfg`), sin tocar
  Linux ni Windows.
- **Tests:** test en Rust que cuente las invocaciones a partir de un evento de menú, si Tauri lo
  permite con `tauri::test`; si no, `TEST_GAP:` y fila en `SMOKE.md` (V-01, V-02).

### 1.2 Tope de memoria en la decodificación WebAudio

- **Hallazgo:** `app/listen/src/lib/gapless-player.ts:51,254` mantiene 2 pistas decodificadas en
  PCM float32 sin límite de duración. Una mezcla de 1 h son ~1,3 GB; WKWebView puede matar
  WebContent.
- **Cambio:** a partir de un umbral (propuesta: 20 min o el tamaño estimado en PCM), la pista no se
  decodifica en WebAudio y se queda en HTML5. Valorar en Mac precargar decodificada solo la
  siguiente.
- **Tests:** Vitest de la decisión por duración y tamaño; medición en la fila V-06 antes y después.

### 1.3 Cerrar en pantalla completa

- **Hallazgo:** `lib.rs:1282-1285` oculta la ventana al cerrarla, también en pantalla completa.
- **Cambio:** si la ventana está en pantalla completa, salir de ella y luego ocultarla.
- **Tests:** fila en `SMOKE.md` (V-04).

### 1.4 Una sola fuente de Now Playing

- **Hallazgo (por verificar, V-03):** `app/listen/src/contexts/use-media-session.ts:61-105,156+`
  también actúa en Tauri (solo excluye `isNative`), a la vez que Rust escribe en
  `MPNowPlayingInfoCenter`.
- **Cambio:** si V-03 lo confirma, desactivar la MediaSession web en macOS Tauri y dejar solo la
  nativa.
- **Tests:** Vitest de que en Tauri macOS no se registran handlers de `navigator.mediaSession`.

### 1.5 La ventana oculta baja el ritmo de render

- **Hallazgo (confirmado en código):** el committer de `use-player-runtime-state.ts:241` usa
  `isWindowHidden()` (`app/shared/ui/lib/motion-gate.ts`), que solo lee
  `data-crate-window="hidden"`. En macOS `desktop_window_visibility` devuelve `None`
  (`lib.rs:860-871`) y, con el throttling desactivado, el player sigue re-renderizando 4 veces por
  segundo con la ventana cerrada.
- **Cambio:** publicar la visibilidad también en macOS (`NSWindow.occlusionState` o los eventos
  de ocultar y mostrar la ventana del propio shell) para que `data-crate-window` valga `hidden`.
  Alternativa mínima: que `isWindowHidden` mire además `document.visibilityState`, comprobando
  antes que WKWebView lo cambia al ocultar la ventana.
- **Tests:** Rust del cálculo de visibilidad; Vitest de `motion-gate`.

## Fase 2: seguridad de la release y observabilidad

### 2.1 Firmar las actualizaciones en un job aislado

- **Hallazgo (confirmado en código):** `TAURI_SIGNING_PRIVATE_KEY` está en el entorno de todo el
  build (`build-desktop.yml`, pasos de build de los tres sistemas), que ejecuta `npm` y `cargo` con
  todas las dependencias. Una dependencia comprometida podría firmar una actualización para todos
  los clientes, y la clave no se puede rotar sin dejarlos sin updater.
- **Cambio:** compilar sin la clave y firmar los `.app.tar.gz`, el AppImage y el NSIS con
  `tauri signer sign` en un job aparte, sin checkout de dependencias, que solo recibe los artefactos.
  `scripts/tauri-cli.mjs` sigue añadiendo `createUpdaterArtifacts`, pero sin firmar.
- **Tests:** ampliar `app/tests/test_desktop_workflow.py` para exigir que la clave solo aparezca en
  el job de firma; `scripts/updater-manifest.mjs` sigue fallando si falta algún `.sig`.

### 2.2 Fijar las actions por SHA

- **Cambio:** sustituir `@v6`, `@v3`, `@stable`, etc. por SHA con comentario de versión en
  `build-desktop.yml`.
- **Tests:** guardia en `test_desktop_workflow.py` que rechace `uses:` sin SHA en ese workflow.

### 2.3 Release como borrador hasta tener `latest.json`

- **Hallazgo (confirmado en código):** `softprops/action-gh-release@v3` publica la release al
  terminar el primer job de la matriz, y `latest.json` llega al final. Mientras tanto el updater
  recibe 404, y si un job falla se queda así.
- **Cambio:** crear la release como borrador y publicarla en el job `updater-manifest` cuando ya
  existen todos los `.sig` y `latest.json`. Coordinar con los workflows de Android, iOS e
  Installer, que comparten release.
- **Tests:** guardia en `test_desktop_workflow.py`.

### 2.4 Tags de prerelease

- **Cambio:** pasar `prerelease: true` cuando el tag lleva sufijo (`-rc`, `-beta`) y no publicar
  `latest.json` en `releases/latest` para esas versiones.
- **Tests:** test del cálculo en `scripts/desktop-version.mjs`; guardia del workflow.

### 2.5 Sentry útil en el shell nativo

- **Hallazgo:** `scrub_native_event` (`observability.rs:138-153`) vacía stacktrace, threads y
  `debug_meta`, así que los dSYM y PDB subidos no simbolizan nada y los pánicos se agrupan mal.
  Además, `init_sentry` no activa `auto_session_tracking` (V-11).
- **Cambio:** conservar los frames quitando solo rutas absolutas y variables locales; activar las
  sesiones si V-11 confirma que están apagadas.
- **Tests:** ampliar los tests de `observability.rs` y `app/tests/test_sentry_desktop_contract.py`.

### 2.6 Detectar App Translocation

- **Hallazgo (por verificar, V-10):** `desktop_updates.rs:3-5` devuelve `true` fuera de Linux.
- **Cambio:** si la ruta del bundle contiene `/AppTranslocation/`, no ofrecer la actualización en
  sitio y pedir mover la app a `/Applications`. Copy en los ficheros de traducción.
- **Tests:** Rust de la detección por ruta.

### 2.7 Endurecer la ventana de Bandcamp y los comandos propios

- **Cambio:**
  - `on_navigation` en la ventana externa (`lib.rs:700-712`) que solo permita los dominios de
    Bandcamp y abra el resto en el navegador;
  - `AppManifest` en `build.rs` para que los comandos propios (`secure_session_*`, offline) solo
    los pueda invocar la ventana `main`.
- **Tests:** Rust del filtro de navegación.

## Fase 3: audio en WebKit

### 3.1 Una descarga por pista y EQ desde el segundo 0

- **Hallazgo (confirmado en código):** `releaseHTML5AfterDecode` y `routeHTML5ThroughWebAudio`
  solo están activos en Linux (`gapless-player.ts`). En Mac cada pista se descarga dos veces
  (fetch para WebAudio y `<audio preload=auto>`) y el EQ no actúa hasta que la pista pasa a WebAudio.
- **Cambio:** según V-07 y V-09, activar `releaseHTML5AfterDecode` en macOS y, si WebKit lo
  soporta bien, `routeHTML5ThroughWebAudio`. Si V-09 sale mal, documentarlo en `AGENTS.md`.
- **Tests:** Vitest de la configuración por plataforma; V-07 antes y después.

### 3.2 Posición a Now Playing solo con eventos

- **Hallazgo:** `use-media-session.ts:94-151` envía la posición por IPC cada segundo y la línea 83
  recrea `MediaMetadata` en cada play/pause.
- **Cambio:** enviar la posición en play, pause, seek y cambio de pista; MPNowPlaying extrapola con
  el rate. No recrear los metadatos si no cambia la pista.
- **Tests:** Vitest con temporizadores falsos que cuente las llamadas.

### 3.3 Atajos sin re-registro

- **Hallazgo:** `use-player-shortcuts.ts:96-109` vuelve a registrar el `keydown` en cada commit
  porque depende de `currentTime` e `isPlaying`, contra la regla del `AGENTS.md` raíz.
- **Cambio:** leerlos por ref, como `use-media-session.ts:39-59`.
- **Tests:** Vitest de que el listener se registra una vez.

## Fase 4: integración nativa en macOS

### 4.1 Seek, shuffle y repeat desde el Centro de control

- **Hallazgo (confirmado en código):** `macos_media_controls.rs` solo registra play, pause, toggle,
  previous y next.
- **Cambio:** `changePlaybackPositionCommand`, `changeShuffleModeCommand` y
  `changeRepeatModeCommand`, conectados a los comandos `seek`, `set_shuffle` y `set_repeat` que ya
  existen en `desktop_control.rs`. Devolver `NoActionableNowPlayingItem` sin sesión
  (`macos_media_controls.rs:766-771`).
- **Tests:** Rust de la traducción de eventos a comandos.

### 4.2 Atajos con Cmd y menú nativo completo

- **Cambio:**
  - aceleradores en el menú Playback: espacio, ⌘→ y ⌘← para pistas, ⌘↑ y ⌘↓ para volumen;
  - ⌘F/⌘K para buscar, ⌘, para ajustes, ⌘[ y ⌘] para navegar;
  - "Settings…" y "Check for Updates…" en el menú de la app;
  - textos del menú desde i18n en lugar de literales en inglés (`lib.rs:1387-1442`);
  - "Play" o "Pause" según el estado, también en el Dock (`macos_dock_menu.rs:76-88`), y la pista
    actual en el menú del Dock.
- **Tests:** Rust de la construcción del menú; Vitest de los atajos.

### 4.3 Barra de título integrada

- **Cambio:** `titleBarStyle: "Overlay"` en la ventana de macOS, hueco para los semáforos y
  `data-tauri-drag-region` en el topbar. Cuidado con el merge del array `windows` en
  `tauri.linux.conf.json`.
- **Tests:** fila en `SMOKE.md`; revisión visual con la maqueta V3.

### 4.4 Comandos de carátula fuera del hilo principal

- **Cambio:**
  - `cache_desktop_media_artwork` (`lib.rs:381`) pasa a `async` con `spawn_blocking`, como
    `store_launcher_art`;
  - los bytes se envían como `ArrayBuffer`, no como array JSON (`desktop-tray.ts:246`);
  - un solo cliente `reqwest` compartido (`macos_media_controls.rs:321`).
- **Tests:** los tests de Rust existentes, más uno del cliente compartido.

### 4.5 Excluir el audio offline de Time Machine

- **Cambio:** marcar `$APPLOCALDATA/offline-media` con `NSURLIsExcludedFromBackupKey` al crearlo.
- **Tests:** Rust que compruebe el atributo en un directorio temporal (solo macOS).

### 4.6 Sin menú contextual de WebKit

- **Cambio:** si V-05 lo confirma, anular `contextmenu` en zonas sin menú propio, dejando los
  campos de texto.
- **Tests:** Vitest del manejador.

## Fase 5: paridad con Linux

### 5.1 Socket de control en macOS

- **Cambio:** compilar `desktop_control.rs` también en macOS, con el socket en
  `~/Library/Application Support/app.cratemusic.crate.desktop/control.sock` (directorio 0700,
  socket 0600) en lugar de `XDG_RUNTIME_DIR`. Mismo protocolo 1. Habilita Raycast, Alfred,
  SketchyBar y scripts.
- **Tests:** los tests del socket que hoy son de Linux pasan a ejecutarse también en macOS.

### 5.2 MCP y `--launcher` en macOS

- **Cambio:** `desktop_mcp.rs` lee el estado de reproducción del mensaje `state` del socket en vez
  de MPRIS, y resuelve la ruta del socket por plataforma.
- **Tests:** tests del MCP contra un socket falso.

### 5.3 Caché de carátulas del lanzador

- **Cambio:** activar `desktop_launcher_art.rs` en macOS con la caché en
  `~/Library/Caches/app.cratemusic.crate.desktop/launcher-art/`.
- **Tests:** los existentes, ejecutados en macOS.

### 5.4 Notificaciones de pista

- **Cambio:** una notificación por pista nueva, solo reproduciendo y con la ventana sin foco, con
  carátula y la acción "Next" (`UNUserNotificationCenter` con categorías). Ajuste para
  desactivarlas. Nota: con firma ad-hoc, el permiso puede volver a pedirse tras cada actualización.
- **Tests:** Rust de la lógica de cuándo notificar (compartida con Linux).

### 5.5 Enlaces `cratemusic://` de contenido

- **Cambio:** `cratemusic://album/<id>`, `artist/<id>` y `track/<id>` abren la vista con
  `DesktopControlNavigator`. Validación estricta del enlace, como en el callback OAuth.
- **Tests:** Vitest y Rust del parser.

### 5.6 Reposo durante la reproducción

- **Cambio:** solo si V-08 muestra que coreaudiod no impide el reposo por inactividad: aserción
  `IOPMAssertion` (`PreventUserIdleSystemSleep`) mientras suena, nunca la de pantalla.
- **Tests:** Rust de la máquina de estados, compartida con `linux_sleep_inhibitor`.

## Fase 6: distribución

### 6.1 `.dmg` e instrucciones del primer arranque

- **Cambio:** generar un `.dmg` con acceso a `/Applications` además del `.app.zip`, y documentar en
  la web, en `app/docs` y en las notas de versión cómo abrir una app sin notarizar en macOS 15+
  (Ajustes del Sistema → Privacidad y seguridad → "Abrir igualmente").
- **Tests:** guardia de artefactos en `test_desktop_workflow.py`.

### 6.2 Prueba de arranque de macOS en CI

- **Cambio:** lanzar el `.app` arm64 en el runner con timeout y comprobar que el proceso sigue vivo
  y escribe su log de arranque, como la prueba de Windows.
- **Tests:** el propio job.

### 6.3 Canal beta

- **Cambio:** endpoint `beta.json` publicado en las prereleases y ajuste en Listen para elegir el
  canal. Depende de 2.4.
- **Tests:** test de `updater-manifest.mjs` para el canal beta; Vitest del ajuste.

### 6.4 Despliegue escalonado

- **Cambio:** porcentaje de despliegue en el manifiesto, evaluado en el cliente con un identificador
  estable de instalación.
- **Tests:** Vitest o Rust de la decisión por porcentaje.

## Fase 7: funciones nuevas

| Id  | Función                                                                                | Coste |
| --- | -------------------------------------------------------------------------------------- | ----- |
| 7.1 | Título de la pista en la barra de menús (`tray.set_title`), con ajuste para ocultarlo. | S     |
| 7.2 | Atajos globales configurables (`tauri-plugin-global-shortcut`).                        | S     |
| 7.3 | Mini player: ventana flotante siempre encima, reutilizando el reproductor de Listen.   | M     |
| 7.4 | Popover en la barra de menús con carátula y controles.                                 | M-L   |
| 7.5 | Selector de AirPlay (`AVRoutePickerView`) en la barra del reproductor.                 | M     |
| 7.6 | Abrir enlaces `cratemusic://` arrastrados al Dock y "Recientes" en el menú del Dock.   | S-M   |

Cada una con sus tests en Rust o Vitest y su fila en `SMOKE.md`. Las 7.3 y 7.4 necesitan diseño
visual aprobado con la maqueta V3 antes de implementarse.

## Fase 8: motor de audio nativo (exploratoria)

- **Objetivo:** un motor en Rust (decodificación con symphonia, salida con cpal o CoreAudio) con
  caché de stream en disco, que dé en escritorio Smart Mix, beatmatch y EQ como iOS y Android, y que
  elimine el PCM en RAM de WebAudio.
- **Entregable de esta fase:** un documento de diseño aparte que reutilice el contrato
  `CrateNativePlayback` de móvil, con prototipo y medición de CPU, RAM y latencia. La implementación
  se planifica después.
- **Coste:** L.

## Descartado

- **Siri y App Intents:** descartado por Diego (2026-12-29). Además, requiere un target de Xcode
  dentro del bundle de Tauri y probablemente firma de Developer ID.
- **Notarización y Developer ID:** contra la regla de firma ad-hoc de `AGENTS.md`. Solo se
  retomaría si cambia esa regla.
- **Handoff y widgets:** necesitan Team ID, Associated Domains y una extensión WidgetKit.
- **Delta updates:** el plugin de Tauri no los soporta y no compensa con este tamaño de paquete.
- **Cast desde el escritorio:** WKWebView no tiene SDK de Cast; se reevaluaría con el motor nativo.
