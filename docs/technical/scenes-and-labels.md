---
title: Scenes and labels
summary: Local scene and label entities, seed import, artist membership and enrichment.
section: architecture
audience: [operator, developer]
status: canonical
order: 91
verified: 2026-12-19
sources: [app/crate/db/schema_sections/entities_v183.py, app/crate/api/entities.py, app/crate/entities_seed.py, app/crate/worker_handlers/entities.py, app/crate/artist_facet_inference.py, app/crate/entity_refinement.py, app/crate/llm/prompts/entity_refinement.py, app/crate/db/queries/entity_refinement.py, app/crate/db/repositories/entity_refinement.py, app/crate/api/schemas/entity_refinement.py]
---

# Scenes and labels

A scene describes a musical community with shared context such as a place, period, sound or network of people. Its genre reference points to the genre taxonomy. A label represents a record company or imprint and can carry a MusicBrainz MBID and Discogs IDs. A scene can have a broader scene and anchor labels. Both entities have canonical slugs, aliases, a reviewed flag and descriptions with provenance.

Revision 183 adds the entity tables, artist memberships and hybrid raw tag links. Existing facet readers use `artist_facet_assignments`. The view returns `scene` and `label` rows from the new model alongside stored facets. The migration resolves historical assignments against names and aliases. It preserves unmatched approved assignments as unreviewed stubs and records collisions in `entity_migration_report`. Scene and label values that existed only in the facet taxonomy (no approved assignment, no matching entity) are not migrated: each leaves an `unmigrated_taxonomy_value` row with its slug, name, alias count and raw-tag count before it is deleted, so the operator can recreate it. The downgrade is lossy: it drops the entity tables, so memberships and entities created after the upgrade are lost. Crate Brain continues to supply era, origin and label data. Scene membership comes from Crate's own entities.

## Import the vocabulary

The repository includes `scenes.csv`, `labels.csv` and `genres.csv` under `app/crate/seeds/entities`. The optional artist membership CSVs come from the operator's separate export. The importer resolves artists by Crate artist ID first and then by exact artist name. Its report lists unresolved artists.

```sh
./crate entities import-seed app/crate/seeds/entities --dry-run
./crate entities import-seed app/crate/seeds/entities
```

Supply the directory that holds the membership CSVs if you want to import those files alongside the vocabulary. The dry run validates the CSVs and reports counts without writing. Repeating an import keeps the same identities. The importer refreshes seed-owned vocabulary rows and preserves manually created entities. Seeding before the 183 upgrade lets the migration match old values against the curated vocabulary. With the new image available and the database at revision 182, the import command can prepare the entity tables while the existing facet view continues serving reads. Run the normal migration to switch the read adapter to the entity model.

## Manage entities and memberships

Use **Genres → Scenes** or **Genres → Labels** to edit attributes, aliases, descriptions, anchors and hybrid raw tag links. A merge moves memberships and references to its destination and preserves the source slug as an alias. Deleting an entity requires it to have no members. On an artist page use the **Edit scenes** and **Edit labels** icon actions in the header to change direct membership. The artist's scenes and labels lead its facet pills (`scene | …`, `label | …`) and each links to its entity page; when the row is longer than six pills, the dashed `+N` pill expands the rest.

`GET /api/scenes` and `GET /api/labels` accept `q` for name and alias search. Entity detail routes return metadata, related entities and paginated members with top albums. The admin command palette requests `GET /api/search?fields=entities`. Viewing requires `library.view`. Entity management requires `curation.genres.write` and changing direct artist membership requires `library.metadata.write`.

## Enrich artists and draft descriptions

Assign a provider profile in AI settings to each action you intend to use.

| Action | Use |
| --- | --- |
| `artists.facets.infer` | Suggest artist memberships from the local vocabulary and approved evidence. |
| `scenes.description.generate` | Draft a scene description from the entity and its members. |
| `labels.description.generate` | Draft a label description from the entity and its members. |
| `scenes.refine` | Propose member removals, missing library artists, attribute and alias changes for a scene. |
| `labels.refine` | Propose member removals, missing library artists, country and alias changes for a label. |

Inference exposes unsupported values with a reason. A draft for an entity outside the vocabulary needs explicit review by someone with both curation and metadata capabilities. Descriptions can be edited before saving. Saving the unchanged draft preserves the model attribution.

The `entities.ai_apply_mode` setting governs new-artist enrichment. `review` is the default and exposes pending suggestions on the artist page. `auto` applies matches in the existing vocabulary. `off` disables the new-artist hook. The **Run artist enrichment** action in the Scenes tab queues a bounded sweep for artists without scene or label memberships. Enrichment uses the configured daily AI budget.

## Refine a scene or label with AI

A refinement reviews one entity and produces a single proposal; nothing changes until a curator approves part of it. It follows the `artists.facets.infer` pattern: the request accepts the action's AI configuration, the `refine_entity` task resumes it on the `ai` queue, makes one model call with a private response, and stores the validated proposal as its result. Revision 191 admits `scenes.refine` and `labels.refine` in the AI action CHECKs. Like the description actions, they need a profile bound in AI settings before they run.

The task reads its context in bounded SQL. It lists up to 150 members, each with its stored membership source (`manual`, `seed`, `ai`) and any derived membership (`tag` from a hybrid raw tag, `catalog` from a MusicBrainz label). It builds up to 200 candidates: library artists outside the entity that share raw tags or genres with its members or its linked raw tags. A shared genre counts less the more artists carry it. A scene also gets up to 200 scenes it may name as broader (never itself or a scene below it) and the labels its members share. The prompt holds this record as JSON and treats every name, tag and description as data. It is cut to 60,000 characters, dropping candidates before members.

The answer is validated before it becomes the proposal, and anything that fails is listed under `dropped` with the reason instead of failing the task:

- `members.remove` only holds stored `ai` or `seed` rows. A manual membership is never proposed for removal. A member that exists only through a tag or the catalog becomes a non-actionable `members.derived` finding, because this flow cannot remove it. `also_derived` warns that a removed artist will still appear through a tag or the catalog.
- `members.add` only holds artists from the candidate list the prompt showed. Any other id is dropped, so the model cannot invent artists or re-add members.
- `metadata.changes` covers `kind`, `place`, `country`, `first_year`, `last_year`, `genre_slug` (a genre taxonomy node), `broader` and `anchors` for a scene, and only `country` for a label. The model can never set a label's MusicBrainz MBID. Years must be past years, a city scene keeps a place, and `last_year` cannot precede `first_year`. `anchors` only adds labels; approving it never removes an anchor.
- `metadata.aliases` passes the same collision guard as manual aliases.
- An item that breaks its own shape (a reason that is only whitespace, a value of the wrong type, an overlong alias) is dropped as a `malformed item` and the rest of the answer is kept. An answer that is not an object, or whose lists are not lists, still fails the task.

The proposal (the task result) has this shape:

```json
{
  "entity": {"kind": "label", "slug": "blue-room", "name": "Blue Room", "entity_uid": "…"},
  "members": {
    "remove": [{"artist_id": 41, "name": "Noisia", "source": "seed", "reason": "Drum and bass, unlike the downtempo roster.", "confidence": "high", "also_derived": []}],
    "add": [{"artist_id": 77, "name": "Tricky", "reason": "Shares the roster's trip hop releases.", "confidence": "medium"}],
    "derived": [{"artist_id": 52, "name": "Pendulum", "via": ["catalog"], "reason": "Drum and bass act.", "confidence": "medium"}]
  },
  "metadata": {
    "changes": [{"field": "country", "current": null, "proposed": "GB", "reason": "Bristol label."}],
    "aliases": [{"alias": "Blue Room Released", "reason": "Name on early sleeves."}]
  },
  "summary": "One outlier and a missing country.",
  "dropped": [{"item": "add:999", "why": "not a listed candidate"}],
  "context": {"members": 38, "member_total": 38, "candidates": 200, "truncated": false},
  "model": "provider/model",
  "saved": false
}
```

`POST /api/{scenes|labels}/{slug}/refine/approve` applies a selection of the newest completed refinement of the entity:

```json
{"task_id": "…", "remove_artist_ids": [41], "add_artist_ids": [77], "metadata_fields": ["country"], "aliases": ["Blue Room Released"]}
```

| Route | Capability |
| --- | --- |
| `POST /api/{scenes\|labels}/{slug}/refine` | `library.metadata.write` |
| `POST …/refine/approve` with member ids | `library.metadata.write` |
| `POST …/refine/approve` with fields or aliases | `curation.genres.write` |

Each part's capability is checked before anything is read or written. A task about another entity or kind, or any selected item that is not in its proposal (including a derived finding), is a 422. A task that has not completed, or that a newer completed refinement supersedes, is a 409. Selected scene fields must also validate together; clearing a city's place without changing its kind is a 422. The approval re-checks the selection under the entity write lock and writes it in one transaction through the entity repository: removals delete only stored `ai`/`seed` rows, additions store `ai` rows with the proposal's model and reason as evidence and never replace a stored row, and membership edits reset the listeners' facet rollups like any other membership change. Items that are no longer valid, such as a member made manual, a field edited since the proposal or an alias taken in the meantime, are skipped with the reason. That is also why repeating an approval applies nothing:

```json
{"slug": "blue-room", "removed": [41], "added": [77], "metadata_applied": ["country"], "aliases_added": ["Blue Room Released"], "still_listed": [], "skipped": []}
```

Dedicated scene and label pages in Listen are phase 2.
