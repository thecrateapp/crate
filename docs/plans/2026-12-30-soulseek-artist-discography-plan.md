# Discografía completa de un artista por Soulseek: plan de implementación

> **Para agentes:** SUB-SKILL OBLIGATORIA: usa superpowers:subagent-driven-development o
> superpowers:executing-plans para ejecutar este plan tarea a tarea. Los pasos usan casillas
> (`- [ ]`) para el seguimiento.

**Objetivo:** que el admin pueda elegir un artista de MusicBrainz, revisar qué discos le faltan,
buscar cada uno en Soulseek con calidad mínima y descargarlos en lote sin bloquear las descargas
manuales.

**Arquitectura:** un lote (`soulseek_discography_batches` + `soulseek_discography_items`) vive en
PostgreSQL. Una única tarea nueva, `soulseek_discography`, es el motor del lote: en la fase de
búsqueda hace una búsqueda de Soulseek por ejecución y se reprograma con `run_again_later`
(patrón de `check_new_releases`); en la fase de descarga reconcilia y encola `soulseek_download`
de uno en uno según el cupo, y se reprograma hasta que todos los discos terminan.
`soulseek_download` gana un modo «lote» que arranca sus propias transferencias, prueba los
candidatos en orden y aparta los discos incompletos en lugar de importarlos. La API solo lee,
crea filas y encola tareas.

**Tech stack:** FastAPI + Pydantic v2, SQLAlchemy 2.0 (`text()`), Alembic (migraciones a mano),
Dramatiq, Redis (`provider_rate_limits`, semáforo de descargas), musicbrainzngs a través del
cliente compartido, slskd (`crate/soulseek.py`), React 19 + Vitest + Testing Library en
`app/ui`.

**Spec:** `docs/plans/2026-12-30-soulseek-artist-discography-design.md`. Todas sus decisiones
son finales, incluidas las marcadas «decisión propia» y «decisión de Diego».

## Restricciones globales

- Tidal no se toca: ni `api/tidal.py` ni `TidalArtistBrowser` cambian de comportamiento.
- Listen no se toca: es solo para el admin.
- La importación, el etiquetado y el análisis de un disco descargado no cambian; la única regla
  nueva es la de disco incompleto, y solo para descargas que vienen de un lote.
- Las descargas manuales (`POST /api/acquisition/download`) siguen exactamente como hoy.
- Toda la SQL y las transacciones viven en `app/crate/db/` (`queries/`, `repositories/`,
  `jobs/`); nada fuera del paquete hace `from crate.db import ...`.
- La API nunca escribe en `/music`; las descargas y los movimientos de ficheros corren en tareas
  de la cola `default`.
- MusicBrainz solo a través de `crate.musicbrainz_client` (ya lo configura `musicbrainz_ext` al
  importarse); `MusicBrainzUnavailable` se traduce a 503 en la API y a
  `run_again_later(300, ...)` en el worker.
- Soulseek: búsquedas secuenciales con pausa global compartida en Redis
  (`provider_rate_limits`, proveedor `"soulseek_search"`), por defecto 10 s; máximo de discos
  por lote configurable, por defecto 50.
- Descargas: semáforo existente (`DOWNLOAD_SEM_MAX`). Con 2 o más huecos, los lotes usan como
  mucho `DOWNLOAD_SEM_MAX - 1` entre todos; con 1 hueco, un lote solo encola si no hay ninguna
  descarga manual pendiente o en curso. Lo que no cabe espera en el lote, no en Dramatiq.
- Por defecto se marcan álbumes y EPs sin tipos secundarios; los discos ya en la biblioteca no se
  buscan salvo «buscar mejor calidad», y entonces solo se acepta un candidato estrictamente mejor
  (MP3 → FLAC, FLAC 16 bits → FLAC 24 bits).
- Hasta 5 candidatos por disco.
- Un MBID existente en un artista nunca se sobrescribe.
- Ningún handler duerme esperando capacidad (`time.sleep`) salvo en los bucles de sondeo de
  transferencias que ya existen en `soulseek_download`.
- Copy del admin: en inglés y literal en los componentes, como el resto del admin (no hay i18n
  en `app/ui`). Las cadenas exactas están en las tareas 8 y 9. Sin emojis.
- Iconos nuevos solo de Solar vía `@crate/ui/icons`, registrados en
  `app/ui/src/admin-icon-policy.test.ts`. Toasts con `sonner`.
- Tests: al menos un pytest por función pública cambiada; Vitest + Testing Library en UI.
  Durante el desarrollo solo los tests afectados; la validación completa, una vez al final
  (tarea 9).
- Commits en Conventional Commits, sin atribución de IA.

## Review Focus

1. **Homónimos y recopilatorios.** Una carpeta de otro artista con el mismo título o un
   recopilatorio («Various Artists», «VA -») nunca debe salir como «found»; como mucho, sin
   candidato. Test: `test_match_rejects_compilation_and_other_artist_paths` (tarea 3).
2. **Discos dobles en subcarpetas `CD1`/`CD2`.** Deben fusionarse en un único candidato con la
   suma de pistas; si no, todo doble sale «doubtful» o se descarga a medias. Tests:
   `test_merge_multidisc_rows_joins_disc_subfolders` (tarea 3) y
   `test_track_counts_sum_all_media` (tarea 2).
3. **Una tarea del lote muere sin resultado** (la descarga hija o la propia tarea del lote:
   zombi, excepción, límite de tiempo, cancelada mientras esperaba en `pending`): ningún disco
   puede quedarse «downloading» para siempre, ni el lote bloquear el cupo o el artista con un 409
   perpetuo. Tests: `test_reconcile_marks_items_failed_when_task_ended_without_result` y
   `test_create_batch_supersedes_batch_whose_task_died` (tarea 1),
   `test_download_phase_reconciles_before_dispatch` (tarea 5) y
   `test_resume_requeues_driver_task` (tarea 7).
4. **Llega una descarga manual mientras el lote ocupa el único hueco**: el lote no debe coger el
   siguiente disco. Test: `test_batch_download_quota` (tarea 3) y
   `test_download_phase_waits_while_manual_download_is_pending` (tarea 5).
5. **MusicBrainz caído a mitad de lote o al abrir la discografía**: ni lista vacía cacheada ni
   lote vacío; 503 en la API y espera en el worker. Tests:
   `test_discography_returns_503_when_musicbrainz_unavailable` (tarea 7) y
   `test_search_phase_waits_when_musicbrainz_unavailable` (tarea 5).

---

## Estructura de ficheros

| Fichero | Responsabilidad |
| --- | --- |
| `app/crate/db/schema_sections/soulseek_discography_v192.py` (nuevo) | DDL idempotente de las dos tablas |
| `app/crate/db/migrations/versions/192_soulseek_discography.py` (nuevo) | Migración 192 |
| `app/crate/db/schema_bootstrap.py` | Llamar al DDL nuevo en el bootstrap |
| `app/crate/db/repositories/soulseek_discography.py` (nuevo) | Escrituras disparadas por la API (crear lote, encolar descargas) |
| `app/crate/db/queries/soulseek_discography.py` (nuevo) | Lecturas: lote con discos, lista de lotes, descargas manuales activas |
| `app/crate/db/jobs/soulseek_discography.py` (nuevo) | Escrituras del worker: estado de discos, reconciliación, reparto |
| `app/crate/db/repositories/library_enrichment_writes.py` | `set_artist_mbid_if_missing` |
| `app/crate/db/queries/missing_albums.py` | `album_id` en el inventario; artista local por MBID |
| `app/crate/musicbrainz_ext.py` | `search_artists`, `get_release_group_track_counts` |
| `app/crate/missing.py` | Helpers de comparación públicos y `match_release_groups_to_local` |
| `app/crate/soulseek.py` | Clave `folder` en los resultados |
| `app/crate/soulseek_discography_matching.py` (nuevo) | Lógica pura: consultas, fusión multidisco, calidad, emparejado, reparto de peers, cupo |
| `app/crate/soulseek_discography_view.py` (nuevo) | Discografía de MusicBrainz cruzada con la biblioteca |
| `app/crate/acquisition_tasks.py` | Parámetros y claves de dedup del lote |
| `app/crate/worker_handlers/soulseek_discography.py` (nuevo) | Handler `soulseek_discography` (búsqueda + reparto) |
| `app/crate/worker_handlers/soulseek_discography_download.py` (nuevo) | Modo lote de `soulseek_download` |
| `app/crate/worker_handlers/acquisition.py` | Desvío temprano al modo lote |
| `app/crate/actors.py`, `worker.py`, `task_registry.py`, `observability/metric_catalog_data.py`, `app/web/src/data/scale.json` | Registro de la tarea nueva |
| `app/crate/api/acquisition_discography.py` (nuevo), `api/schemas/acquisition_discography.py` (nuevo), `api/schemas/__init__.py`, `api/__init__.py`, `api/cache_events.py` | Endpoints |
| `app/crate/api/settings.py`, `api/schemas/settings.py`, `app/ui/src/pages/Settings.tsx` | Ajustes nuevos |
| `app/ui/src/pages/SoulseekDiscography.tsx` (nuevo) + `app/ui/src/components/acquisition/discography/*` (nuevo) | Pantalla del lote |
| `app/ui/src/components/acquisition/MusicBrainzArtistResults.tsx` (nuevo), `app/ui/src/pages/Download.tsx` | Sección de artistas de MusicBrainz en Acquisition |
| `app/ui/src/components/artist/MusicBrainzArtistConfirmDialog.tsx` (nuevo), `ArtistHeroSection.tsx`, `pages/Artist.tsx` | Acción en la página del artista |

Todo es admin-only: no se crea ni se modifica ningún componente de `@crate/ui`, así que no hay
entrada nueva en `tools/crate-ui-showcase/`. Si durante la validación de la tarea 8 Diego pide un
componente compartido nuevo o un cambio en uno existente, ese cambio actualiza su entrada de
`tools/crate-ui-showcase/catalogue.json`, su story y su doc en el mismo commit y pasa
`npm run design-system:showcase:check`.

---

### Tarea 1: Esquema y capa de datos del lote

**Files:**
- Create: `app/crate/db/schema_sections/soulseek_discography_v192.py`
- Create: `app/crate/db/migrations/versions/192_soulseek_discography.py`
- Modify: `app/crate/db/schema_bootstrap.py`
- Create: `app/crate/db/repositories/soulseek_discography.py`
- Create: `app/crate/db/queries/soulseek_discography.py`
- Create: `app/crate/db/jobs/soulseek_discography.py`
- Modify: `app/tests/test_crate_schema_definition.py`
- Test: `app/tests/test_soulseek_discography_migration.py`, `app/tests/test_soulseek_discography_db.py`

**Interfaces:**
- Produces (estados, usados por todas las tareas):
  - Lote: `searching` → `review` → `downloading` → `done`; también `cancelled` e
    `interrupted` (su tarea murió y otro lote del mismo artista lo sustituyó).
  - Disco: `pending` → `searching` → `found` | `doubtful` | `not_found` → `queued` | `skipped` →
    `downloading` → `completed` | `failed`.
- Produces (repositorio, API):
  - `class ActiveDiscographyBatchExists(Exception)` con atributo `batch_id: str`.
  - `create_discography_batch(*, artist_name: str, artist_mbid: str, library_artist_id: int | None, created_by: int | None, items: list[dict], session=None) -> str` — `items`: `{release_group_mbid, title, primary_type, secondary_types, first_release_date, local_album_id, upgrade}`; devuelve el `batch_id`; si ya hay un lote `searching|downloading` con ese MBID cuya `task_id` está `completed|failed|cancelled` (o no existe), lo marca `interrupted` en la misma transacción y sigue; si el activo está vivo o en `review`, lanza `ActiveDiscographyBatchExists`.
  - `attach_discography_batch_task(batch_id: str, task_id: str, *, session=None) -> None` — se llama cada vez que se encola la tarea del lote (crear, descargar, reanudar), para que `batch.task_id` apunte siempre a la tarea viva.
  - `queue_discography_downloads(batch_id: str, selections: list[tuple[int, int]], *, session=None) -> int` — `(item_id, candidate_index)`; pasa esos discos a `queued` con `selected_candidate`, el resto de `found|doubtful|not_found` a `skipped`, y el lote a `downloading`; lanza `ValueError` si el lote no está en `review` o un índice no existe. Devuelve los discos encolados.
- Produces (queries):
  - `get_discography_batch(batch_id: str, *, session=None) -> dict | None` — lote con `items` ordenados por `position`, en un único `read_scope`.
  - `list_discography_batches(*, limit: int = 20, session=None) -> list[dict]` — resumen con recuentos por estado.
  - `count_active_manual_download_tasks(task_types: Collection[str], *, session=None) -> int` — `tasks` con `task_type = ANY(:types)`, `status IN ('pending','running')` y `params_json->>'discography_item_id' IS NULL`.
- Produces (jobs, worker):
  - `get_next_search_item(batch_id: str) -> dict | None` — el disco `searching` si lo hay; si no, el primer `pending` por `position`.
  - `update_discography_item(item_id: int, **fields) -> None` — solo acepta `status, edition_track_counts, search_id, search_started_at, search_query_index, candidates, selected_candidate, download_task_id, result, error`; cualquier otra clave lanza `ValueError`.
  - `set_discography_batch_state(batch_id: str, *, status: str | None = None, next_search_at: datetime | None | Literal["keep"] = "keep", error: str | None = None) -> None`.
  - `reconcile_discography_downloads(batch_id: str) -> int` — discos `downloading` cuya tarea (`download_task_id`) está `completed|failed|cancelled` pasan a `failed` con `error="download task ended without a result"`; los `downloading` sin `download_task_id` durante más de 300 s vuelven a `queued`. Devuelve cuántos cambió.
  - `claim_and_enqueue_discography_download(batch_id: str, *, quota: int, build_task_params: Callable[[dict, dict], tuple[dict, str]]) -> dict | None` — ver paso 7; el callable devuelve `(params, dedup_key)`.
  - `finish_discography_item(item_id: int, *, status: Literal["completed", "failed"], result: dict | None = None, error: str | None = None) -> None`.

- [ ] **Step 1: Escribir los tests de la migración**

En `app/tests/test_soulseek_discography_migration.py`, con el patrón de
`tests/test_user_facet_stats_migration.py` (`RecordingExecutor`):
- `test_v192_creates_batches_and_items_tables`: el SQL grabado contiene
  `CREATE TABLE IF NOT EXISTS soulseek_discography_batches`,
  `CREATE TABLE IF NOT EXISTS soulseek_discography_items`,
  `UNIQUE (batch_id, release_group_mbid)` y el índice único parcial
  `ON soulseek_discography_batches (artist_mbid) WHERE status IN ('searching', 'review', 'downloading')`.
- `test_v192_downgrade_drops_both_tables`.
- `test_bootstrap_includes_v192_section`.

En `app/tests/test_crate_schema_definition.py`: añadir
`assert scripts.get_revision("192").down_revision == "191"` y cambiar `get_heads()` a `["192"]`.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_soulseek_discography_migration.py tests/test_crate_schema_definition.py -q`
Expected: FAIL (`ModuleNotFoundError` de la sección / cabeza `191`).

- [ ] **Step 3: Implementar el DDL y la migración**

Antes de escribirla, `ls app/crate/db/migrations/versions | tail -1`: si `main` ya tiene una
`192`, usar la siguiente a la cabeza y renombrar sección, fichero y tests (regla 7 de
`app/crate/db/AGENTS.md`).

`create_soulseek_discography_v192_schema(cur)` / `drop_soulseek_discography_v192_schema(cur)`,
llamados desde `upgrade()`/`downgrade()` (`revision = "192"`, `down_revision = "191"`) y desde
`schema_bootstrap.py` junto a las secciones recientes. Columnas:

- `soulseek_discography_batches`: `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`,
  `artist_name TEXT NOT NULL`, `artist_mbid TEXT NOT NULL`, `library_artist_id BIGINT`,
  `status TEXT NOT NULL`, `task_id TEXT`, `created_by INTEGER`, `next_search_at TIMESTAMPTZ`,
  `last_dispatched_at TIMESTAMPTZ`, `error TEXT`, `created_at`/`updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`.
- `soulseek_discography_items`: `id BIGSERIAL PRIMARY KEY`,
  `batch_id UUID NOT NULL REFERENCES soulseek_discography_batches(id) ON DELETE CASCADE`,
  `position INTEGER NOT NULL`, `release_group_mbid TEXT NOT NULL`, `title TEXT NOT NULL`,
  `primary_type TEXT`, `secondary_types JSONB NOT NULL DEFAULT '[]'`, `first_release_date TEXT`,
  `local_album_id INTEGER`, `upgrade BOOLEAN NOT NULL DEFAULT false`, `status TEXT NOT NULL`,
  `edition_track_counts JSONB`, `search_id TEXT`, `search_started_at TIMESTAMPTZ`,
  `search_query_index SMALLINT NOT NULL DEFAULT 0`, `candidates JSONB NOT NULL DEFAULT '[]'`,
  `selected_candidate SMALLINT`, `download_task_id TEXT`, `result JSONB`, `error TEXT`,
  `updated_at TIMESTAMPTZ NOT NULL DEFAULT now()`.

Sin FK hacia `library_artists`/`library_albums`: esas filas se renombran y se resincronizan, y el
lote es un registro histórico. No se añade al `ACTIVE_ORM_MODELS` (el contrato fija 12 tablas).

- [ ] **Step 4: Verificar que pasan**

Run: el mismo comando del paso 2. Expected: PASS.

- [ ] **Step 5: Escribir los tests de la capa de datos (fixture `pg_db`)**

En `app/tests/test_soulseek_discography_db.py`:
- `test_create_batch_persists_items_in_order`: tres discos → `get_discography_batch` devuelve
  `status == "searching"` y `items[i]["status"] == "pending"`, `position` 0..2.
- `test_create_batch_rejects_second_active_batch_for_same_mbid`: segundo `create_discography_batch`
  con el mismo MBID lanza `ActiveDiscographyBatchExists` con el `batch_id` del primero; con el
  primero en `done`, el segundo se crea.
- `test_create_batch_supersedes_batch_whose_task_died`: lote `searching` con su tarea `failed`
  → el nuevo se crea y el viejo queda `interrupted`; con la tarea `pending`, sigue lanzando
  `ActiveDiscographyBatchExists`.
- `test_queue_downloads_skips_unselected_and_moves_batch_to_downloading`.
- `test_queue_downloads_rejects_batch_not_in_review` (`ValueError`).
- `test_update_item_rejects_unknown_field` (`ValueError`).
- `test_count_active_manual_download_tasks_ignores_batch_tasks`: una tarea `soulseek_download`
  pendiente sin `discography_item_id` y otra con él → `1`.
- `test_reconcile_marks_items_failed_when_task_ended_without_result`: disco `downloading` con una
  tarea `failed` → `failed` con el error fijado; devuelve `1`.
- `test_claim_respects_global_quota_across_batches`: dos lotes con discos `queued`, uno ya con un
  disco `downloading`; `quota=1` → `None`.
- `test_claim_takes_turns_between_batches`: dos lotes con `queued` y `quota=2`; el lote con
  `last_dispatched_at` más reciente recibe `None` mientras el otro tenga discos `queued`.
- `test_claim_creates_soulseek_download_task_with_item_params`: devuelve el disco, el disco queda
  `downloading` con `download_task_id`, y la fila de `tasks` es `soulseek_download` con
  `params_json["discography_item_id"] == item_id`.

- [ ] **Step 6: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_soulseek_discography_db.py -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 7: Implementar repositorio, queries y jobs**

Patrón `_impl` + `session=` de `app/crate/db/AGENTS.md`, `__all__` explícito en cada módulo.
`claim_and_enqueue_discography_download` hace, en una sola `transaction_scope()`:

1. `SELECT pg_advisory_xact_lock(hashtext('soulseek_discography_dispatch'))`.
2. Si los discos `downloading` de todos los lotes ≥ `quota`, devuelve `None`.
3. Turno: si existe otro lote `downloading` con discos `queued` y `last_dispatched_at` más
   antiguo (NULL primero) que este, devuelve `None`.
4. Toma el primer disco `queued` de este lote (`FOR UPDATE SKIP LOCKED`), llama a
   `build_task_params(batch, item)` y a
   `create_task_dedup("soulseek_download", params, dedup_key, session=s)` (de
   `crate.db.repositories.tasks`; despacha tras el commit). Si devuelve `None` (ya había una
   tarea viva con esa clave), toma su id con `find_active_task_by_type_params`. Guarda
   `downloading`, `download_task_id` y `last_dispatched_at = now()`.

`create_discography_batch` captura la violación del índice único parcial y la convierte en
`ActiveDiscographyBatchExists`.

- [ ] **Step 8: Verificar que pasan, junto con las guardas de la capa de datos**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_soulseek_discography_db.py tests/test_db_access_boundaries.py tests/test_runtime_boundaries.py tests/test_orm_schema_contract.py -q`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add app/crate/db app/tests/test_soulseek_discography_migration.py app/tests/test_soulseek_discography_db.py app/tests/test_crate_schema_definition.py
git commit -m "feat(acquisition): store Soulseek discography batches"
```

---

### Tarea 2: MusicBrainz, comparación con la biblioteca y MBID del artista

**Files:**
- Modify: `app/crate/musicbrainz_ext.py`
- Modify: `app/crate/missing.py`
- Modify: `app/crate/db/queries/missing_albums.py`
- Modify: `app/crate/db/repositories/library_enrichment_writes.py`
- Create: `app/crate/soulseek_discography_view.py`
- Test: `app/tests/test_musicbrainz_discography.py`, `app/tests/test_missing_albums_inventory.py`, `app/tests/test_soulseek_discography_view.py`, `app/tests/test_artist_mbid_write.py`

**Interfaces:**
- Produces:
  - `search_artists(name: str, *, limit: int = 10) -> list[dict]` — `{mbid, name, disambiguation, country, begin, end, score}`, orden de MusicBrainz; deja propagar `MusicBrainzUnavailable`; sin caché.
  - `get_release_group_track_counts(release_group_mbid: str) -> list[int]` — `browse_releases(release_group=..., includes=["media"], limit=100)`; por edición, suma de `track-count` de todos los `medium-list`; valores únicos ordenados; caché `mb:release-group-track-counts:{mbid}` 24 h solo si no está vacío; deja propagar `MusicBrainzUnavailable`.
  - `normalize_album_title(name: str) -> str` y `albums_similar(a: str, b: str) -> bool` — los actuales `_normalize` / `_is_similar` renombrados, sin cambio de comportamiento; `compare_missing_albums` los usa.
  - `match_release_groups_to_local(release_groups: list[dict], local_albums: list[dict]) -> dict[str, int]` — MBID del release group → `album_id` local, con el mismo orden que `compare_missing_albums` (MBID, nombre normalizado, `albums_similar`); cada álbum local se usa una sola vez.
  - `get_artist_album_inventory(...)` añade `album_id` a cada elemento de `local`.
  - `find_local_artist_name_by_mbid(mbid: str, *, session=None) -> str | None`.
  - `set_artist_mbid_if_missing(artist_id: int, mbid: str, *, session=None) -> bool` — `UPDATE library_artists SET mbid = :mbid WHERE id = :id AND (mbid IS NULL OR mbid = '')`, salvo que el campo `mbid` esté bloqueado (`list_locked_fields`); no toca `enriched_at`. `True` si escribió.
  - `build_discography_view(mbid: str, *, artist_name: str) -> dict` — `{artist_mbid, artist_name, local_artist_name, release_groups: [...]}`; cada release group: `{release_group_mbid, title, primary_type, secondary_types, first_release_date, year, in_library, local_album_id, local_quality: {format, bit_depth} | None, default_selected}`. `default_selected` = `primary_type in ("Album", "EP") and not secondary_types and not in_library`. Artista local: primero por MBID, luego por nombre (`get_artist_album_inventory`). Calidad local con `get_album_quality_map(ids, include_format=True)`. Lanza `MusicBrainzUnavailable` si `get_artist_releases` devuelve `[]` y `is_musicbrainz_unavailable()` es cierto.

- [ ] **Step 1: Escribir los tests**

- `test_musicbrainz_discography.py` (monkeypatch de `musicbrainzngs.search_artists` / `browse_releases` y de `get_cache`/`set_cache`):
  - `test_search_artists_maps_candidates`: un resultado con `life-span {begin: "1994", end: "2010"}` y `ext:score "100"` → `{"mbid": ..., "begin": "1994", "end": "2010", "score": 100, ...}`.
  - `test_search_artists_propagates_unavailable`: `MusicBrainzUnavailable` sale tal cual.
  - `test_track_counts_sum_all_media`: ediciones con medios `[10]`, `[6, 7]` y `[10]` → `[10, 13]`.
  - `test_track_counts_do_not_cache_empty_results`: `set_cache` no se llama con `[]`.
- `test_missing_albums_inventory.py`: `test_inventory_local_items_include_album_id`.
- `test_soulseek_discography_view.py`:
  - `test_view_marks_owned_albums_and_default_selection`: Album sin secundarios → `default_selected`; EP → `default_selected`; Album con `["Compilation"]`, Single y Live → no; uno ya en la biblioteca → `in_library`, `local_album_id`, `local_quality == {"format": "mp3", "bit_depth": None}`, `default_selected is False`.
  - `test_view_prefers_local_artist_by_mbid`.
  - `test_view_raises_when_musicbrainz_unavailable_and_empty`.
  - `test_match_release_groups_to_local_uses_each_album_once`.
- `test_artist_mbid_write.py` (`pg_db`):
  - `test_sets_mbid_when_missing` (`True`, valor guardado, `enriched_at` intacto).
  - `test_never_overwrites_existing_mbid` (`False`, valor anterior intacto).
  - `test_respects_mbid_field_lock`.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_musicbrainz_discography.py tests/test_missing_albums_inventory.py tests/test_soulseek_discography_view.py tests/test_artist_mbid_write.py -q`
Expected: FAIL (nombres no definidos).

- [ ] **Step 3: Implementar**

Antes de escribir `get_release_group_track_counts`, comprobar con Context7 (musicbrainzngs) que
`"media"` es un include válido de `browse_releases`; si no lo es, usar `"recordings"` y contar
`track-list` (como `_release_tracklist_preference`). `search_artists` llama a
`musicbrainzngs.search_artists(artist=name, limit=limit)` sin capturar excepciones de red.

- [ ] **Step 4: Verificar que pasan, junto con los tests existentes de MusicBrainz y faltantes**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_musicbrainz_discography.py tests/test_missing_albums_inventory.py tests/test_soulseek_discography_view.py tests/test_artist_mbid_write.py tests/test_musicbrainz_cache.py tests/test_musicbrainz_client.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/crate/musicbrainz_ext.py app/crate/missing.py app/crate/db/queries/missing_albums.py app/crate/db/repositories/library_enrichment_writes.py app/crate/soulseek_discography_view.py app/tests/test_musicbrainz_discography.py app/tests/test_missing_albums_inventory.py app/tests/test_soulseek_discography_view.py app/tests/test_artist_mbid_write.py
git commit -m "feat(acquisition): read artist discographies from MusicBrainz"
```

---

### Tarea 3: Emparejar discos con carpetas de Soulseek

**Files:**
- Modify: `app/crate/soulseek.py`
- Create: `app/crate/soulseek_discography_matching.py`
- Test: `app/tests/test_soulseek_results.py`, `app/tests/test_soulseek_discography_matching.py`

**Interfaces:**
- Consumes: `normalize_album_title`, `albums_similar` (tarea 2).
- Produces (`soulseek.py`): cada fila de `get_search_results` añade `"folder": str` (la carpeta
  completa que ya calcula `_group_files_by_album`). Nada más cambia.
- Produces (`soulseek_discography_matching.py`), todo puro:
  - Constantes: `MAX_CANDIDATES = 5`, `TRACK_MARGIN = 1`,
    `COMPILATION_MARKERS = ("various artists", "various", "va ", "v a ", "compilation", "sampler")`,
    `AUDIO_EXTENSIONS` (las de `DEFAULT_AUDIO_EXTENSIONS`).
  - `build_search_queries(artist: str, title: str) -> list[str]` — `["<artista> <título>", "<título>"]` con `normalize_album_title` (quita paréntesis de edición y caracteres especiales).
  - `merge_multidisc_rows(rows: list[dict]) -> list[dict]` — filas del mismo `username` cuyas carpetas son hermanas con nombre de disco (`CD1`, `CD 2`, `Disc 1`, `Disk2`, `DVD1`, regex `^(cd|disc|disk|dvd)\s*\d+$`, sin distinguir mayúsculas) se funden en una fila con `folder` = carpeta padre, ficheros concatenados, `album` tomado del padre, `freeSlot` = todos libres, `speed` = mínimo, `quality` = la peor.
  - `quality_rank(format: str | None, bit_depth: int | None) -> int` — FLAC con `bit_depth >= 24` → 3; otro FLAC (incluido `None`) → 2; cualquier otro formato conocido → 1; desconocido → 0.
  - `candidate_quality_rank(quality: str) -> int` — sobre la cadena de `_detect_quality`: `"FLAC 24/…"` → 3, `"FLAC …"` → 2, `"MP3 …"` → 1.
  - `match_candidates(rows: list[dict], *, artist: str, title: str, edition_track_counts: list[int], min_quality_rank: int = 0) -> dict` — devuelve `{"status": "found" | "doubtful" | "not_found", "candidates": list[dict]}`. Candidato: `{username, folder, files: [{filename, size}], audio_count, expected_track_count, quality, quality_rank, track_match: "exact" | "near" | "mismatch", name_match: "exact" | "similar", free_slot, speed}`.
  - `spread_candidates_across_peers(items: list[dict]) -> dict[int, int]` — `item_id → índice de candidato`.
  - `batch_download_quota(sem_max: int, manual_active: int) -> int`.

Reglas de `match_candidates` (los umbrales son constantes del módulo para ajustarlos con datos
reales):
- Se aplica primero `merge_multidisc_rows`.
- Descarte: `candidate_quality_rank <= min_quality_rank` cuando `min_quality_rank > 0` (modo
  «mejor calidad»: estrictamente mejor); el artista no aparece en la ruta (`albums_similar` contra
  `row["artist"]` o el artista normalizado contenido en la carpeta normalizada); la ruta
  normalizada contiene un `COMPILATION_MARKERS` que no está en el artista ni en el título; el
  título no es `albums_similar` al álbum de la carpeta.
- `audio_count` cuenta solo ficheros de audio. `expected_track_count` = la edición más cercana a
  `audio_count` sin superarlo (si todas lo superan, la menor). `track_match`: `exact` si
  `audio_count` está en las ediciones, `near` si `audio_count == expected_track_count + TRACK_MARGIN`
  (pistas extra), si no `mismatch`. El margen solo cuenta hacia arriba: una carpeta con menos
  pistas que cualquier edición es `mismatch` (dudosa), porque nunca pasaría la regla de disco
  incompleto. Sin ediciones conocidas → `mismatch`.
- `name_match`: `exact` si los títulos normalizados son iguales; si no, `similar`.
- Orden: `quality_rank` desc, `track_match` (exact > near > mismatch) desc, `free_slot` desc,
  `speed` desc. Se guardan `MAX_CANDIDATES`.
- Estado: `found` si el primero tiene `track_match != "mismatch"` y `name_match == "exact"`;
  `doubtful` si hay candidatos pero no se cumple; `not_found` si no hay.

`spread_candidates_across_peers`: recorre los discos `found|doubtful` en orden; para cada uno,
entre los candidatos «equivalentes» al primero (mismo `quality_rank` y `track_match`, ambos con
`free_slot`), elige el de `username` menos usado hasta ahora; empate, el primero.

`batch_download_quota`: `sem_max >= 2` → `sem_max - 1`; `sem_max == 1` → `1` si
`manual_active == 0`, si no `0`; `sem_max <= 0` → `0`.

- [ ] **Step 1: Escribir los tests**

- `test_soulseek_results.py`: `test_search_results_include_folder` (monkeypatch de `_get` con
  una respuesta de slskd de dos ficheros en `Music\\Artist\\2001 - Album`; la fila tiene
  `folder == "Music\\Artist\\2001 - Album"` y conserva `username, speed, freeSlot, album, artist, files, quality, totalSize`).
- `test_soulseek_discography_matching.py`:
  - `test_build_search_queries_strips_edition_parentheses`: `("Low", "Things We Lost in the Fire (Deluxe Edition)")` → `["low things we lost in the fire", "things we lost in the fire"]`.
  - `test_merge_multidisc_rows_joins_disc_subfolders`: `.../Album/CD1` (6 ficheros) y `.../Album/CD2` (7) del mismo peer → una fila, `folder` termina en `Album`, 13 ficheros; las de peers distintos no se funden.
  - `test_match_found_with_exact_track_count`.
  - `test_match_found_with_one_bonus_track` (`near`).
  - `test_match_doubtful_when_track_count_is_off_by_two`.
  - `test_one_short_folder_is_doubtful`: 10 ficheros frente a una edición de 11 → `mismatch`, estado `doubtful`.
  - `test_match_doubtful_when_title_is_only_similar`.
  - `test_match_rejects_compilation_and_other_artist_paths`: carpetas `Various Artists/...` y `Other Artist/2001 - Album` → `not_found`; un título que contiene «Compilation» no se descarta por ello.
  - `test_match_orders_by_quality_tracks_slot_speed`.
  - `test_match_keeps_at_most_five_candidates`.
  - `test_upgrade_mode_requires_strictly_better_quality`: local FLAC 16 (`min_quality_rank=2`): un `"FLAC 16/44kHz"` se descarta, un `"FLAC 24/96kHz"` queda.
  - `test_quality_rank_treats_unknown_bit_depth_as_16`.
  - `test_spread_candidates_across_peers_prefers_unused_peer`.
  - `test_batch_download_quota`: tabla `(2, 0) → 1`, `(2, 3) → 1`, `(3, 0) → 2`, `(1, 0) → 1`, `(1, 1) → 0`, `(0, 0) → 0`.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_soulseek_results.py tests/test_soulseek_discography_matching.py -q`
Expected: FAIL.

- [ ] **Step 3: Implementar** según las reglas de arriba.

- [ ] **Step 4: Verificar que pasan**

Run: el comando del paso 2. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/crate/soulseek.py app/crate/soulseek_discography_matching.py app/tests/test_soulseek_results.py app/tests/test_soulseek_discography_matching.py
git commit -m "feat(acquisition): match MusicBrainz albums to Soulseek folders"
```

---

### Tarea 4: Ajustes del lote

**Files:**
- Modify: `app/crate/api/settings.py` (`GET /api/settings` sección `soulseek`, `PUT /api/settings/soulseek`)
- Modify: `app/crate/api/schemas/settings.py` (`SoulseekSettingsResponse`, `SoulseekSettingsUpdateRequest`)
- Modify: `app/ui/src/pages/Settings.tsx` (`SettingsData.soulseek`, `SoulseekCard`)
- Test: `app/tests/test_settings_soulseek_discography.py`, `app/ui/src/pages/Settings.test.tsx`

**Interfaces:**
- Produces: claves de ajuste `soulseek_discography_search_interval` (segundos, por defecto
  `"10"`, rango 5–120) y `soulseek_discography_max_albums` (por defecto `"50"`, rango 1–200).
  Campos de API `discography_search_interval: int` y `discography_max_albums: int`. Los lectores
  del worker y de la API usan `int(get_setting(<clave>, <defecto>))`.

- [ ] **Step 1: Escribir los tests**

- `test_get_settings_returns_discography_defaults` (`discography_search_interval == 10`, `discography_max_albums == 50`).
- `test_put_soulseek_settings_saves_discography_limits`.
- `test_put_soulseek_settings_rejects_out_of_range_limits` (422 con `discography_search_interval=1`).
- Vitest en `Settings.test.tsx`: `saves the discography search interval and album cap` — la
  tarjeta de Soulseek muestra los campos «Discography search interval (seconds)» y
  «Albums per discography batch», y al guardar llama a `/api/settings/soulseek` con ambos.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_settings_soulseek_discography.py -q && cd .. && npm run --workspace=app/ui test -- Settings`
Expected: FAIL.

- [ ] **Step 3: Implementar.** Validación con `Field(ge=..., le=...)`; los campos de la tarjeta
  usan el `Input` compartido y la receta de formulario existente de `SoulseekCard`.

- [ ] **Step 4: Verificar que pasan** (mismo comando). Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/crate/api/settings.py app/crate/api/schemas/settings.py app/ui/src/pages/Settings.tsx app/ui/src/pages/Settings.test.tsx app/tests/test_settings_soulseek_discography.py
git commit -m "feat(settings): configure Soulseek discography search pace and batch size"
```

---

### Tarea 5: Tarea `soulseek_discography` (búsqueda y reparto)

**Files:**
- Create: `app/crate/worker_handlers/soulseek_discography.py`
- Modify: `app/crate/acquisition_tasks.py`
- Modify: `app/crate/actors.py`, `app/crate/worker.py`, `app/crate/task_registry.py`, `app/crate/observability/metric_catalog_data.py`
- Modify: `app/web/src/data/scale.json` (regenerado)
- Test: `app/tests/test_soulseek_discography_handler.py`, `app/tests/test_acquisition_tasks.py`

**Interfaces:**
- Consumes: tarea 1 (jobs, queries), tarea 2 (`get_release_group_track_counts`), tarea 3
  (`build_search_queries`, `match_candidates`, `quality_rank`, `spread_candidates_across_peers`,
  `batch_download_quota`), tarea 4 (ajustes), `soulseek.start_search/get_search_status/get_search_results`,
  `provider_rate_limits.reserve_provider_slot`, `actors.DOWNLOAD_SEM_MAX`, `actors.DOWNLOAD_TASK_TYPES`
  (estos dos, con import perezoso dentro del handler para no crear un import circular con
  `crate.actors`).
- Produces:
  - `_handle_soulseek_discography(task_id: str, params: dict, config: dict) -> dict` — `params = {"batch_id": str}`; la fase sale de `batch.status`.
  - `SOULSEEK_DISCOGRAPHY_TASK_HANDLERS = {"soulseek_discography": _handle_soulseek_discography}`.
  - `discography_batch_dedup_key(batch_id: str) -> str` → `"soulseek_discography:{batch_id}"`.
  - `soulseek_discography_item_dedup_key(item_id: int) -> str` → `"soulseek:discography:{item_id}"`.
  - `build_soulseek_discography_download_params(batch: dict, item: dict) -> tuple[dict, str]` → (`{artist, album, entity_type: "album", discography_batch_id, discography_item_id, candidates: [...], username, files, file_count}` con `candidates` empezando por `selected_candidate` y siguiendo en el orden guardado (cada uno `{username, folder, files: [{filename, size}], file_count, expected_track_count}`), `username`/`files`/`file_count` del primero (para la cola y el UI existentes), y `upgrade_album_id` = `local_album_id` cuando `upgrade`; `soulseek_discography_item_dedup_key(item["id"])`).
  - Constantes: `SEARCH_PROVIDER = "soulseek_search"`, `SEARCH_POLL_SECONDS = 5`,
    `SEARCH_TIMEOUT_SECONDS = 45`, `MUSICBRAINZ_RETRY_SECONDS = 300`,
    `DISPATCH_POLL_SECONDS = 15`.
  - Pool: `"soulseek_discography": TaskPoolConfig("default", 1, 300, 0)`. Cola `default` porque
    cada ejecución dura segundos y suelta el proceso con `run_again_later`, mientras que
    `maintenance` es un único proceso compartido con reparaciones y sincronizaciones largas que
    congelarían el progreso en vivo. No va en `DOWNLOAD_TASK_TYPES` ni en
    `RESOURCE_GOVERNED_TASK_TYPES`.

Fase de búsqueda (`batch.status == "searching"`), una acción por ejecución:
1. `is_cancelled(task_id)` → lote `cancelled`, devuelve `{"status": "cancelled"}`.
2. `item = get_next_search_item(batch_id)`. Si no queda ninguno: aplica
   `spread_candidates_across_peers` (guarda `selected_candidate`), lote `review`, devuelve
   `{"status": "review", "found": n, "doubtful": n, "not_found": n}`.
3. Sin `edition_track_counts`: los pide; con `MusicBrainzUnavailable` emite progreso «Waiting for
   MusicBrainz» y devuelve `run_again_later(MUSICBRAINZ_RETRY_SECONDS, ...)`.
4. Sin `search_id`: si `next_search_at` está en el futuro, `run_again_later(resto)`. Si
   `next_search_at` ya pasó, el hueco estaba reservado: busca sin reservar y limpia
   `next_search_at`. Si es nulo, `wait = reserve_provider_slot(SEARCH_PROVIDER, interval)`; con
   `wait > 0` guarda `next_search_at = now + wait` y `run_again_later(wait)`; con `wait == 0`
   busca. Buscar = `start_search(build_search_queries(...)[search_query_index])`, guarda
   `search_id`, `search_started_at`, disco `searching`, `run_again_later(SEARCH_POLL_SECONDS)`.
   `start_search` devuelve `None` → disco `not_found` con `error="soulseek unavailable"`.
5. Con `search_id`: si la búsqueda no ha terminado y no han pasado `SEARCH_TIMEOUT_SECONDS`,
   `run_again_later(SEARCH_POLL_SECONDS)`. Si no, `get_search_results(search_id, get_setting("soulseek_quality", "flac"))`
   y `match_candidates(..., min_quality_rank=quality_rank(local) if upgrade else 0)`. Sin
   candidatos y `search_query_index == 0` → `search_query_index = 1`, limpia `search_id` y
   vuelve a 4 en la siguiente ejecución. Si no, guarda `status` y `candidates`.
6. Cada paso emite `TaskProgress(phase="searching", done=<discos resueltos>, total=<discos>, item=<título>)`.

Fase de descarga (`batch.status == "downloading"`):
1. `is_cancelled` → igual que arriba (las descargas ya encoladas siguen).
2. `reconcile_discography_downloads(batch_id)`.
3. `quota = batch_download_quota(DOWNLOAD_SEM_MAX, count_active_manual_download_tasks(DOWNLOAD_TASK_TYPES))`;
   `claim_and_enqueue_discography_download(batch_id, quota=quota, build_task_params=build_soulseek_discography_download_params)`.
4. Si quedan discos `queued` o `downloading` → `run_again_later(DISPATCH_POLL_SECONDS, ...)` con
   `TaskProgress(phase="downloading", done=<terminados>, total=<encolados al empezar>)`. Si no →
   lote `done`, devuelve `{"status": "done", "completed": n, "failed": n}`.

Cualquier otro estado (`review`, `done`, `cancelled`) → `{"status": "skipped"}`.

- [ ] **Step 1: Escribir los tests**

En `test_soulseek_discography_handler.py`, llamando al handler directamente con monkeypatch de
los jobs, de `crate.soulseek`, de `reserve_provider_slot` y de MusicBrainz (modelo:
`tests/test_check_new_releases_batches.py`):
- `test_search_phase_reserves_slot_and_starts_first_query`: `wait == 0` → `start_search("low things we lost in the fire")`, resultado con `RUN_AGAIN_AFTER_KEY == 5`.
- `test_search_phase_waits_for_global_slot_without_sleeping`: `wait == 7.5` → `next_search_at` guardado, `RUN_AGAIN_AFTER_KEY == 7.5`, `start_search` no llamado, `time.sleep` no llamado.
- `test_search_phase_searches_without_reserving_when_slot_was_booked`.
- `test_search_phase_polls_until_complete_or_timeout`.
- `test_search_phase_falls_back_to_title_only_query`.
- `test_search_phase_waits_when_musicbrainz_unavailable`: `RUN_AGAIN_AFTER_KEY == 300`, el disco sigue `pending`.
- `test_search_phase_finishes_in_review_with_spread_peers`.
- `test_download_phase_reconciles_before_dispatch` (orden de llamadas).
- `test_download_phase_waits_while_manual_download_is_pending`: `DOWNLOAD_SEM_MAX = 1`, una manual activa → `claim_...` recibe `quota=0`, `RUN_AGAIN_AFTER_KEY == 15`.
- `test_download_phase_finishes_when_all_items_terminal`.
- `test_cancelled_task_marks_batch_cancelled`.
- `test_second_run_after_review_is_skipped` (idempotencia).

En `test_acquisition_tasks.py`:
- `test_build_discography_download_params_starts_at_selected_candidate`.
- `test_build_discography_download_params_sets_upgrade_album_id_only_for_upgrades`.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_soulseek_discography_handler.py tests/test_acquisition_tasks.py -q`
Expected: FAIL.

- [ ] **Step 3: Implementar el handler y los parámetros**

- [ ] **Step 4: Registrar el tipo de tarea**

- `TASK_POOL_CONFIG` en `actors.py`: la línea literal
  `"soulseek_discography": TaskPoolConfig("default", 1, 300, 0),` (el test de paridad de
  `app/web` busca `"<tipo>": TaskPoolConfig("<cola>"`).
- `_HANDLER_GROUPS` en `worker.py`: grupo nuevo
  `("crate.worker_handlers.soulseek_discography", "SOULSEEK_DISCOGRAPHY_TASK_HANDLERS", ("soulseek_discography",))`.
- `task_registry.py`: `"soulseek_discography": TaskTypeInfo("Soulseek discography", "acquisition")`.
- `metric_catalog_data.py`: `"soulseek_discography"` en `LABEL_VALUES["worker_task_type"]`, en
  orden alfabético (antes de `"soulseek_download"`).
- Regenerar: `node app/web/scripts/scale-numbers.mjs`.

- [ ] **Step 5: Verificar que pasan, con los contratos de tareas y la paridad web**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_soulseek_discography_handler.py tests/test_acquisition_tasks.py tests/test_task_runtime_contract.py tests/test_task_registry.py tests/test_actor_config.py tests/test_task_queue_routing.py tests/test_actors.py -q && cd web && npx vitest run src/content/admin/viz.test.ts`
Expected: PASS; `scale.json` con `taskTypes` incrementado en 1.

- [ ] **Step 6: Commit**

```bash
git add app/crate/worker_handlers/soulseek_discography.py app/crate/acquisition_tasks.py app/crate/actors.py app/crate/worker.py app/crate/task_registry.py app/crate/observability/metric_catalog_data.py app/web/src/data/scale.json app/tests/test_soulseek_discography_handler.py app/tests/test_acquisition_tasks.py
git commit -m "feat(acquisition): search and dispatch Soulseek discography batches"
```

---

### Tarea 6: Modo lote de `soulseek_download`

**Files:**
- Create: `app/crate/worker_handlers/soulseek_discography_download.py`
- Modify: `app/crate/worker_handlers/acquisition.py` (`_handle_soulseek_download`, desvío al principio, tras el de `agent_command`)
- Test: `app/tests/test_soulseek_discography_download.py`, `app/tests/test_acquisition_handlers.py`

**Interfaces:**
- Consumes: parámetros de `build_soulseek_discography_download_params` (tarea 5),
  `finish_discography_item` (tarea 1), y de `acquisition.py` los helpers existentes
  `_select_soulseek_task_downloads`, `_soulseek_download_completed/_failed/_active`,
  `_search_alternate_peers`, `_select_soulseek_alternate_completions`,
  `_move_soulseek_completed_files`, `_finalize_upgrade_quarantine`,
  `_emit_acquisition_completed_for_albums`, `quarantine_album`, `unquarantine_album`.
- Produces:
  - `handle_discography_soulseek_download(task_id: str, params: dict, config: dict) -> dict`.
  - `@dataclass CandidateOutcome(reason: Literal["complete", "partial", "mostly_failed", "rejected", "queued_timeout", "vanished", "cancelled", "timeout"], completed: list[dict], failed: list[dict])`.
  - `poll_candidate_transfer(task_id: str, *, username: str, files: list[dict], max_wait_seconds: int, queued_timeout_seconds: int) -> CandidateOutcome`.
  - `set_aside_incomplete_download(config: dict, completed_files: list[dict], *, batch_id: str, item_id: int) -> str` — mueve los ficheros a `<downloads_path>/_discography_failed/<batch_id>/<item_id>/` con `os.replace` y devuelve la ruta.
  - Constantes: `CANDIDATE_MAX_WAIT_SECONDS = 1200`, `CANDIDATE_QUEUED_TIMEOUT_SECONDS = 600`,
    `TASK_DEADLINE_SECONDS = 6000` (margen bajo el límite de 7200 s de `soulseek_download`),
    `MOSTLY_FAILED_RATIO = 0.5`.

Flujo:
1. Si `upgrade_album_id`: guardar la ruta del disco actual y `quarantine_album` (como hoy).
2. Para cada candidato en orden, mientras no se supere `TASK_DEADLINE_SECONDS`:
   `download_files(username, files)`; si `enqueued` está vacío → `rejected`, siguiente. Si no,
   `poll_candidate_transfer`. Razones `rejected`, `queued_timeout` (todos los ficheros siguen en
   cola pasado `CANDIDATE_QUEUED_TIMEOUT_SECONDS`), `mostly_failed` (más de la mitad fallidos sin
   nada en curso), `vanished` (slskd ya no lista las transferencias y los ficheros no están en
   disco según `_locate_soulseek_download_file`; si están, cuentan como completados) y `timeout`
   → siguiente candidato. `partial` (algún fallo, mayoría bien) → `_search_alternate_peers` para los que
   faltan y se suma lo recuperado. `complete` → fin del bucle. `cancelled` → disco `failed`,
   devuelve `{"status": "cancelled"}`.
3. Completo si los ficheros de audio completados ≥ `expected_track_count` del candidato usado.
4. Completo → mismo camino que hoy: `_move_soulseek_completed_files`, `LibrarySync.sync_album`,
   `_finalize_upgrade_quarantine` si es mejora, `_emit_acquisition_completed_for_albums`;
   `finish_discography_item(status="completed", result={moved, username, folder})`; devuelve el
   mismo dict que el camino manual.
5. Incompleto → no importa; `set_aside_incomplete_download`; `unquarantine_album` si es mejora;
   `finish_discography_item(status="failed", error="incomplete: <n>/<esperado>", result={"set_aside": ruta})`;
   devuelve `{"status": "failed", "error": "incomplete", ...}` (la tarea queda `failed` sin
   reintento).

- [ ] **Step 1: Escribir los tests**

En `test_soulseek_discography_download.py` (monkeypatch de `crate.soulseek`, de los helpers de
`acquisition.py` y de los jobs; `time.sleep` parcheado):
- `test_batch_mode_starts_its_own_transfers`: `download_files` recibe `[{filename, size}]` del primer candidato.
- `test_rejected_candidate_moves_to_next`.
- `test_queued_too_long_moves_to_next_candidate`.
- `test_vanished_transfers_count_as_failed_candidate`.
- `test_vanished_transfers_with_files_on_disk_count_as_completed`.
- `test_partial_failure_uses_alternate_peers_before_next_candidate`.
- `test_incomplete_after_all_candidates_is_set_aside_not_imported`: `_move_soulseek_completed_files` no se llama; ficheros en `_discography_failed/<batch>/<item>/`; disco `failed`; resultado `status == "failed"`.
- `test_incomplete_upgrade_restores_quarantined_album`.
- `test_complete_download_imports_and_marks_item_completed`.
- `test_stops_trying_candidates_after_task_deadline`.
- `test_cancelled_batch_download_marks_item_failed`.

En `test_acquisition_handlers.py`:
- `test_manual_soulseek_download_does_not_use_batch_mode`: sin `discography_item_id`,
  `handle_discography_soulseek_download` no se llama y el resultado del camino manual (incluido
  el `incomplete: True` actual) no cambia.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_soulseek_discography_download.py tests/test_acquisition_handlers.py -q`
Expected: FAIL en los nuevos.

- [ ] **Step 3: Implementar.** El desvío en `_handle_soulseek_download` es
  `if params.get("discography_item_id"): return handle_discography_soulseek_download(...)`, con
  import perezoso para no crear un import circular.

- [ ] **Step 4: Verificar que pasan** (mismo comando). Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/crate/worker_handlers/soulseek_discography_download.py app/crate/worker_handlers/acquisition.py app/tests/test_soulseek_discography_download.py app/tests/test_acquisition_handlers.py
git commit -m "feat(acquisition): download discography albums across Soulseek peers"
```

---

### Tarea 7: Endpoints de la discografía

**Files:**
- Create: `app/crate/api/acquisition_discography.py`
- Create: `app/crate/api/schemas/acquisition_discography.py`
- Modify: `app/crate/api/schemas/__init__.py`, `app/crate/api/__init__.py`, `app/crate/api/cache_events.py`
- Test: `app/tests/test_acquisition_discography_api.py`, `app/tests/test_openapi_contract.py`

**Interfaces:**
- Consumes: tareas 1, 2, 4 y 5.
- Produces (todas con `APIRouter(prefix="/api/acquisition", tags=["acquisition"])`, guarda
  `_require_acquisition_manager` de `api/acquisition.py` —
  `library.import.manage` o `library.tidal.manage` —, `response_model`, `responses` y `summary`):

| Método y ruta | Request → Response | Notas |
| --- | --- | --- |
| `GET /musicbrainz/artists?q=` | → `MusicBrainzArtistSearchResponse {items: [MusicBrainzArtistCandidate]}` | `q` de 2 a 200 caracteres; `limit` `Query(10, ge=1, le=25)`; 503 si MusicBrainz no responde |
| `GET /musicbrainz/artists/{mbid}/discography?artist_name=` | → `DiscographyResponse` | `build_discography_view`; 503 si no responde |
| `PUT /discography/artists/{artist_id}/mbid` | `ArtistMbidUpdateRequest {mbid}` → `ArtistMbidUpdateResponse {saved, mbid}` | `set_artist_mbid_if_missing`; `mbid` devuelto = el que queda guardado; 404 si el artista no existe |
| `POST /discography` | `DiscographyBatchCreateRequest {artist_mbid, artist_name, library_artist_id?, items: [DiscographyBatchItemRequest {release_group_mbid, upgrade}]}` → `DiscographyBatchCreateResponse {batch_id, task_id}` | 422 si `items` está vacío o supera `soulseek_discography_max_albums`; los datos de cada disco salen de `build_discography_view`, no del cliente; 409 con `batch_id` si ya hay un lote activo del artista; crea el lote y `create_task_dedup("soulseek_discography", {"batch_id"}, dedup_key=discography_batch_dedup_key(...))` en la misma sesión |
| `GET /discography?limit=` | → `DiscographyBatchListResponse` | `Query(20, ge=1, le=100)` |
| `GET /discography/{batch_id}` | → `DiscographyBatchResponse` | 404 si no existe |
| `POST /discography/{batch_id}/download` | `DiscographyDownloadRequest {selections: [{item_id, candidate_index}]}` → `TaskEnqueueResponse` | 409 si el lote no está en `review`; `queue_discography_downloads` + `create_task_dedup` del mismo tipo y clave + `attach_discography_batch_task`, en la misma sesión |
| `POST /discography/{batch_id}/resume` | → `TaskEnqueueResponse` | 409 si el lote no está en `searching` ni `downloading`; `create_task_dedup` + `attach_discography_batch_task` (si ya hay tarea viva, devuelve su id); el handler retoma desde el estado en base de datos |

- `cache_events._INVALIDATION_RULES`: `(re.compile(r"^/api/acquisition/discography/artists/(\d+)/mbid"), ["library", "artist:{1}"])`, por encima de cualquier regla más amplia de `/api/acquisition`.
- El router nuevo se registra en `create_app()` justo después de `acquisition_router`.

- [ ] **Step 1: Escribir los tests**

En `test_acquisition_discography_api.py` (cliente `test_app`, monkeypatch de las funciones de
`crate.db.*`, de `build_discography_view`, de `search_artists` y de `create_task_dedup`):
- `test_search_musicbrainz_artists_returns_candidates`.
- `test_search_musicbrainz_artists_returns_503_when_unavailable`.
- `test_discography_returns_503_when_musicbrainz_unavailable`.
- `test_set_artist_mbid_never_overwrites` (`saved: false`, `mbid` existente).
- `test_create_batch_enqueues_discography_task`: `create_task_dedup` recibe `"soulseek_discography"` y `dedup_key == "soulseek_discography:<batch_id>"`.
- `test_create_batch_rejects_more_albums_than_setting` (422 con 51 discos y el ajuste por defecto).
- `test_create_batch_returns_409_for_active_batch_of_same_artist`.
- `test_create_batch_ignores_client_titles` (título tomado de la vista de MusicBrainz).
- `test_download_requires_batch_in_review` (409).
- `test_download_attaches_new_task_to_batch`: `attach_discography_batch_task` recibe el id de la tarea nueva.
- `test_resume_requeues_driver_task`: lote `downloading` → `create_task_dedup("soulseek_discography", ...)` y `attach_discography_batch_task`; lote `done` → 409.
- `test_discography_routes_require_acquisition_capability` (403 sin `library.import.manage` ni `library.tidal.manage`).

En `test_openapi_contract.py`, ampliando
`test_openapi_types_acquisition_routes_and_marks_them_authenticated`: las ocho rutas llevan
`security == [{"cookieAuth": []}, {"bearerAuth": []}]`, etiqueta `acquisition` y `$ref` que
termina en el modelo de la tabla.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_acquisition_discography_api.py tests/test_openapi_contract.py -q`
Expected: FAIL.

- [ ] **Step 3: Implementar.** Handlers `def` (no `async`); `HTTPException` para los errores;
  `is_musicbrainz_unavailable` / `MusicBrainzUnavailable` → 503 con
  `detail="MusicBrainz is not responding"`.

- [ ] **Step 4: Verificar que pasan, con las guardas de la API**

Run: `cd app && ../.venv/bin/python -m pytest tests/test_acquisition_discography_api.py tests/test_openapi_contract.py tests/test_db_access_boundaries.py tests/test_api_blocking_boundaries.py tests/test_api_security.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/crate/api app/tests/test_acquisition_discography_api.py app/tests/test_openapi_contract.py
git commit -m "feat(acquisition): expose Soulseek discography batches in the API"
```

---

### Tarea 8: Pantalla del lote (con validación visual de Diego)

**Files:**
- Create: `app/ui/src/pages/SoulseekDiscography.tsx`, `app/ui/src/pages/SoulseekDiscography.test.tsx`
- Create: `app/ui/src/components/acquisition/discography/discographyTypes.ts`, `discographyStatus.ts`, `DiscographySelectionList.tsx`, `DiscographyBatchReview.tsx`
- Modify: `app/ui/src/App.tsx`

**Interfaces:**
- Consumes: los endpoints de la tarea 7 (tipos TS escritos a mano en `discographyTypes.ts`, con
  los mismos nombres de campo que los modelos Pydantic), `useApi`, `api`, `useTaskEvents`.
- Produces:
  - Rutas `download/discography/new` (query `mbid`, `artist`, opcional `artistId`) y
    `download/discography/:batchId`, dentro de `RequireCapabilities anyOf={ACQUISITION_MANAGE}`,
    sin entrada de sidebar (son subpáginas de Acquisition).
  - `export function SoulseekDiscography()`.
  - `DISCOGRAPHY_ITEM_STATUS: Record<ItemStatus, { label: string; tone: InfoBadgeTone }>` en `discographyStatus.ts`.

Copy exacto (inglés, como el resto del admin):
- Título: `Soulseek discography`; subtítulo: el nombre del artista.
- Selección: casilla por disco, columnas título, año y tipo; badge `In library` en los que ya
  están; interruptor `Search better quality` por disco poseído; botón `Search {n} albums on Soulseek`.
- Estados: `Pending`, `Searching`, `Found`, `Doubtful`, `Not found`, `Queued`, `Downloading`,
  `Downloaded`, `Failed`, `Skipped`.
- Candidato: peer, calidad, `{audio}/{esperado} tracks`; selector `Candidate` con los hasta 5.
- Botón final: `Download {n} albums`.
- MusicBrainz caído: `MusicBrainz is not responding. Try again in a minute.` + botón `Retry`.
- Lote activo existente (409): toast `This artist already has an active batch` y navegación a ese lote.
- Lote parado (`searching`/`downloading` cuya tarea terminó): aviso `This batch stopped before finishing.` + botón `Resume` (`POST .../resume`).

- [ ] **Step 1: PARADA — validar el aspecto con Diego**

Antes de escribir código de UI, preparar en la maqueta persistente de Diego
(`localhost:5186`, criterio visual de V3) o como captura sobre ella las tres vistas del lote
(selección; revisión con encontrado / dudoso / no encontrado y cambio de candidato; progreso de
descarga y lote parado) y también los elementos de la tarea 9 (sección `MusicBrainz artists` de
Acquisition, acción de la cabecera del artista y diálogo de confirmación), aplicando `app/ui/ADMIN_UI_REVIEW_CHECKLIST.md`. No seguir hasta que Diego apruebe
por escrito; anotar en el commit de esta tarea la fecha y los ajustes que pida. Si pide un
componente compartido nuevo, entra en `@crate/ui` con su entrada de showcase (ver «Estructura
de ficheros»). Por defecto se construye con `HairlineList`/`HairlineRow`, `Checkbox`,
`InfoBadge`, `AdminSelect`, `ProgressHairline`, `MonoLabel`, `ActionGroup` y `ErrorState` de
`@crate/ui`.

- [ ] **Step 2: Escribir los tests**

En `SoulseekDiscography.test.tsx` (patrón de `pages/Backups.test.tsx`:
`renderWithAdminProviders`, mocks de `@/lib/api`, `@/hooks/use-api` y `@/hooks/use-task-events`):
- `preselects albums and EPs and leaves owned albums unchecked`.
- `shows the MusicBrainz outage message with a retry action` (503 → copy exacto; `Retry` vuelve a pedir la discografía).
- `creates a batch with the checked albums and opens it` (`POST /api/acquisition/discography` con `items` marcados y `upgrade` solo en los poseídos con el interruptor; navega a `/download/discography/<id>`).
- `opens the existing batch on conflict`.
- `shows found, doubtful and not found items with their candidate` (peer, calidad, `10/10 tracks`).
- `changes the candidate and downloads the selected albums` (`POST .../download` con `{item_id, candidate_index}`; los `not_found` y desmarcados no van).
- `refreshes the batch when its task reports progress`.
- `hides download controls while the batch is searching`.
- `offers to resume a batch whose task stopped` (`POST .../resume` y se sigue la tarea nueva).

- [ ] **Step 3: Ejecutarlos y ver que fallan**

Run: `npm run --workspace=app/ui test -- SoulseekDiscography`
Expected: FAIL.

- [ ] **Step 4: Implementar** según la vista aprobada. El progreso se sigue con
  `useTaskEvents(batch.task_id)` y un `refetch` del lote en cada evento (sin bucles de polling;
  dependencias del efecto solo con la identidad de la conexión).

- [ ] **Step 5: Verificar que pasan, con typecheck y lint**

Run: `npm run --workspace=app/ui test -- SoulseekDiscography && npm run --workspace=app/ui typecheck && npm run --workspace=app/ui lint`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add app/ui/src/pages/SoulseekDiscography.tsx app/ui/src/pages/SoulseekDiscography.test.tsx app/ui/src/components/acquisition/discography app/ui/src/App.tsx
git commit -m "feat(ui): review and download Soulseek discography batches"
```

---

### Tarea 9: Puntos de entrada (Acquisition y página del artista), documentación y validación final

**Files:**
- Create: `app/ui/src/components/acquisition/MusicBrainzArtistResults.tsx` (+ `.test.tsx`)
- Modify: `app/ui/src/pages/Download.tsx`, `app/ui/src/pages/Download.test.tsx`
- Create: `app/ui/src/components/artist/MusicBrainzArtistConfirmDialog.tsx` (+ `.test.tsx`)
- Modify: `app/ui/src/components/artist/ArtistHeroSection.tsx`, `ArtistHeroSection.test.tsx`, `app/ui/src/pages/Artist.tsx`, `app/ui/src/pages/Artist.test.tsx`
- Modify: `app/ui/src/admin-icon-policy.test.ts`
- Modify: `docs/technical/05-enrichment-acquisition-and-integrations.md`

**Interfaces:**
- Consumes: `GET /api/acquisition/musicbrainz/artists`, `PUT /api/acquisition/discography/artists/{artist_id}/mbid`,
  rutas de la tarea 8.
- Produces:
  - `MusicBrainzArtistResults({ query }: { query: string })` — lista de candidatos (nombre,
    desambiguación, país, `begin–end`) con el botón `Download full artist (Soulseek)` que navega a
    `/download/discography/new?mbid=…&artist=…`; estado propio de error con el copy de
    MusicBrainz caído y `Retry`.
  - `ArtistHeroSection` props nuevas `canSearchSoulseekDiscography?: boolean` y
    `onSearchSoulseekDiscography?: () => void`; acción con `label="Search discography on Soulseek"`,
    icono Solar de `@crate/ui/icons` con `data-admin-ux="artist-soulseek-discography"`.
  - `MusicBrainzArtistConfirmDialog({ open, artistId, artistName, onOpenChange, onConfirmed })` —
    título `Is this the artist?`, candidatos de MusicBrainz por nombre, botón `Use this artist`;
    al confirmar hace el `PUT` del MBID y llama a `onConfirmed(mbid)`.

Comportamiento:
- Acquisition: en la pestaña de búsqueda, la sección `MusicBrainz artists` va encima de las
  pestañas de proveedor (Tidal/Soulseek), se lanza desde `doSearch` con 2 o más caracteres con su
  propio `AbortController` y no depende de la respuesta de Tidal. La pestaña de Tidal no cambia.
- Página del artista: `canSearchSoulseekDiscography = hasCapability("library.import.manage") || hasCapability("library.tidal.manage")`.
  Con `artist.mbid` navega directamente a la selección con `artistId`; sin él abre el diálogo y,
  al confirmar, navega con el MBID elegido.

- [ ] **Step 1: Escribir los tests**

- `MusicBrainzArtistResults.test.tsx`: `lists MusicBrainz candidates with disambiguation and years`, `opens the discography of the chosen artist`, `shows the outage message when MusicBrainz is unavailable`.
- `Download.test.tsx`: `shows MusicBrainz artists even when Tidal search fails` y `searches MusicBrainz with the submitted query` (`/api/acquisition/musicbrainz/artists?q=Caspian`).
- `ArtistHeroSection.test.tsx`: `renders the Soulseek discography action only with the capability`.
- `Artist.test.tsx`: `navigates to the discography when the artist has an MBID` y `asks to confirm the MusicBrainz artist when the MBID is missing`.
- `MusicBrainzArtistConfirmDialog.test.tsx`: `saves the confirmed MBID and reports it` (`PUT` con `{mbid}`; `onConfirmed` recibe el MBID devuelto por la API).
- `admin-icon-policy.test.ts`: entrada `["ArtistHeroSection:artist-soulseek-discography", ["@crate/ui/icons", "<glifo Solar elegido>"]]`.

- [ ] **Step 2: Ejecutarlos y ver que fallan**

Run: `npm run --workspace=app/ui test -- MusicBrainzArtist Download ArtistHeroSection Artist.test admin-icon-policy`
Expected: FAIL en los nuevos.

- [ ] **Step 3: Implementar** con los mismos componentes y receta de cabecera que las acciones
  actuales de `ArtistHeroSection` y las tarjetas de artista de `Download.tsx` (validadas en la
  tarea 8).

- [ ] **Step 4: Verificar que pasan** (mismo comando). Expected: PASS.

- [ ] **Step 5: Documentar.** En `docs/technical/05-enrichment-acquisition-and-integrations.md`,
  una sección «Discografía por Soulseek» en es-ES: flujo, tablas, tarea `soulseek_discography`
  y sus dos fases, ajustes, cupo frente a descargas manuales y regla de disco incompleto (ruta
  `_discography_failed`).

- [ ] **Step 6: Validación completa (una vez)**

Run: `make dev-test` y `npm run design-system:showcase:check`
Expected: todo verde. Si falla algo ajeno a este trabajo, anotarlo en el informe sin taparlo.

- [ ] **Step 7: Commit**

```bash
git add app/ui/src docs/technical/05-enrichment-acquisition-and-integrations.md
git commit -m "feat(ui): start Soulseek discography downloads from Acquisition and artist pages"
```
