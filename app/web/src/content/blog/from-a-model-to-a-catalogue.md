---
title: "From a small model to a precomputed music catalogue"
description: "Crate Brain set out to train a small model that profiles artists. Building its training data showed that a catalogue merged from open dumps, with a source for every facet, fits the job better."
date: 2026-12-22
tags: [AI, audio analysis, genres, datasets]
sources:
  - app/crate/db/schema_sections/library_catalog.py
  - app/crate/db/jobs/artist_bliss_centroids.py
  - app/crate/db/jobs/bliss_storage.py
  - app/crate/bliss.py
  - app/crate/audio_analysis.py
  - app/crate/audio_fingerprint.py
  - app/crate/artist_facet_inference.py
  - docs/technical/06-audio-analysis-similarity-and-discovery.md
draft: true
---

Infer Facets asks a general-purpose model about one artist at a time. It sends the catalogue facts Crate has, gets back a few candidate facets and waits for a curator. That covers a scene or an era for the artists someone takes the time to review. It does not give Crate a full profile for every artist: where they came from, when they were active, which genres, scenes and labels describe them, and how their records sound.

Crate Brain is a separate project with that target. It started as a plan to fine-tune a small language model, Qwen 2.5 3B with QLoRA, that would answer one JSON profile per artist. Building the training data changed the plan. The project now aims at a precomputed catalogue: open music dumps and Crate's own audio analysis merged ahead of time, stored in a read-only database and served by an HTTP API in milliseconds, on a CPU. The design is still under review and none of the catalogue exists yet. This post covers what the dataset work found and why it led there.

## The profile Crate wants

Both plans share one output contract, a strict Pydantic model. It forbids undeclared fields and rejects loose types, so a profile either matches the shape exactly or fails validation. Anything without evidence is `null` or an empty list.

| JSON field | Type |
| --- | --- |
| `artist` | `string` |
| `origin.city`, `origin.country` | `string \| null` |
| `era.active_decades` | `string[]` |
| `era.peak_era` | `string \| null` |
| `genres`, `scene`, `labels` | `string[]` |
| `language` | `string \| null` |
| `mood` | `string[]` |
| `rhythm.tempo_profile` | `string \| null` |
| `rhythm.feel` | `string[]` |
| `sonic_traits` | `string[]` |
| `sonic_peers` | `string[]`, up to five Bliss neighbours |

## Building the training data

The acoustic half comes from Crate. Crate Brain reads a restored copy of the Crate database: artists with their country, area, formation dates and tags, albums with their MusicBrainz and Discogs identifiers, and the analysis columns on every track, such as BPM, key, energy, danceability, mood and dynamic range. Each analysed track also has a 20-number Bliss vector, and Crate keeps an average of those vectors per artist:

```python source="app/crate/db/jobs/artist_bliss_centroids.py#L9-L36" commit="c7821d08953957e0f9d8b8147cf60c8154cdd81c" "AVG(u.val::DOUBLE PRECISION)"
WITH track_vectors AS (
    SELECT
        ar.id AS artist_id,
        ar.name AS artist_name,
        t.id AS track_id,
        t.bliss_vector
    FROM library_artists ar
    JOIN library_albums a ON LOWER(a.artist) = LOWER(ar.name)
    JOIN library_tracks t ON t.album_id = a.id
    WHERE t.bliss_vector IS NOT NULL
      AND array_length(t.bliss_vector, 1) = 20
      {artist_filter}
),
track_counts AS (
    SELECT artist_id, COUNT(DISTINCT track_id)::INTEGER AS track_count
    FROM track_vectors
    GROUP BY artist_id
),
averaged AS (
    SELECT
        tv.artist_id,
        tv.artist_name,
        u.idx,
        AVG(u.val::DOUBLE PRECISION) AS avg_val
    FROM track_vectors tv
    CROSS JOIN UNNEST(tv.bliss_vector) WITH ORDINALITY AS u(val, idx)
    GROUP BY tv.artist_id, tv.artist_name, u.idx
)
```

Crate Brain compares those centroids by cosine similarity and keeps the five nearest artists as `sonic_peers`. Before aggregating the other audio features, it deduplicates tracks by MusicBrainz recording ID, then by Chromaprint fingerprint, then by local ID, so a song that appears on an album and a compilation counts once. Fixed thresholds turn the statistics into words: a median energy of 0.7 or more becomes "High energy", and a BPM interquartile range of 25 or more becomes "Variable tempo".

The cultural half needs sources outside the library: the public MusicBrainz, Discogs and Wikidata dumps and a Last.fm tag dataset. The compressed Wikidata dump alone is about 104 GB. The importers stream every archive. MusicBrainz members come out of the `.tar.xz` line by line, Discogs XML is parsed one element at a time and cleared once written, and Wikidata is read in two passes that keep only entities with a MusicBrainz identifier.

The first artist dataset paired each profile with a prompt. Rules filled the profile: the country from an ISO code, active decades from formation and end dates, genres and scenes from fixed lists, and the audio fields from the aggregates. The 2 December snapshot held 1,069 artists, split into 1,010 training and 59 validation examples. This is the first training example:

```json example="true"
{
  "artist": "Can",
  "origin": { "city": null, "country": "Germany" },
  "era": {
    "active_decades": ["1960s", "1970s", "1980s", "1990s"],
    "peak_era": null
  },
  "genres": ["rock", "progressive rock"],
  "scene": ["krautrock"],
  "labels": [],
  "language": null,
  "mood": ["melancholic", "energetic", "upbeat", "relaxed"],
  "rhythm": {
    "tempo_profile": "Fast (125-150 BPM)",
    "feel": ["High dynamic range", "Variable tempo"]
  },
  "sonic_traits": ["High dynamic range", "experimental", "psychedelic"],
  "sonic_peers": [
    "The Future Sound Of London",
    "Zu",
    "Za!",
    "Squarepusher",
    "OOIOO"
  ]
}
```

The decades, the krautrock scene and the audio neighbours are usable. The four moods contradict each other, because they are the most frequent mood labels across every analysed Can track. Of the 1,010 training examples, none had a label or a city and only 20 had a scene.

## Why a model was the wrong tool

The user prompt in each example was `Profile the artist: <name>`. A model trained on those pairs would have to store every profile in its weights and recall it from the name alone. It never sees the dates, tags or measurements the answer came from, so it cannot learn to weigh them.

That design has three costs for Crate. A model that memorizes artists tends to fill gaps with plausible facts, so a wrong `origin` would look as confident as a right one. A 3B model answering on a CPU is slow next to a database lookup. Every new dump or corrected tag would mean another training run. Research on language models points the same way. Gekhman et al. ([2024](https://arxiv.org/abs/2405.05904)) found that fine-tuning on facts a model did not already know raises its tendency to hallucinate, and Mallen et al. ([2022](https://arxiv.org/abs/2212.10511)) found that retrieval beats a model's own memory for less popular entities.

The dumps also hold more than the dataset used. On 3 December we counted, over 3,054,843 MusicBrainz artists, how many have any genre or tag:

| Sources | Artists with genres or tags |
| --- | ---: |
| MusicBrainz artist tags | 274,886 |
| plus release-group tags | 621,667 |
| plus Discogs master styles | 757,475 |

These counts use raw tags, and some of them are not genres. They still show that the evidence for hundreds of thousands of artists already exists in open data. A lookup can return it with its source, and it can answer `null` when there is nothing.

## Joining the sources by identity

The catalogue keys every artist by MusicBrainz ID. Every MusicBrainz artist enters, with or without facets, so a name can always be resolved. Discogs joins through the links MusicBrainz keeps to `discogs.com/artist/<id>`, and Wikidata through its MusicBrainz property, P434. A normalized name is the last resort, accepted only when one candidate matches, and that join is marked low confidence. Belonging to Crate's library raises an artist's priority, and it never filters who gets imported.

The join direction for Discogs came from a measurement. The first importer looked for MusicBrainz URLs inside Discogs artists and found them in 2,641 of 10,327,729. In the other direction, 1,288,024 MusicBrainz artists link to Discogs, so the importer has to start from MusicBrainz.

## A rule and a source for every facet

Each facet gets a fixed rule. Genres are a weighted vote: MusicBrainz artist tags count 1.0, release-group tags and Discogs master styles 0.8, Wikidata 0.6 and Last.fm 0.4, and the profile keeps at most five genres that score 0.15 or more. Active decades come from the years of original release groups. For a solo artist, MusicBrainz dates are birth and death, so they are not used for activity. The peak era is the decade with the most studio albums, with a minimum of three. Labels are the five that appear on the most distinct official release groups. `sonic_peers` comes only from Bliss neighbours in Crate's library, so an artist outside it gets an empty list. The weights and thresholds are starting values, to be calibrated against a set of 100 artists checked by hand.

Provenance travels beside the profile, so the contract stays the same. A response looks like this:

```json example="true"
{
  "status": "found",
  "profile": {
    "artist": "Example Band",
    "origin": { "city": null, "country": "Spain" },
    "era": { "active_decades": ["1990s"], "peak_era": null },
    "genres": ["post rock"],
    "scene": [],
    "labels": [],
    "language": null,
    "mood": [],
    "rhythm": { "tempo_profile": null, "feel": [] },
    "sonic_traits": [],
    "sonic_peers": []
  },
  "meta": {
    "id": "00000000-0000-0000-0000-000000000000",
    "catalog_version": "2026-12-03",
    "local_priority": false,
    "facets": { "genres": { "sources": ["musicbrainz"], "confidence": "high" } }
  },
  "alternatives": []
}
```

## Serving it

The merge runs in DuckDB over Parquet files, one set per source and snapshot. The result is published as a read-only SQLite file: the service only answers point lookups and concurrent reads, and SQLite's FTS5 handles name search. A new catalogue is built in a temporary file, validated against the schema, expected counts and known control cases, and swapped in with an atomic rename while the previous version is kept.

The API looks up an artist by MusicBrainz ID or resolves a name through exact names, aliases and then full-text search. When several artists share an exact name, the service picks the first only if it has at least ten times as many release groups as the second, and otherwise answers `ambiguous` with the candidates, their countries and dates. An approximate match is never returned as found. Artists the catalogue does not know return 404 and are logged as uncovered queries.

One endpoint brings back the problem from the [previous post](/blog/when-one-tag-carries-a-genre-and-an-era): `GET /v1/tags/normalize?q=80s hardcore` should return the canonical genre `hardcore punk` and the era `1980s`, the same split Crate's reviewed taxonomy makes for hybrid tags.

Bulk loading had to change too. In a test of 20,000 rows into an empty DuckDB table with a primary key, `executemany` wrote 288 rows per second and an Arrow batch wrote 46,903. That test does not measure the whole pipeline, but it rules out row-by-row inserts for dumps with millions of records.

## Where models still fit

Models stay offline. Crate Brain's tag vocabulary has 75,803 distinct tags, and its fixed normalizer maps about one in seven of them, fully or in part. A later phase would ask a frontier model once to classify the whole vocabulary into genre, scene, era, mood, sonic trait or noise, and store the result as a versioned table that a person can review. A model never invents a facet while answering a request. The log of uncovered queries will show whether a model fallback is worth adding at all.

## What is still open

Every success target in the design is a proposal: at least 700,000 artists with a canonical genre, every library artist with a MusicBrainz ID resolved, and a p95 lookup under 50 ms on a CPU. None of them has been measured, because the catalogue does not exist yet. The first implementation plan covers version control, tests, bulk writes, the phase one sources, the corrected Discogs join, the catalogue and the API.

The licences of MusicBrainz, Discogs, Wikidata, Last.fm and AcousticBrainz data have not been reviewed for redistributing a derived catalogue, so nothing derived from them will be published until they are. The Wikidata import has not been verified, and decompressing about 100 GB of bz2 in Python will be slow. AcousticBrainz could fill audio features for artists outside the library, but it was discontinued and its last dumps are from 2022, computed with a different analysis than Crate's.
