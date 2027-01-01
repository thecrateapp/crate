---
title: Enrichment, acquisition and integrations
summary: Background enrichment and acquisition ownership.
section: architecture
audience: [developer]
status: canonical
order: 90
verified: 2027-01-01
sources: [app/crate/enrichment.py, app/crate/worker_handlers, app/crate/catalog_brain, app/crate/api/acquisition_discography.py, app/crate/soulseek_discography_matching.py]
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

An optional music catalog service (crate-brain) answers the origin, era and
label of an artist by MBID. Labels resolve to local entities by MusicBrainz
MBID. Crate manages scenes locally. See [Scenes and labels](scenes-and-labels.md). Its values live in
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
  returns no catalog values (the review offers "Ask AI" for every dimension),
  and Crate works as it did.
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

Genres → **Scenes** and **Labels** manage entities in the local library. A
configured catalog registry also provides a **Catalog registry** sub-view
from its PostgreSQL mirror. The background task `sync_catalog_registry`
refreshes the mirror after a catalog version change. It keeps two versions
and records its outcome in `catalog_registry.last_sync`. The registry
routes live under `/api/admin/brain/registry`.

Crate Brain → Artist facets → Suppressions manages catalog values.
Catalog label entries also offer a suppression shortcut. Suppressions require
`library.metadata.write` and a reason. `hidden` hides the catalog value for
every artist. `min_confidence` accepts `medium` or `high`. Changing a
suppression recomputes the affected catalog records and records a policy batch.
Manual memberships and hybrid tag links keep their own sources.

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

`Infer facets` on an artist page reads the catalog only and never calls the model;
it shows the catalog's values next to the existing ones. The review's
"Refine with AI" button (or "Ask AI", when the catalog had no answer) is the only
thing that calls the model, for the dimensions the catalog leaves open.
Approval preserves the provenance of the existing values you keep and updates
the entity memberships and stored facets in the review. An omitted medium or
high-confidence catalog value is recorded as rejected. An omitted
low-confidence catalog value stays in the catalog under the current policy.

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

### Discografía por Soulseek

Permite descargar la discografía completa de un artista de MusicBrainz desde el
admin, en lote y sin bloquear las descargas manuales.

**Flujo**

1. El punto de entrada es la sección «MusicBrainz artists» de Acquisition o la
   acción «Search discography on Soulseek» de la página del artista. Si el
   artista local no tiene MBID, el admin confirma antes el candidato de
   MusicBrainz y el MBID se guarda solo si no había uno (nunca se sobrescribe).
2. La pantalla de selección cruza la discografía de MusicBrainz con la
   biblioteca. Por defecto se marcan álbumes y EPs sin tipos secundarios; los
   discos que ya están en la biblioteca no se buscan salvo con «Search better
   quality», y entonces solo se acepta un candidato estrictamente mejor.
3. Al crear el lote se escriben las filas y se encola la tarea
   `soulseek_discography`. El lote revisa los candidatos (hasta 5 por disco) y
   el admin elige cuáles descargar.

**Tablas.** `soulseek_discography_batches` (un lote por artista y ejecución,
con su tarea motor) y `soulseek_discography_items` (un disco por fila, con
estado, candidatos, edición elegida y tarea de descarga). Solo hay un lote
activo por artista; un segundo intento responde 409 con el lote existente.

**Tarea `soulseek_discography`.** Es el motor del lote y se reprograma con
`run_again_later` en dos fases:

- *Búsqueda*: una búsqueda de Soulseek por ejecución, con pausa global
  compartida en Redis (proveedor `soulseek_search`). Si MusicBrainz no responde
  espera 300 s en lugar de dar el lote por vacío.
- *Descarga*: reconcilia el estado de las descargas hijas y encola
  `soulseek_download` de una en una mientras haya cupo. Ningún handler duerme
  esperando capacidad: lo que no cabe espera en el lote, no en Dramatiq.

**Ajustes** (Settings, Soulseek): pausa entre búsquedas, por defecto 10 s
(`soulseek_discography_search_interval`), y máximo de discos por lote, por
defecto 50 (`soulseek_discography_max_albums`).

**Cupo frente a descargas manuales.** Se reutiliza el semáforo de descargas
(`DOWNLOAD_SEM_MAX`). Con 2 o más huecos, todos los lotes juntos usan como
mucho `DOWNLOAD_SEM_MAX - 1`. Con 1 hueco, un lote solo encola si no hay
ninguna descarga manual pendiente o en curso. El cupo cuenta únicamente las
descargas vivas, sea cual sea el estado de su lote: una descarga de un lote
cancelado que sigue corriendo ocupa hueco, y una cuya tarea terminó o no existe
no ocupa ninguno.

**Cancelar.** Cancela la tarea motor, marca el lote como cancelado, cancela
las descargas hijas que aún no habían empezado, descarta los discos que no
habían empezado y libera al instante (como fallidos) los discos «downloading»
cuya tarea hija ya terminó o no existe, para que no bloqueen el cupo ni el
artista. Las descargas aún vivas terminan con normalidad. Todas las vías que
congelan un lote liberan sus discos igual (`release_frozen_batch_items`): el
endpoint de cancelar, la tarea motor que detecta en ejecución que la
cancelaron desde Tasks y la sustitución de un lote cuya tarea motor murió
(queda «interrupted»). Entre ejecuciones la tarea motor está «pending» y
cancelarla desde Tasks la termina sin ejecutarla: el lote conserva su estado,
se puede reanudar y nada libera sus discos. Por eso, en un lote cancelado,
interrumpido o con la tarea motor muerta, la lectura del lote muestra como
«failed» todo disco «downloading» cuya descarga ya no está viva.

**Reintentar la tarea motor.** Reintentar una tarea `soulseek_discography`
desde Tasks (`/api/tasks/retry`) equivale a «Resume» del lote: reutiliza
`resume_discography_batch` y responde 409 si el estado del lote no permite
reanudarlo. Además de ser operador, exige el permiso de gestión de
adquisiciones (`library.import.manage` o `library.tidal.manage`): sin él
responde 403 y no reanuda nada. Tras una caída o una reanudación tardía, la tarea motor vuelve a
reservar hueco en la pausa global si el `next_search_at` guardado venció hace
más que la pausa entre búsquedas, con un mínimo de 60 s.

**Descargas hijas.** `soulseek_download` tiene un modo «lote»: arranca sus
propias transferencias, prueba los candidatos en orden y se encola sin
reintentos (`max_retries=0`); si falla, el disco queda «failed» y el lote sigue.
Un candidato con menos ficheros de audio que las pistas que se le exigirán
(`expected_track_count`) nunca puede completarse: el GET del lote lo marca con
`cannot_complete` para que la revisión avise, pero no se descarta.

**Recuperación de candidatos atascados.** La descarga hija nunca se queda
esperando a un par que no avanza. Sigue el total de `bytesTransferred` de las
transferencias del candidato (por fichero, comparado con la lectura anterior) y
lo abandona para pasar al siguiente en cuanto se cumple una de estas
condiciones (constantes de `soulseek_discography_download.py`):

- `queued_timeout`: en `CANDIDATE_QUEUED_TIMEOUT_SECONDS = 300` ningún fichero
  ha empezado a transferir, sea cual sea la mezcla de estados («Queued» o
  «InProgress» sin bytes). slskd declara unos 28 KB en ficheros solo encolados,
  así que se compara con el primer valor visto, no con cero.
- `stalled`: el candidato ya movió bytes (o completó algún fichero) y lleva
  `CANDIDATE_STALL_SECONDS = 180` sin mover ninguno más.
- `impossible`: mientras quedan transferencias pendientes, un fichero acaba en un
  estado terminal sin éxito de slskd (`Completed, Rejected|Errored|Cancelled|TimedOut`…)
  o desaparece de su lista, y el candidato ya no puede alcanzar las pistas
  exigidas (`_required_tracks`). Si todo terminó ya, se mantiene el camino de
  siempre: `partial` busca pares alternativos para los ficheros fallidos y
  `mostly_failed` pasa al siguiente.

Las ventanas se miden con el reloj monotónico, no contando sondeos, así que el
tiempo de las llamadas a slskd también cuenta. No hay tope fijo por candidato:
mientras mueva bytes sigue hasta el plazo de la tarea (`TASK_DEADLINE_SECONDS`),
también medido con el reloj real. A diferencia de la descarga manual, el modo lote
no cuenta `Completed, Cancelled` ni `Completed, TimedOut` como completados.

**Ficheros propios de cada intento.** Antes de encolar las transferencias de un
candidato, y otra vez antes de encolar las de pares alternativos, la tarea anota
qué ficheros hay en `downloads_path`. Un fichero que ya estaba ahí nunca es de
ese intento: no cuenta para completar el disco, no se importa, no se aparta y no
se borra. slskd guarda el fichero de cualquier par en `<carpeta remota>/<fichero>`
y, si ya existe, renombra el nuevo o sobrescribe el viejo
(`Transfers.Download.Destination.Exists`), así que dos pares con carpetas del
mismo nombre comparten rutas. Por eso, antes de cada candidato, los ficheros del
mejor intento que ocupan sus rutas se apartan temporalmente a
`_discography_failed/.stash/<lote>/<disco>/` y se devuelven a su sitio si el
candidato falla sin superarlo; se borran si lo supera. La importación recibe la
ruta local resuelta de cada fichero (`localPath`); las descargas manuales no la
usan y siguen igual. Los parciales de la carpeta `incomplete/` de slskd bajo
`downloads_path` nunca cuentan como descarga terminada, y si slskd deja de listar
las transferencias solo cuenta un fichero con el tamaño exacto esperado.

**Limpieza al abandonar.** Cada candidato abandonado (también al cancelar o ante
una salida inesperada, como una excepción o el límite de tiempo, mientras se
prueban candidatos) cancela sus transferencias en slskd y las quita de su lista
(`DELETE transfers/downloads/<usuario>/<id>?remove=true`, también para las ya
terminadas), y borra del disco sus propios ficheros completos y parciales bajo
`downloads_path`. Un fichero solo es del intento si casa de forma estricta con la
ruta remota de una transferencia suya que llegó a mover datos (un fichero en cola
no tiene fichero), no estaba antes de encolarla, no lo reclama otra transferencia
que slskd liste en la misma `<carpeta>/<fichero>` (otra descarga concurrente) y no
supera el tamaño de la transferencia. Nunca se toca lo apartado en
`_discography_failed/`. Si no se pudo anotar el disco o slskd no responde, no se
borra nada. La excepción es el mejor intento hasta
el momento: sus ficheros se conservan hasta que otro intento lo supera y, si el
disco acaba incompleto, se apartan como siempre. Durante la importación o el
apartado no se borra nada. Un fallo de limpieza se registra en el log y nunca
interrumpe la descarga ni oculta la excepción original.

**Etiquetas canónicas.** Antes de importar un disco completo, la descarga hija
escribe en los ficheros de audio descargados la identidad de MusicBrainz del
disco: `album` (título del grupo de publicación del disco), `albumartist` (nombre
del artista del lote), `musicbrainz_releasegroupid` y `musicbrainz_albumartistid`,
con la interfaz «easy» de mutagen (las mismas claves que escriben el emparejador y
el enriquecimiento; en MP4, los átomos libres de Picard). Además borra los ids de
release del par (`musicbrainz_albumid`, `musicbrainz_releasetrackid`): el escaneo
guarda el id de release y el enriquecimiento deriva de él el grupo, así que un
release de otro grupo desharía la identidad. Se conservan `musicbrainz_trackid`,
los ids de artista, los títulos, los números de pista y demás etiquetas. En WAV,
AIFF y WMA mutagen no ofrece la interfaz «easy»: no se escribe nada (se registra
un aviso) y el nombre del álbum sale de las etiquetas que traiga el par o, si no
hay, de la carpeta canónica. Como el
escaneo nombra el álbum de la biblioteca con la etiqueta `album` y la
importación toma el artista de `albumartist`, el disco entra como «Born Villain»
y no con la etiqueta del par («Born Villain (96khz 24bit Vinyl)»). Los ids viajan
en los parámetros de la tarea (`release_group_mbid`, `artist_mbid`); si falta
uno, esa etiqueta no se escribe. Un fallo de escritura se registra y no impide
la importación. Las descargas manuales no cambian.

**Último recurso.** Si se agotan los candidatos guardados sin éxito y queda plazo,
la tarea hace una única búsqueda nueva en Soulseek (la primera consulta de
`build_search_queries`, con la pausa global de búsquedas, el filtro de calidad y
`match_candidates` de siempre, incluidas las ediciones de MusicBrainz que ahora
viajan en `edition_track_counts` y la calidad mínima en las mejoras). Descarta los
pares ya probados y las carpetas con `cannot_complete`, y prueba el resto con las
mismas reglas antes de dar el disco por fallido.

**Estado por disco.** Mientras descarga, el `result` del disco en el GET del lote
lleva `download_status`: `{"phase": "trying", "attempt", "attempts", "username",
"previous_reason", "last_resort", "folder", "quality", "files", "abandoned"}`
(«Peer 2 of 4») o `{"phase": "searching", "attempts", "previous_reason",
"abandoned"}` durante la búsqueda de último recurso. `abandoned` es la lista
ordenada de peers abandonados (`{"attempt", "username", "reason"}`). `files` es
la lista de ficheros del peer actual; el GET del lote no la devuelve. Al
terminar, `finish_discography_item` lo sustituye por el resultado final, que
conserva `abandoned` junto a sus propios campos cuando hubo peers abandonados
(también en un disco cancelado o abortado), de modo que un disco fallido o
incompleto sigue mostrando su historial. El detalle de cada abandono va también
a los eventos de la tarea.

**Progreso en vivo.** El GET del lote añade `progress` a cada disco que descarga
de un peer conocido (`files_done`, `files_failed`, `files_total`, `bytes_done`,
`bytes_total`, `speed`, `attempt`, `attempts`) y `slskd_available` al lote. Lo
calcula `crate/soulseek_discography_progress.py` con una sola llamada a slskd
por petición (timeout de 8 s, por debajo de los 10 s del worker), solo si algún
disco está vivo, casando los ficheros por `(username, ruta completa
normalizada)`. Si slskd no responde o su respuesta no se puede leer,
`slskd_available` es `false`, `progress` queda a `null` y el GET sigue
respondiendo. El detalle por fichero
(estado `completed`, `downloading`, `queued`, `failed` o `pending`) lo sirve
`GET /api/acquisition/discography/{batch_id}/items/{item_id}/transfers`, que la
pantalla del lote solo pide al desplegar la fila de un disco.

**Capacidad del worker.** Cada descarga hija ocupa, mientras dura, uno de los
procesos generales de `crate-worker` (colas `default,fast`; un hilo por
proceso, `CRATE_WORKER_PROCESSES`, 3 por defecto) durante un máximo de
100 minutos por disco (`TASK_DEADLINE_SECONDS = 6000`, por debajo del límite de
7200 s de `soulseek_download`), y eso disco tras disco durante todo el lote.
Con el valor por defecto `CRATE_DOWNLOAD_SEM_MAX=2`, los lotes usan como mucho
un hueco, así que un proceso general queda ocupado de forma casi continua
mientras haya discos en cola. Subir `CRATE_DOWNLOAD_SEM_MAX` permite que los
lotes ocupen `CRATE_DOWNLOAD_SEM_MAX - 1` procesos a la vez, sumados a las
descargas manuales: si se acerca a `CRATE_WORKER_PROCESSES`, las descargas
pueden acaparar todos los procesos generales y dejan sin servicio al resto de
tareas de `default` (incluida la propia tarea motor del lote, que también corre
en `default`) y de `fast` en `crate-worker` (`crate-fast-worker` sigue
atendiendo `fast`). Antes de subirlo, sube también `CRATE_WORKER_PROCESSES` y,
con él, `mem_limit` y `cpus` de `crate-worker`, dejando siempre procesos libres
para el resto de tareas. `CRATE_DOWNLOAD_SEM_MAX` se lee al arrancar cada
proceso: el cambio exige reiniciar los workers.

**Regla de disco incompleto.** Un disco de un lote que termina sin todas sus
pistas no se importa. Lo mismo ocurre si, tras mover los ficheros a la
biblioteca, faltan pistas o dos ficheros caen en la misma ruta. En ambos casos
se revierte: los ficheros descargados e instalados se apartan en
`<downloads_path>/_discography_failed/<lote>/<disco>/` y los originales de la
biblioteca que la importación había reemplazado (mejora de calidad) se
restauran. Si alguna restauración falla, el error del disco lo indica y el
evento de Sentry incluye cuántos ficheros no se restauraron.

**Limpieza de `_discography_failed/`.** Nada borra automáticamente
`<downloads_path>/_discography_failed/`: crece con cada disco apartado. En
producción es `/downloads/soulseek/_discography_failed/` dentro de los workers
(`${MEDIA_DIR}/downloads/soulseek/_discography_failed/` en el host), con una
carpeta por lote (`<batch_id>`) y dentro una por disco (`<item_id>`). Para
limpiarlo con seguridad:

1. Borra solo carpetas de lotes que ya no están vivos (estado «done»,
   «cancelled» o «interrupted» en la lista de lotes o en
   `soulseek_discography_batches`). Ninguna tarea vuelve a leer lo apartado,
   pero así no se toca un disco que un lote vivo aún podría apartar.
2. Antes, revisa los discos cuyo error termina en «replaced files could not be
   restored»: los originales que no se pudieron devolver pueden seguir en
   `<library>/.crate-trash/tracks/` y la carpeta apartada puede ser la única
   copia completa de la descarga nueva. Recupera lo que haga falta primero.
3. Borra por lote, nunca la raíz entera, por ejemplo:

   ```bash
   docker compose exec crate-worker ls /downloads/soulseek/_discography_failed
   docker compose exec crate-worker rm -rf /downloads/soulseek/_discography_failed/<batch_id>
   ```

**Limitaciones conocidas**

- Un álbum multidisco cuyos discos comparten nombres de fichero
  (`CD1/01.flac`, `CD2/01.flac`) en una biblioteca no gestionada siempre se
  aparta como incompleto: los destinos coinciden.
- Un álbum que ya está en parte en la biblioteca puede fallar en cada
  ejecución, aunque de forma segura (se revierte y se aparta).
- La localización estricta de ficheros descargados asume el diseño por defecto
  de slskd, `<carpeta remota>/<fichero>`.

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
