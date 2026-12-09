---
title: Scenes and labels
summary: Local scene and label entities, seed import, artist membership and enrichment.
section: architecture
audience: [operator, developer]
status: canonical
order: 91
verified: 2026-12-08
sources: [app/crate/db/schema_sections/entities_v183.py, app/crate/api/entities.py, app/crate/entities_seed.py, app/crate/worker_handlers/entities.py, app/crate/artist_facet_inference.py]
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

Inference exposes unsupported values with a reason. A draft for an entity outside the vocabulary needs explicit review by someone with both curation and metadata capabilities. Descriptions can be edited before saving. Saving the unchanged draft preserves the model attribution.

The `entities.ai_apply_mode` setting governs new-artist enrichment. `review` is the default and exposes pending suggestions on the artist page. `auto` applies matches in the existing vocabulary. `off` disables the new-artist hook. The **Run artist enrichment** action in the Scenes tab queues a bounded sweep for artists without scene or label memberships. Enrichment uses the configured daily AI budget.

Dedicated scene and label pages in Listen are phase 2.
