# Listening stats projections

How Listen Stats turns `user_play_events` into the dashboard, the signal tape, the live "today"
counter and the Crate Digging story, and which rules keep it cheap on hot paths.

## Source of truth

`user_play_events` stays the source of truth. Every derived table can be rebuilt from it. The
semantics are pinned under `metrics_version: "listening-v1"`: `play_count` counts accepted events,
minutes come from `played_seconds`, and completions and skips are separate metrics.

## Periods and timezone

- `users.timezone` (migration `104`) stores an IANA zone. Listen auto-detects it from the
  browser or device (`TimezoneAutodetect`) and only writes it when the user has none; the account
  settings field lets the user change it. Invalid zones are rejected by the profile schema.
- Every day boundary uses the user's local day. Users without a timezone fall back to UTC.
- `crate/db/queries/user_stats_periods.py` resolves a window into a `StatsPeriod` (local start
  and end day, previous comparable period, local today). Supported windows: `7d`, `30d`, `90d`,
  `365d`, `all_time`, `year:YYYY` (calendar year, provisional while it is the current year) and
  `month=YYYY-MM`. `normalize_user_stats_window` maps unknown values to `30d`.
- Changing the timezone schedules `refresh_user_listening_stats`; the projection state stores the
  zone it was built with, and a mismatch forces a full rebuild.

## Projection tables (migration `105`)

| Table                                   | Grain                                | Notes                                                       |
| --------------------------------------- | ------------------------------------ | ----------------------------------------------------------- |
| `user_listening_dirty_days`             | user, local day                      | Marked inside the `record_play_event` transaction           |
| `user_track_daily`                      | user, day, entity key, artist, album | Plays, completions, skips, minutes, genre                   |
| `user_daily_listening`                  | user, day                            | Existing table, now rebuilt per dirty day                   |
| `user_hourly_listening`                 | user, day, hour                      | Feeds the weekday x hour heatmap                            |
| `user_entity_firsts`                    | user, entity kind, entity key        | First day an artist, album or track was played              |
| `user_listening_sessions`               | user, session start                  | Gaps-and-islands with a 30 minute gap                       |
| `user_listening_projection_state`       | user                                 | Timezone, `built_at`, `refreshed_at`, `facet_stats_version` |
| `user_{track,artist,album,genre}_stats` | user, `stat_window`                  | Rebuilt from `user_track_daily`, including `year:YYYY`      |
| `user_scene_stats`, `user_label_stats`  | user, `stat_window`, scene or label  | Migration `190`; see Facet rollups below                    |

`crate/db/jobs/user_listening_projections.py` owns the writes:

- `refresh_user_listening_projections` drains dirty days, recomputes only those days in the daily
  tables, updates firsts and sessions for the touched keys and rebuilds the window stats.
- `rebuild_user_listening_projections` recomputes everything. It is the reference result: a test
  asserts that the incremental path produces the same rows.
- The worker task `refresh_user_listening_stats` (debounced 300 s after a play) runs the
  incremental path through `user_library_aggregate_runner`.

Rule: anything that writes `user_play_events` must call `mark_listening_day_dirty` in the same
transaction, or the projections drift until the next full rebuild.

## Instance rollups (migration `135`)

`instance_track_daily` is `user_track_daily` summed across users per user-local day, with
`listener_count`; `instance_entity_firsts` keeps the first day anyone played an artist, album or
track. `crate/db/jobs/instance_listening_rollups.py` owns the writes:

- The runner enqueues them in the refresh transaction: an incremental refresh queues
  `rebuild_instance_listening_days` (dedup `instance-listening-days:<sha1 of the days>`); a full
  user rebuild queues `backfill_instance_listening_rollups` (dedup `instance-listening-backfill`).
  Batch rebuilds of several users queue one backfill after the loop, and a hard user delete
  queues it in the delete transaction.
- A day task rebuilds those days and refreshes firsts for its keys plus every key on those days,
  so a task shared by several listeners stays complete. It releases its dedup key before reading,
  so a refresh that commits while it runs enqueues a new task instead of being swallowed.
- API startup queues the backfill while `instance_listening_rollups_incomplete`
  (`crate/db/queries/instance_listening_status.py`, a read-only probe) is true: listening exists
  but the rollups miss its earliest day.

## Facet rollups (migration `190`)

`user_scene_stats` and `user_label_stats` give Listen's scene, label and Home pages the user's
listening per facet without joining on a request. Each has the `user_genre_stats` metric columns
(`play_count`, `complete_play_count`, `minutes_listened`, `first_played_at`, `last_played_at`) plus
`artist_count` (distinct heard member artists). The primary key is
`(user_id, stat_window, scene_id | label_id)`, the index is `(user_id, stat_window, play_count DESC)`,
and both foreign keys cascade: deleting a user (erasure) or an entity removes its rows. Keying by
the entity id means renames and merges leave nothing stale.

`_rebuild_facet_stats` runs at the end of `_rebuild_window_stats`, after every window's
`user_artist_stats` (including `all_time`) is rebuilt, so the full rebuild and the incremental
refresh share it. Rules:

- One membership read per kind per refresh. The assignment views (`artist_scene_assignments`,
  `artist_label_assignments`: stored rows, tag-derived and catalog branches) cannot use an index on
  the entity id, so a `MATERIALIZED` CTE reads them once with `artist_id = ANY(:ids)` and the
  result is joined to all windows. The CTE takes distinct (artist, entity) pairs, so an artist
  reached through several branches counts once. Reading per window would repeat the view read 7
  times per kind.
- The artist name is the bridge from `user_artist_stats` to `library_artists`, as for every rollup.
  Plays of artists missing from the library drop out.
- Each refresh deletes and reinserts the user's rows, so `year:` windows that no longer exist leave
  no rows. No temp table is used, because a batch rebuild of several users runs in one transaction.
- An artist in several scenes counts once per scene; the sum over scenes exceeds total plays.

Backfill marker: `user_listening_projection_state.facet_stats_version` (default 0, added by the
migration section where the state table exists) records the version a user was built at.
`_save_state` writes `FACET_STATS_VERSION` in both rebuild and incremental refresh, and
`user_listening_projections_pending` is true while the marker is below it, so a dashboard open also
heals. The 5-minute sweep (`schedule_dirty_listening_refreshes`) unions the users with dirty days
and a batch of up to `FACET_BACKFILL_PER_SWEEP` (25) users whose marker is below the constant. The
batch skips users whose `refresh_user_listening_stats` task is pending, running, delegated or
completing (matched on the task params, because the handler releases the dedup key on start) and
orders by latest refresh attempt, then oldest refresh, then id, so a refresh that keeps failing does
not hold the front of every batch. Bump `FACET_STATS_VERSION` to rebuild every user again.

Rolling windows expire on read: the 90d rows change only when the user plays, so a user who
stopped would keep a frozen "last 90 days". The summary readers and Home's `read_heard_entities`
treat a 90d row whose `last_played_at` is older than 90 days as empty (Home then falls back to the
phase 2 ranking, as with no rows). `all_time` is never expired. A row with plays left inside the
window but some already aged out is still shown until the next refresh.

Reads: `crate/db/queries/user_facet_summary.py` serves `GET /api/me/facets/{kind}/{slug}/summary`
and `/artists`; scenes and labels read the rollups, genres join the genre's members with
`user_artist_stats`. Home's facet map (`crate/db/home_facet_map.py`) ranks from the 90d rollup rows
and falls back to the phase 2 weighting for a kind without rows.

Known limitations:

- Membership edits (assign, unassign, merge, tag classification, catalog sync) do not mark users
  dirty. The rollups catch up at the user's next refresh, which never comes for a user who stopped
  playing. Entity deletion is safe through the FK cascade.
- A user with plays but no state row is not swept; the first play refresh or dashboard open builds
  it at the current version.
- Genre line counts use the genre page's artist room and can differ from the hero in merged genres.

Cost, measured with `CRATE_STATS_BENCH=1` on 100K events with scenes and labels seeded (3 runs per
side): full rebuild about 2353 ms and 81 queries before, 2396 ms and 86 after; one-day incremental
refresh about 593 ms and 85 queries before, 572 ms and 90 after. The rollups add 5 statements per
refresh (one id read, a delete and an insert per kind); the incremental difference is within noise.
The bench library is six artists, so the production-size `EXPLAIN ANALYZE` of the tag branch is still
pending.

## Dashboard contract v2

`GET /api/me/stats/dashboard` serves the persisted `stats:dashboard` snapshot (stale-first, cold
payload with `provisional: true` when nothing is built yet). The worker prewarms `30d`, `90d`,
`year:{current}` and `all_time`. The Go read plane serves the same snapshot and accepts
`window=year:YYYY`.

The v2 fields are additive to the v1 payload and pinned by
`app/tests/fixtures/stats_dashboard_contract.json`:

- `timezone`, `provisional`, `computed_until`, `metrics_version`
- `tape`: `granularity` (`day` up to 400 days, `week` above), zero-filled `points`, `mood`
  (energy/valence per bucket), `peaks` and per-month `months`
- `highlights`: distinct `artist_count`, longest and current streak, new artists, longest
  session and the obsession day
- `artist_of_period`: plays, minutes, active days, top album and, when the artist has at least
  five listeners on the instance, `listener_top_percent`
- `heatmap` (7 x 24 cells, peak, night share), `music_age` (median year, decades, oldest album)
  and `genre_trend` (share and delta against the previous period)

`crate/db/queries/user_library_stats_signal.py` builds these sections. Its SQL is scoped with
`(CAST(:user_id AS integer) IS NULL OR user_id = :user_id)`, so the same queries build the
instance-wide Crate Pulse dashboard (`stats:dashboard:instance`), which the projector schedules
with a 300 s debounce and the worker builds. `GET /api/stats/dashboard` only reads that snapshot.

### Dashboard contract v3

v3 adds fields to v2 without removing any. The snapshot subject keys carry the `v3` prefix:
`v3:user:{id}:{period}:{month|default}:{tracks}:{artists}:{albums}:{genres}:{replay}` for users
and `v3:instance:{period}:...` for Crate Pulse. Python (`stats_dashboard_subject_key`) and the Go
read plane (`statsDashboardSubjectKey`) must produce the same bytes. The API and the prewarm use
the 12/10/14/10/36 limits.

- `snapshot`: `scope`, `subject_key`, `version`, `built_at`, `source_seq`, `stale_after`,
  `stale`, `pending` and `generation_ms`.
  - A cold payload has `version: 0` and `pending: true`. Listen refetches every 1.5 s, up to 40
    times (about a minute), until a versioned reading arrives.
  - `built_at` and `stale_after` are ISO 8601 timestamps with a timezone. FastAPI emits
    microseconds and `Z`. The read plane emits RFC 3339 with trailing zeros trimmed, and omits
    `pending`.
- `overview.previous`: the comparable previous window (`start`, `end`, `minutes_listened`,
  `play_count`, `active_days`, `artist_count`). It is `null` when the period has none, for
  example all time. The headline deltas compare against it.
- `is_new` on `top_tracks`, `top_artists` and `top_albums` items: the item's first-ever play falls
  inside the period. User dashboards read `user_entity_firsts` and Crate Pulse reads
  `instance_entity_firsts`, in one batched lookup (`queries/user_stats_new_flags.py`).
- `story.audio_profile_previous`: the audio profile of the previous window, or `null` when there
  is none. Unknown energy, valence, danceability or BPM is `null`, never `0`.
- `heatmap.night_hours`: the hours counted as night (22 to 5).
- `heatmap.listener_count`: distinct listeners in the period. It is set on Crate Pulse only.
- `heatmap.hidden_reason` (PD43): below three listeners the instance builder stores
  `"few_listeners"` with an all-zero grid, `peak: null` and `night_share: null`, so individual
  habits never leave the snapshot.
- `music_age.newest_album`: the newest release heard in the period.
- `music_age.share_this_year`: the share of minutes from releases dated in the year of the
  period's last day (`min(end - 1 day, today)`). Listen names that year in the copy.
- `genre_trend`: up to six entries plus an optional entry with `faller: true`. The faller is the
  biggest drop (at most -0.5 points) among the remaining current genres and the genres heard only
  in the previous window. Both windows are read in full, so deltas compare real shares.

The explorer reads a separate range endpoint, never the snapshot:
`GET /api/me/stats/range`, `/api/users/{u}/stats/range` and `/api/stats/range`
(`queries/user_library_stats_range.py`).

- Parameters: `start` and `end` are inclusive local days, and `limit` is 1-20 (default 3).
- A stretch that is inverted, ends after the subject's today, or spans more than 400 days
  returns 422.
- Today is the subject's local day for users and UTC for the instance.
- Each request opens one read scope. That scope covers the profile lookup, the timezone and the
  CTE over `user_track_daily` or `instance_track_daily`.
- The response holds `start`, `end`, `available`, `top_artists` (with `share`), `top_albums`,
  `top_tracks` and `discoveries`.
- The instance answers `available: false` with empty lists until the rollups cover history. Listen
  shows that answer but does not cache it.

## Live today counter

`record_play_event` registers an after-commit callback that increments the Redis hash
`stats:today:{user}:{local day}` (48 h TTL). `GET /api/me/stats/today` reads it and falls back to
the `user_daily_listening` row, so the headline "minutes today" moves without rebuilding the
dashboard snapshot.

## Listen surfaces

- `/stats`: period picker, the stats explorer (range window over the tape, backed by
  `/api/me/stats/range`, `/api/users/{u}/stats/range` and `/api/stats/range`), headline numbers,
  artist of the period, highlights, heatmap band, genre trend, music age and movement.
- `/stats/digging`: full-screen story chapters built from the same payload. The share action
  renders a 1080x1920 canvas card (`drawDiggingStoryCard`) for Instagram stories.

## Performance baseline

`CRATE_STATS_BENCH=1 pytest tests/test_stats_projection_bench.py -s` seeds 100K events over four
years. Reference numbers on a laptop: full rebuild about 800 ms, one-day incremental refresh about
125 ms, dashboard build 60-120 ms per window, `all_time` payload about 230 KB. None of this runs in
an HTTP request.
