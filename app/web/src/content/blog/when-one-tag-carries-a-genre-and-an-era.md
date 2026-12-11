---
title: "When a tag carries more than a simple genre"
description: "When an artist tag says \"80s hardcore\", Crate can map it to a canonical genre and an era facet while preserving the original tag for review."
date: 2026-12-08
tags: [genres, facets, taxonomy, radio, AI]
sources:
  - app/crate/genre_taxonomy_proposals.py
  - app/crate/genre_facets.py
  - app/crate/genre_taxonomy.py
  - app/crate/artist_facet_inference.py
  - app/crate/api/artist_research.py
  - app/crate/worker_handlers/ai_proposals.py
  - app/crate/db/repositories/artist_facets.py
  - app/crate/db/queries/artist_facets.py
  - app/crate/db/schema_sections/artist_facet_assignments_v176.py
  - app/crate/db/queries/browse_artist_genres.py
  - app/crate/db/repositories/playlists_rule_engine_builder.py
  - app/crate/radio_engine.py
  - app/crate/db/repositories/playlists_rule_engine_config.py
  - app/crate/db/repositories/artist_facet_values.py
  - app/crate/db/queries/paths_endpoint_queries.py
  - app/crate/db/home_builder_mix_generation.py
  - app/tests/test_artist_facet_inference.py
  - app/tests/test_genre_taxonomy_proposals.py
  - docs/technical/ai-agents.md
draft: true
---

A tag such as `80s hardcore` answers two questions at once. It names a sound and places that sound in a decade. If we keep the whole string as a genre, `80s hardcore` and `hardcore punk` become competing names for the same music. If we remove the decade, we lose useful context.

Crate can map that tag to the canonical genre `hardcore punk` and the artist facet `era: 1980s`. The original tag stays on the artist. That gives the taxonomy a stable genre name while keeping the wording that supplied the evidence.

## Keep the tag that supplied the evidence

Genres describe a musical family. Facets describe other ways to group artists: the places and scenes they came from, the period when they were active, or a label whose roster shaped a sound. Artist facets that a curator approves directly use four dimensions: `origin`, `scene`, `era` and `label`. Taxonomy mappings for raw tags accept a wider set that also covers sound, mood, rhythm, vocals, instrumentation and language, but only the four artist dimensions reach an artist profile.

The genre catalogue keeps canonical names separate from their aliases. Its normalizer lowercases each alias, removes empty values and deduplicates the list:

```python source="app/crate/genre_taxonomy.py#L128-L142" commit="cb812597c53c6e44af3ff2f03bd75a4b28c74803" "aliases = tuple"
def _normalize_genre_definition(definition: GenreDefinition) -> GenreDefinition:
    slug = slugify_genre(definition.slug)
    name = (definition.name or definition.slug).strip().lower()
    description = (
        (_GENRE_DESCRIPTIONS.get(slug) or definition.description or "").strip().lower()
    )
    aliases = tuple(
        dict.fromkeys(
            normalized
            for normalized in (
                (alias or "").strip().lower() for alias in definition.aliases
            )
            if normalized
        )
    )
```

Hybrid tags enter the genre taxonomy as proposals. A curator can review the proposed genre and facets before accepting them. The taxonomy stores the original tag, its canonical genre and its facet mapping separately.

Crate resolves an artist's facets through a database view. It joins the artist's own raw tags and assigned genres with the approved hybrid mappings, and adds those facets to the ones a curator approved directly. A mapping applies only when the artist carries the original tag, and because the view runs at query time, an approved mapping takes effect without a backfill. Artists tagged `80s hardcore` receive `hardcore punk` and `era: 1980s`; a plain `hardcore punk` tag carries no decade. The source tag stays on the artist for later review.

![Crate maps the approved source tag 80s hardcore to the canonical genre hardcore punk and the era facet 1980s. It applies the mapping only when an artist has the original tag, and retains that tag on the artist profile.](/blog/when-one-tag-carries-a-genre-and-an-era/facet-mapping.svg)

Mappings cover recognized tag vocabulary. Artist history still needs facts such as origin, scene, label and active years. Admin has a separate action for proposing those values: Infer Facets.

## Ask for a proposal, then review it

Infer Facets sends a task for one artist. The request includes the artist's name, type, country, area, formation and end dates, MusicBrainz ID, canonical genres and current tags. The model returns a bounded set of facet candidates with a dimension, value, confidence and short rationale. It can abstain when the evidence is weak.

The prompt asks for lowercase values, standard decades such as `1980s` and specific, established scene names such as `east bay punk`. It defines origin as the artist's formative musical home rather than where the artist lives now. A label qualifies only when it is historically iconic and shaped the artist's sound, scene or generation; an ordinary distribution relationship does not. So `label` stays limited to imprints with a recognizable artistic roster.

The request runs as background work. Admin shows a review dialog after the task finishes, and a curator approves values before they enter the artist profile. Confidence and rationale make each proposal easier to judge, but neither proves it. Inference uses local catalogue facts and the model's learned knowledge, without citations to external sources.


## Use context in playlists and radio

Smart Playlist rules expose the available values for each facet dimension as selectors. A rule can match a scene or an era without asking someone to remember the exact spelling, and it still matches values that a curator merged into another spelling. In Listen, a facet value can also seed a radio station or serve as an endpoint for a music path, and Home can build a mix around a scene or era shared by the artists someone plays.

Radio uses facets as a ranking signal. It reads facets from seed artists, compares them with candidate artists and favors shared context. A seed from one scene can draw from that scene even when its artists have different genre lists. Facet affinity is one score among several: genre overlap, artist affinity and the audio profile still weigh in, because a scene can hold several sounds and a shared origin says little about tempo or timbre.

## What stays open

Infer Facets has no citations. The model works from local catalogue facts and what it learned in training, so a confident `origin` can still be wrong. Nothing reaches an artist until a curator approves it. An approved proposal keeps the name of the model that produced it, so a later review can tell inferred facets from ones entered by hand.

Hybrid mappings only cover the tag vocabulary the library already has. An artist whose tags never mention a decade gets no era from them, however well the taxonomy is curated, and direct inference has to fill that gap one reviewed artist at a time.
