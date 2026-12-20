# Listen genre, scene and label pages, Home and Explore rails, listening history

Status: phase 1 implemented on branch `feat/listen-facet-pages`; phase 2 (section 4)
implemented on branch `feat/listen-facet-map`; phase 3 (section 6) implemented on branch
`feat/listen-facet-listening`, stacked on phase 2 and not pushed. The visual reference is the standalone
mockup `tools/design-system-preview/review-1bf-facet-pages.html` (scene and label, desktop and mobile).
This continues "phase 2" of `2026-12-08-scene-label-entities-design.md`.

## 1. Understanding

Said by the owner (2026-12-10 and 2026-12-11):

- Build the Listen pages for genres, scenes and labels, put them into the Home and Explore rails, and
  cross them with the user's listening history.
- One PR per phase, starting from `main`.
- Home gets one mixed rail, not one rail per kind.
- The old `/explore?genre=slug` URL redirects now and is removed later.
- Scenes and labels use an admin cover when one exists, and a mosaic of artist photos otherwise.
- Mockup choices: on mobile, Share lives in the "more" menu; stat captions are short ("Heard",
  "Label"); the listening summary is one line, not a card.

Assumed, to confirm:

- The admin cover for scenes and labels does not exist on `main` today (section 5). The owner
  believed it did. Genres do have covers (`crate.genre_covers`).
- Listen pills for scenes and labels do not link today: `FacetPill` supports `href`, but only the
  admin fills it.

## 2. Non-goals

- No change to how entities are curated, seeded or enriched (that shipped in 3.8.4).
- No new recommendation model. "Near what you hear" uses the existing graph (scene tree, anchors).
- No per-user data in the public read API: the user's own numbers come from `/api/me/*` only.
- No removal of the old genre URL in this work (section 3.1).

## 3. Phase 1: pages with their own route

### 3.1 Routes

| Route           | Source                                       | Notes                               |
| --------------- | -------------------------------------------- | ----------------------------------- |
| `/genres/:slug` | `GET /api/catalog/genres/{slug}` (unchanged) | Same data as today.                 |
| `/scenes/:slug` | `GET /api/scenes/{slug}`                     | Members and top albums are inline.  |
| `/labels/:slug` | `GET /api/labels/{slug}`                     | Same shape, with `anchored_scenes`. |

`/explore?genre=slug` becomes `<Navigate replace>` to `/genres/slug`. Removal is a separate, later
change, after at least one release. Before removing it, check that the desktop app and Capacitor do
not store links in the old format. `?decade` and `?playlistCategory` stay as they are.

### 3.2 One page shape

A single `FacetPage` layout with three data adapters, so the three kinds cannot drift:

1. Hero (`PageHero` editorial). Generalise `GenreHeroView` into `FacetHeroView` with `eyebrow` and
   `subtitle` (place and years). Play (the members' tracks) and Radio (see 7.1); Share on desktop; on mobile Share moves into the menu.
2. Facet pills. Genre pills link to `/genres/:slug`; origin and "also known as" stay plain.
3. Context tiles: scenes show "Part of", "Inside" and "Label"; labels show "Scene"; genres keep
   their related genres. Reuse `GenreTileView` (`variant="related"`): the relation kicker, the name,
   the related entity's artist count when above zero, and a dimmed backdrop (see 3.3).
4. Members: artists (circle cards) and top albums.

Sparse data hides sections instead of leaving empty ones (no description, no tiles, no albums).

### 3.3 Artwork

1. Admin cover, when one exists.
2. Otherwise an adaptive mosaic of the top artists' photos (up to four), built on the client from
   member artist ids: one photo fills the area, two sit in two columns, three put one tall photo on
   the left beside two stacked on the right, and four make a 2 by 2 grid.
3. Otherwise no image.

Context tiles follow the same order, dimmed behind the text (`FacetBackdrop variant="tile"`): the
related entity's cover, else a mosaic of its top artists (`top_artist_ids`, up to four), else no
backdrop. Tile images load lazily, never at high priority, with 256 px artist photos.

### 3.4 Links into the new pages

- Artist pills: Listen builds the scene and label pills from the artist response's `scenes` and
  `labels` and links them to `/scenes/:slug` and `/labels/:slug`; genres link to `/genres/:slug`.
  No backend change.
- Search results: Listen queries `/api/scenes?q=&reviewed=true` and `/api/labels?q=&reviewed=true`,
  so only reviewed entities come back, and the client also drops entities with 0 artists before it
  adds result rows. The
  `fields=entities` option of the search endpoint only works for local scope, not for the network
  stream, so the pages do not rely on it.
- Explore: a "Scenes" and a "Labels" section under the genre grid (phase 2).

### 3.5 Backend

No schema change. Confirm that `GET /api/scenes/{slug}` honours the `library.view` permission used by
Listen and is cacheable (scope `scene:<slug>`). The genre detail has no server cache today; leave it.

Confirmed during implementation: `library.view` is in the default `user` role, and Play and Radio use
the existing `facet` radio seed (`facet` with `scene:<slug>` or `label:<slug>`), because
`artist_facet_assignments` is a view that already includes scenes and labels; a test pins those seeds
(`app/tests/test_entity_radio_seeds.py`).

The same PR enriches the related entities of the scene and label detail responses
(`EntityRelatedOut` on `broader`, `narrower`, `anchors` and `anchored_scenes`) with `artist_count`,
`cover_url` and `top_artist_ids` (up to four), so the context tiles show a count and a backdrop.
Still no schema change (`app/tests/test_entity_related_enrichment.py`).

### 3.6 Tests and showcase

- Vitest: route table, redirect, the three adapters, sparse data, mosaic fallback order.
- Storybook review story (`Reviews/1BF/Facet pages`) and the standalone `review-1bf-facet-pages.html`
  page share the `FacetPageReview` scene; `design-system:showcase:check` passes unchanged. The facet
  components are Listen-local, so, as with the 1BC precedent, they need no catalogue entry or hash.
- i18n: all new strings in the seven catalogs, with plural forms.

## 4. Phase 2: Home and Explore rails (implemented)

### 4.1 Home: "Your map"

One rail, "Your map", with a chip per kind (All, Genres, Scenes, Labels; a kind with no tile has no
chip, and a single kind shows no chip row). It sits in the per-user `home:discovery` snapshot as a
`facet_map` key, so it refreshes on the same projector events as the rest of Home. The rail shows
twelve tiles on All and every tile of a kind on that chip; "View all" opens the section detail.

Registration path (there is no registry; four places): the payload builder
(`build_home_discovery_payload`), the cold payload, the response schema (`HomeDiscoveryResponse`) and
Listen's `HomeSectionId` plus a component (`HomeFacetMap`). The section detail is
`/api/me/home/sections/facet-map`; the detail view requests `limit=42` and the server caps this
section at 24.

Source, while the per-user rollups do not exist (phase 3): the user's top 40 interest artists,
weighted by their plays in the last 90 days, give the scenes and labels (the weight of an entity is the
sum over its artists of `max(plays, 1)`, so a followed artist never played still counts once);
the genres come from the user's `mix_seed_genres`. The server returns up to 8 tiles per kind,
interleaved genre, scene, label by rank (a round robin), and the All chip shows the first twelve.
Genre tiles that resolve to a canonical genre slug open the genre page locally.

### 4.2 Explore

Two sections after the genre rooms, Scenes and Labels, as room tiles. Only reviewed entities with at
least 3 artists appear, the top 8 per kind by artist count, and a section with no entity renders nothing
(no heading). They arrive as `scenes` and `labels` in the Explore bundle (`/api/browse/explore-page`)
and use the same tile as the facet pages and the Home rail (`FacetTile`).

### 4.3 Facet mixes

`_facet_mix_seeds` weights the user's 40 top artists by their plays in the last 90 days and keeps the
same limit (3). The link from the rail to a facet mix is deferred: facet mixes appear among the
generic mixes and Listen has no type for them, so a tile opens its page, not a mix.

### 4.4 Review and known limits

The review scenes are `Reviews/1BC/Explore and browse` (Scene and label rooms group) and
`Reviews/1BB/Home and Library` (Your map group), on both hosts; their specs run at 375 and 1200 px.
Review hosts do not resolve Listen's `@/` alias, so the scenes mirror `FacetTile`, `FacetRooms` and
`FacetMapSection` with the real views (`GenreTileView`, `FacetBackdropView`) and fixture photos.

- A genre tile that resolves through the local fallback to a canonical genre slug opens only the
  strongest raw genre of that canonical group, not the whole group.
- A genre tile may carry 0 artists (the count line is then hidden).
- `EXPLAIN ANALYZE` of the facet-map and explore tile queries on the production-size dataset is
  pending.
- Phase 3 swapped the Home source for `user_scene_stats` and `user_label_stats` (section 6.1) and
  added the near scenes of section 6.3.

## 5. Admin cover for scenes and labels (resolved)

Admin covers for scenes and labels shipped in PR #513: a cover per scene and label, managed from the
admin entity editor, and `cover_url` in the read API. The pages read `cover_url` and fall back to the
artist mosaic when it is absent or fails to load.

## 6. Phase 3: crossing with listening history (implemented)

### 6.1 Data

`user_genre_stats` was already precomputed per user (windows 7d, 30d, 90d, 365d, all time). Phase 3
adds the same for scenes and labels: `user_scene_stats` and `user_label_stats`, with the same windows
and metric columns as `user_genre_stats`, plus `artist_count` (distinct heard member artists).

- Primary key `(user_id, stat_window, scene_id | label_id)`, keyed by the entity id so renames and
  merges leave no stale rows. `ON DELETE CASCADE` to `users` (account erasure) and to the entity
  table (a deleted or merged scene or label loses its rows).
- Built by the same projection job (`user_listening_projections.py`), in the full rebuild and the
  incremental refresh alike, from the user's just-rebuilt `user_artist_stats`. The artist name stays
  the bridge to `library_artists`, as in the existing rollups; there is no second bridge.
- Membership comes from the assignment views (stored rows, tag-derived and catalog), not only from
  `artist_scenes` and `artist_labels`, so the numbers agree with the page's artist count. It is read
  once per kind per refresh, not once per window.
- Genres get no rollup: `user_genre_stats` is keyed by raw tag strings, not canonical slugs, so the
  genre summary is computed per request (section 6.2).
- Backfill: `user_listening_projection_state.facet_stats_version` (default 0) records the rollup
  version a user was built at. A refresh sets it to `FACET_STATS_VERSION`. The 5-minute sweep
  `refresh_dirty_listening_stats` also queues up to 25 users per run whose marker is below the
  constant, skipping users whose refresh task is active and trying the least recently attempted
  first. Until a user has rollup rows, Home falls back to the phase 2 weighting.

Rebuild cost and the table layout are in `docs/technical/listening-stats-projections.md`.

### 6.2 Page: one line

Below the pills, one quiet metadata line: "Your listening", then "12 plays and 3 of 20 artists heard
in the last 90 days", then "10 new to you", and a small heard-over-total bar. Plays and heard artists
are the 90-day window; "new to you" is all time (never heard), so it is a separate clause. The line is
absent when the user has no plays and no heard artists in the facet, and for signed-out and offline
sessions.

The artist list gets All, Heard and New to you, in the artists section header, with the visible note
"Filters: all time". The control needs plays in the facet, and New to you needs at least one artist
never heard. All keeps using the members already loaded; Heard and New read the server, because the
pages load only 50 members.

- `GET /api/me/facets/{kind}/{slug}/summary`: `kind, slug, window ("90d"), plays, heard_artists,
total_artists, new_artists, last_played_at`. `heard + new <= total` always holds.
- `GET /api/me/facets/{kind}/{slug}/artists?filter=heard|new&limit=50`: the page's own artist shape
  (entity members for scenes and labels, the genre page's artist rows for genres).
- `kind` is `genre`, `scene` or `label`. Both routes are per user, need `library.view`, are never
  cached publicly, and map to the `history` cache scope on the client.
- Scenes and labels read the rollups. Genres join the genre's members with `user_artist_stats` per
  request.

### 6.3 Home rail content

Top facets by plays over 90 days from the rollups (reviewed entities only), then "near what you
play": scenes adjacent to the heard ones through `broader`, `narrower`, siblings and shared
`scene_labels` anchors, minus the heard scenes, ranked by artists shared with the heard scenes.
Near tiles carry `reason: "near"` and a "Near what you play" kicker; heard tiles carry
`reason: "heard"`. No play counts or shared-artist numbers reach a tile.

### 6.4 Privacy

Per-user numbers never enter public or federated payloads. The rollups follow account erasure by FK
cascade, the same as the other `user_*_stats` tables; no table list needs updating. The summary and
artist routes require a session and read only the signed-in user's rows.

### 6.5 Decisions and implemented deviations

Decisions taken for phase 3:

1. Rollups are keyed by entity id, with the `user_genre_stats` columns plus `artist_count`.
2. Membership is the assignment views, so numbers match the page.
3. Genres have no rollup; the summary is computed per request.
4. The line shows 90 days; "new to you" is all time; the rollups keep all seven windows.
5. The Heard and New filters are server-side routes that return the page's artist shape.
6. Backfill through a versioned marker on the projection state plus the existing sweep.
7. Near scenes only, through `broader`, `narrower` and `scene_labels`, ranked by shared artists.
8. The facet mix link stays deferred. The rollup migration is `190`: it was drafted as `185` and
   renumbered when the stack merged `main` (federation took 184-188, entity covers took 189).

Deviations from the first draft of this section:

- `reason` is Home-only. `FacetMapTileResponse` extends `EntityTileResponse` with `reason`
  (`heard` or `near`) and is used only by `HomeDiscoveryResponse.facet_map`, so Explore tiles, which
  are cached across users, carry no `reason`.
- A near scene must share at least one artist with a heard scene; candidates that share none are not
  returned.
- The genre summary and the filtered genre lists use the local membership (the genre page's artist
  room, membership score at least 0.70) in every catalog mode. In the global catalog mode the genre
  page counts differently, so the line's "X of Y" can differ from the hero there.
- The line's copy was split so no all-time count sits under the 90-day phrase, and the filter shows
  the note "Filters: all time".
- The backfill marker is a column on `user_listening_projection_state` (added idempotently by
  migration `190`'s section), not a separate table.

Known limits:

- Membership edits (assign, unassign, merge, tag classification, catalog sync) do not mark users for
  a refresh. The rollups catch up at that user's next refresh; the summary clamps `heard` and `new`
  to the live total, and the artist lists are live.
- A user with plays but no projection state row is not swept: the first play refresh or dashboard
  open builds it at the current version. Until then Home falls back to the phase 2 weighting and
  shows no near scenes.
- A genre's line counts can differ from the hero in taxonomy-merged genres (inherited members are
  dropped by the page but are not in the summary's room).
- Filtered lists are capped at 50, like the members page.
- The 90d rollup rows are rebuilt only when the user plays, so the readers treat a row whose latest
  play is older than 90 days as empty; a row with some plays aged out stays until the next refresh.
- The near read adds up to three assignment-view reads for scenes when near applies, all in the
  snapshot builder. `EXPLAIN ANALYZE` of the tag branch and `entity_tiles` on production-size data
  is still pending.

### 6.6 Review

The review scenes are `Reviews/1BF/Facet pages` (Listening group: Played, All heard and No plays;
the line is the real `FacetListeningLine`, the filter is mirrored) and `Reviews/1BB/Home and
Library` (a near tile with its kicker), on both hosts at 375 and 1200 px. The Listen visual fixtures
mock the summary with no plays and add `reason: "heard"` to the Home tiles, so the committed baselines
stay valid; they are refreshed only by the `update-listen-visual` CI job.

## 7. Decisions (owner, 2026-12-10 and 2026-12-11)

1. One PR per phase, from `main`.
2. One mixed Home rail.
3. Redirect the old genre URL now; remove it later.
4. Cover: admin cover if present, else the artist mosaic.
5. Mobile Share goes to the menu; short captions; listening summary on one line.

## 7.1 Implemented deviations from the approved mockup

- Two primary actions on scene and label pages (amended 2026-12-19): "Play" queues the page's own
  artists, and "Radio" (neutral tone, as the genre hero's second action) starts the facet radio.
  Play used to start the radio, which pulled in tracks by artists that are not members (a drum and
  bass act on a label page); the radio stays one tap away for listeners who want the neighbourhood.
  `GET /api/{scenes,labels}/{slug}/tracks` returns the Play queue: the members listed on the page,
  up to 5 tracks per artist and 100 in total, interleaved so every artist's best track comes first.
  Track membership is per artist, so a member's tracks released on other labels are included.
- The hero meta shows only the artist count.
- The genre page hero carries a "Genre" eyebrow, like the scene and label eyebrows.
- The listening line and the Heard filter came with phase 3 (section 6) and are not in the phase 1 review.
- The mosaic adapts to the number of artists (up to four) instead of leaving empty quadrants: one photo fills the area, two sit side by side, three put one tall photo beside two stacked, and four make a 2 by 2 grid.
- Search lists reviewed scenes and labels only (`reviewed=true`), and still leaves out entities with no artists.

Known limits:

- The page loads up to 50 members (`limit=50`), so a large label shows "N artists" in the hero but
  lists 50 (12 on phones), and Top albums are built from those 50.
- Context and search tiles are buttons, so there is no open in new tab, like the genre page.
- A context tile's cover is the API's pre-sized 640 px URL (`entity_cover_public_url`); a smaller
  tile size is a small follow-up (a client helper or a size parameter on the related cover).
- Mosaic cells for artists without a photo stay empty: `top_artist_ids` and the hero's member ids
  ignore whether an artist has a photo; follow-up: prefer artists with a photo or re-layout when a
  photo 404s (needs a ruling).

## 8. Risks

- Mosaic needs member artist photos; a scene whose artists have none shows the empty mosaic cells described in 7.1 (a known limit, with a follow-up) rather than a placeholder image.
- `user_*_stats` rebuild cost grew with two more rollups. Measured on the 100K-event bench with
  scenes and labels seeded: full rebuild about 2.35 s before and 2.40 s after (+5 statements, about
  +40 ms), incremental refresh about 593 ms before and 572 ms after (within noise). Production-size
  `EXPLAIN ANALYZE` of the membership read is still pending.
- The artist-name bridge breaks on renamed artists; it is the existing behaviour of every rollup.
- Membership edits do not mark users for a refresh (section 6.5).
