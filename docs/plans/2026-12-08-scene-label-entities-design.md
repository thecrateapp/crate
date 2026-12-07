# Scenes and labels as first-class entities

Status: decisions of 2026-12-08 applied (owner answered all six open points). No code is written
until the implementation plan is approved. One PR in Crate: model, importer, read API, admin UI and
LLM enrichment. The Listen scene and label pages are phase 2 (see section 2).

## 1. Understanding (what was asked, what is assumed)

Said by the owner:

- Scenes and labels stop being artist facets and become full entities, each with a description
  blob (a bio) that future scene and label pages will show.
- Crate no longer takes scenes from crate-brain. Crate asks an LLM (Gemini, a paid service, Crate's
  decision) for the scenes of each artist, and of each new artist, with crate-brain facts as context.
- `library-artists-scenes-curated.csv` plus Gemini's pass A sheet is the golden seed
  (163 scenes, 23 labels, 36 genres, 413 artists). Everything in it is high confidence, so there is
  no confidence column.
- Scene names are free text, not `<place> <genre>`. Transversal scenes have no place. An artist can
  belong to several scenes. Sub-scenes stay independent of their parents. A scene born from a genre
  is kept as both a genre and a scene. Venues, crews and collectives are scenes; labels are not.
- Label-shaped scenes become labels, linked to artists as a label. Labels missing from crate-brain are
  created in Crate.
- Hybrid tags that carry a scene or label facet are re-pointed to the entity by alias.
- Everything lands in one PR, UI and LLM enrichment included.

Assumed (correct me):

- The era "waves" (second wave emo, third wave ska, first wave black metal, emo revival, ...) are
  kept as translocal scenes that are also genres where the seed says so. This is reversible by a
  data edit, not a schema change. Midwest emo is its own scene entity.
- The crate-brain side (removing scenes from its catalog, `scenes.toml`, its AGENTS.md rule) is a
  separate change that needs its owner's approval, because it alters a published contract. This PR
  only stops Crate from consuming brain scenes.
- No real Gemini call is made as part of building or testing this PR. Running enrichment against
  Gemini needs the owner's express approval each time.

## 2. Non-goals

- Changing crate-brain. Calling Gemini for real. Scraping the web for bios.
- Listen pages for scenes and labels (hero, bio, members, anchors, routes, Listen caching and search).
  Phase 2, once the admin is done and the design can be reviewed; it will probably come with a revamp
  of the genre pages. The data this PR adds (descriptions, anchors, members) is what those pages read.
- Moving eras and origins out of facets. They stay facets.

## 3. Data model (migration 183, schema section `entities_v183`)

Shape copies `genre_taxonomy_nodes`: `id SERIAL`, `entity_uid UUID`, unique `slug`, unique `name`.
The section follows the repo rules: idempotent DDL, called from `schema_bootstrap.py`, with a
parity test like `test_catalog_suppressions_migration.py`, and a `downgrade()`.

```
scenes(id, entity_uid, slug, name,
       kind CHECK IN ('city','region','national','collective','translocal'),
       place, country, genre_slug NULL -> genre_taxonomy_nodes.slug,
       first_year NULL, last_year NULL,      -- NULL last_year = still active
       broader_id NULL -> scenes.id,          -- display hint only, never inherited membership
       description, description_source ('seed'|'manual'|'ai'|''), description_model,
       description_updated_at, source ('seed'|'manual'|'ai'|'migrated'), reviewed BOOL)
scene_aliases(alias_slug PK, alias_name UNIQUE, scene_id)
labels(id, entity_uid, slug, name, country, musicbrainz_mbid NULL, discogs_ids JSONB,
       description, description_source, description_model, description_updated_at,
       source, reviewed BOOL)
label_aliases(alias_slug PK, alias_name UNIQUE, label_id)
scene_labels(scene_id, label_id)              -- anchor labels of a scene
artist_scenes(artist_id, scene_id, source ('seed'|'ai'|'manual'), model, evidence, created_at,
              PRIMARY KEY (artist_id, scene_id))
artist_labels(artist_id, label_id, role NULL, source ('seed'|'ai'|'manual'), model, evidence,
              created_at, PRIMARY KEY (artist_id, label_id))
```

Rules:

- A scene and a genre with the same name are two rows in two namespaces, linked by
  `scenes.genre_slug`. Scenes never go through the hybrid-tag decomposer, and scene membership never
  feeds an artist's origin.
- Alias collisions are rejected at write time across names and aliases of the same table.
- Assignments written by an LLM carry `source='ai'` and the model. Nothing is `high/medium/low`.
- Label assignments from crate-brain stay in `library_artist_catalog_facets` (dimension `label`,
  `label_mbid`, batches, undo and suppressions keep working unchanged). A read view
  `artist_label_assignments` unions `artist_labels` with those catalog rows resolved through
  `labels.musicbrainz_mbid`. The catalog apply step creates the label entity when the MBID is new
  (`source='migrated'` on first sight, `reviewed=false`).
- Scene rows are no longer produced from the catalog. Existing catalog scene rows are deleted by the
  migration; the CHECK constraints of `library_artist_facets`, the catalog tables and
  `genre_taxonomy_facet_values` are narrowed to the dimensions that remain.

### Read-compat adapter (design choice for review)

`scene` and `label` stop being stored facet dimensions, but about 25 read sites use
`ARTIST_FACET_DIMENSIONS`: radio facet seeds, Home facet mixes, `facet:<dim>:<slug>` path endpoints,
playlist rule fields `facet_scene` / `facet_label`, `GET /api/facets/artists`. Rewriting each one is the
largest risk in this PR. Instead the query layer keeps answering `scene` and `label` dimensions from
the entity tables (`list_artist_facet_values`, `get_artists_for_facet`, `get_artist_facets`), so those
consumers keep their contract and slugs. Only the write paths and the stored tables change. The
dimension names are documented as read-only compatibility names. If you prefer a clean break, it is a
follow-up that touches those readers one by one.

## 4. Migration of existing data (inside the 183 data step, one transaction, idempotent)

1. Approved `library_artist_facets` rows with dimension `scene` or `label`: resolve by slug, then by
   alias, against the entities already imported from the seed. A match becomes an `artist_scenes` or
   `artist_labels` row with `source='manual'`. No match creates a stub entity
   (`source='migrated'`, `reviewed=false`) so no approved data is lost; an admin merges or deletes
   it later. A report lists every stub.
2. Hybrid tags (`genre_taxonomy_raw_tag_facets`) pointing to a scene or label value are re-pointed to
   the entity by alias. A tag with no matching entity keeps working as a plain raw tag. Membership
   derived from a tag is read-only and shown through the assignment views with `source='tag'`.
3. Catalog scene rows are deleted; catalog label rows stay.
4. Order matters: the seed import must run before the data step, so the migration runs after
   `import-seed` on an instance that has one, and creates stubs when it has none. Dry-run mode prints
   counts without writing.

## 5. Seed import

- `scenes.csv`, `labels.csv`, `genres.csv` are the shared vocabulary: public knowledge, shipped in the
  repo under `app/crate/seeds/entities/` (decision 3 below).
- `artist_scenes.csv`, `artist_labels.csv`, `artist_genres.csv` hold library membership, keyed by
  Crate artist id (instance data, not versioned). The importer matches by id, then by exact name, and
  reports every artist it cannot resolve.
- Command: `crate entities import-seed <dir> [--dry-run]`, also exposed as a task. Idempotent upsert by
  slug; never deletes. `description` stays empty until written or generated.
- A validator runs first and fails the import on: duplicate slugs, alias collisions, a `broader` that
  is missing, a `genre_slug` that does not exist after genres are created.
- Genres from `genres.csv` become taxonomy nodes when missing; `artist_genres.csv` is applied through the
  existing artist-genre path (to be located in the plan).

## 6. Read API and artist page

- `GET /api/scenes`, `/api/scenes/{slug}`, `/api/labels`, `/api/labels/{slug}`. Detail returns
  attributes, description, aliases, broader and narrower scenes, anchor labels or anchored scenes, a
  page of member artists and their top albums. Registered under an existing OpenAPI tag, added to
  `_AUTH_REQUIRED_PREFIXES`, with assertions in `test_openapi_contract.py`.
- The read adapter is the `artist_facet_assignments` view, redefined in 183 to also yield `scene` and
  `label` rows from the entity tables (alias-resolved tag membership included). Every reader of the view,
  `facet_profile` among them, keeps working unchanged. The artist page payload also gains `scenes` and
  `labels` arrays with the entity data (slug, name, kind, place; label role) for the admin UI.
  The overflow indicator and ordering fix already committed (`a86cd70fb`) stays.
- No Listen scene or label page in this PR (phase 2). The artist hero still shows scenes and labels as
  plain chips, not links, so the original bug (an approved scene missing from the hero) is fixed here.
- Cache: scopes `scene:<slug>` and `label:<slug>` added to `_SCOPE_CACHE_PREFIXES`. Writes call `broadcast_invalidation("library", "browse:artists", "artist:<id>",
  "scene:<slug>"...)` then wait, as the facet writes do. The `listen:artist_page:` cache is cleared by
  any `artist:` scope already.
- Search: `/api/search` gains `scenes` and `labels` arrays by `ILIKE` over names and aliases (small
  tables, no tsvector). The admin command palette shows them.

## 7. Admin API and UI

- Writes: `POST/PATCH/DELETE /api/scenes|labels/{slug}`, `POST .../aliases`, `POST .../merge`,
  `PUT .../artists/{artist_id}` and `DELETE .../artists/{artist_id}`. Entity CRUD needs
  `curation.genres.write`; assigning or removing artists needs `library.metadata.write`. No new
  capability.
- Merge moves members, aliases and anchors, keeps the target slug, and records the old slug as an alias.
  Delete is refused while members exist unless it is a merge.
- UI: the Scenes and Labels tabs of the Genres page (today a read-only registry) become entity admin:
  list, edit drawer (all attributes, aliases, anchors, bio editor), merge, delete. The artist page
  edits scenes and labels as assignable entities, not facets. Policy and review panels of Crate Brain
  keep only era, origin and label.
- Shared components follow the showcase rule: new component, new `tools/crate-ui-showcase` entry,
  `design-system:showcase:check` green.

## 8. LLM enrichment

All of it reuses the existing AI runtime (`ai/actions.py`, connections, profiles, daily call and
token budgets, fingerprint replay, `ai` and `ai_bulk` lanes). Gemini is one provider configured
through a connection; the key is read from `GEMINI_API_KEY`. No new transport.

### 8.1 Artist entities (`artists.facets.infer` extended)

- The existing `infer_artist_facets` task asks for eras, origins, scenes, labels and genres. For scenes
  and labels the prompt receives the closed vocabulary (slug, name, aliases, kind, place, country,
  genre, years) and the artist facts (name, tags, genres, origin, catalog labels, albums, current
  scenes). Today's catalog-first behaviour is kept for eras, origins and labels; scenes always go to
  the model.
- The model returns, per candidate, either `entity_slug` from the vocabulary, or `new_entity` with full
  attributes and evidence. A validator rejects any slug that is not in the vocabulary, any new entity
  whose name collides with an existing name or alias, and any scene whose kind and place contradict each
  other (a city scene without a place). Rejections become `unsupported` flags, never silent drops.
- The task still saves nothing (`saved: False`). The review dialog gains scene and label sections. Approve
  writes `artist_scenes` / `artist_labels` with `source='ai'` and the model. A `new_entity` candidate creates
  the entity only on approval and needs both capabilities (`curation.genres.write`,
  `library.metadata.write`); it is created with `source='ai'`, `reviewed=false`.
- Vocabulary size: the full list (~190 entities, a few thousand tokens) is sent. Above 500 entities the
  prompt pre-filters by the artist's genres and country; the plan adds that only if the seed grows.

### 8.2 New artists

- A step after `_process_new_content_catalog_facets` queues the entity inference on the `ai_bulk` lane,
  deduplicated per artist. A setting `entities.ai_apply_mode` takes `off | review | auto`, default
  `review` (owner decision). Gemini is already configured as a connection in production; enabling it
  for the new actions is assigning them to a profile in the AI settings, a configuration step the owner
  does, not code in this PR. `review` leaves the proposal for a person. `auto` applies only candidates that match the
  vocabulary, as `source='ai'`; new entities are never auto-created. It honours the connection's daily
  limits and stops cleanly with `AI_DAILY_*_LIMIT` rather than failing the new-content pipeline.
- A manual backfill sweep (like `start_catalog_facets_sweep`) walks the library on the `ai_bulk` lane. It
  does nothing until started, and starting it against Gemini is the owner's call.
- Review mode needs somewhere to hold proposals between runs. The plan stores them in the task result and
  shows a "pending AI suggestions" badge on the artist; no new table.

### 8.3 Descriptions

- New actions `scenes.description.generate` and `labels.description.generate`, modelled on
  `artists.bio.research` and `genre_node_description`. Input: the entity attributes, anchor labels and a
  sample of members with their genres. The prompt forbids unverifiable claims, dates not in the input,
  and any member not in the input. Output is a draft shown in the editor; saving sets
  `description_source='ai'`, the model and the timestamp. A manual edit sets `'manual'`.
- Permission `curation.genres.write`, `ai` lane, same budgets.

### 8.4 Testing without paying

All tests use the fake provider from `tests/`. The default action profile in a fresh install has no
Gemini connection, so nothing is sent until the owner configures one.

## 9. Docs and contracts

- `docs/technical/05-enrichment-acquisition-and-integrations.md` and `docs/technical/crate-brain.md`
  updated (scenes no longer consumed; labels resolved by MBID). Both stay registered in `docs/manifest.json`.
- crate-brain's `README` and `AGENTS.md` change in its own PR, not here.

## 10. Test plan

- Migration: parity with bootstrap, `get_heads() == ["183"]`, upgrade and downgrade, data step
  idempotent (alias match, slug match, unresolved stub, hybrid tag re-point, catalog label kept).
- Seed: the six files validate; import twice changes nothing; an unknown artist is reported, not fatal.
- API: contract tests for every route, permission matrix (403 without the capability), merge keeps
  members and records the alias, delete refused with members.
- Read adapter: `GET /api/facets/artists?dimension=scene`, playlist rule `facet_scene`, a `facet:label:<slug>`
  path endpoint and a radio facet seed still return the same artists as before the migration.
- LLM: vocabulary validator rejects hallucinated slugs; new entity never created without approval;
  `auto` mode applies only vocabulary matches; budget exhaustion leaves the new-content pipeline green.
- UI: Vitest for the artist hero chips (plain chips, scene first, overflow marker), admin drawer, merge
  dialog, review dialog sections; showcase check. No Listen scene or label page tests (phase 2).

## 11. Decisions (owner, 2026-12-08)

1. Read-compat adapter: approved.
2. `entities.ai_apply_mode` defaults to `review`. Gemini is already in production; assigning it to the new
   AI actions is a settings step for the owner.
3. Vocabulary CSVs ship in the repo.
4. Unresolved legacy facets become stub entities.
5. Era waves stay as translocal scenes.
6. One PR. If it becomes unmanageable it can be split at: (a) model, migration, importer; (b) read API and
   artist page; (c) admin; (d) enrichment. The preference is to land everything together.
7. Listen scene and label pages are phase 2, after the admin is done and reviewed.
