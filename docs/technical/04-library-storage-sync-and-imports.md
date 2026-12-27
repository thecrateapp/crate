---
title: Library, storage, sync and imports
summary: Media ownership and worker-controlled publication paths.
section: architecture
audience: [developer]
status: canonical
order: 80
verified: 2026-11-19
sources:
  [
    app/crate/library_sync.py,
    app/crate/library_volumes.py,
    app/crate/storage_layout.py,
    app/crate/worker_handlers,
    docker-compose.yaml,
  ]
---

# Library, Storage, Sync, and Imports

## The library as both filesystem and database

Crate's library model has two parallel realities:

- the real files under `/music`
- the normalized representation in PostgreSQL

The sync layer keeps those worlds aligned, while the import/storage layer controls how new files enter the canonical library.

## Configured library root

[app/config.yaml](https://github.com/thecrateapp/crate/blob/main/app/config.yaml) declares:

- `library_path: /music`
- supported audio extensions
- excluded directories
- import sources
- scanner configuration

This file is mounted into API and worker and is the root of several behaviors:

- sync
- watcher
- imports
- scanners
- repair and naming logic

### Mutation roots and folders on another disk

Workers check every destructive library operation (delete, move, merge, split, storage
migration, repair) with `ensure_within_roots()` in `app/crate/storage_layout.py`. The path is
resolved, symlinks included, and must sit strictly inside an allowed root; the root itself is
always refused. By default the only library root is `library_path`, so an artist or album folder
that is a symlink to another disk (`/music/Artist -> /mnt/disk2/Artist`) is refused.

`CRATE_LIBRARY_EXTRA_ROOTS` opts in to such layouts. It holds absolute container paths separated
by commas or colons, and `library_mutation_roots()` adds them to `library_path`. It is empty by
default. Every entry must:

- be absolute and an existing directory inside the container
- not be `/`, a broad top-level directory (`/home`, `/media`, `/mnt`, `/opt`, `/srv`, `/tmp`,
  `/var`) or inside a system tree (`/app`, `/bin`, `/boot`, `/dev`, `/etc`, `/lib*`, `/proc`,
  `/root`, `/run`, `/sbin`, `/sys`, `/usr`)
- not contain `library_path` or `DATA_DIR`

One invalid entry fails closed: every library mutation is refused with the validation error until
the value is fixed. Name the disk's mount point (`/mnt/disk2`), not the symlink target of a
single folder: an extra root is itself never modified, so a folder whose symlink points exactly at
it cannot be deleted or moved.

The variable reaches `crate-api` and the read-write workers (`crate-worker`, `crate-fast-worker`,
`crate-maintenance-worker`). Mount the disk at the same path in those containers with a compose
override, read-write in the workers and read-only in the API, for example:

```yaml
services:
  crate-worker:
    volumes:
      - /srv/disk2:/mnt/disk2
  crate-fast-worker:
    volumes:
      - /srv/disk2:/mnt/disk2
  crate-maintenance-worker:
    volumes:
      - /srv/disk2:/mnt/disk2
  crate-api:
    volumes:
      - /srv/disk2:/mnt/disk2:ro
```

Read-only services that stream or analyse those files need the same read-only mount.

### Library pooled from several volumes

`library_path` can be a union of several disks, for example mergerfs over a local disk and a
network share. When one volume drops, its folders leave the tree while the rest stays. Sync and
repair read an absent path as a deleted one, so they would drop the index rows of everything on
that volume. `CRATE_LIBRARY_VOLUMES` (`app/crate/library_volumes.py`) prevents that.

It holds comma-separated volume names, for example `local,storagebox`; each name matches
`^[a-z0-9][a-z0-9-]{0,31}$`. Unset or empty, the guard is off. Each volume keeps a marker file
`<library_path>/.crate-volume-<name>` that exists only on that volume. The union shows every
marker, so a missing marker means its volume is missing. Create each marker on the volume's own
mount, not through the union, whose create policy picks the branch:

```bash
touch /mnt/hdd/music/.crate-volume-local
touch /mnt/storagebox/music/.crate-volume-storagebox
```

A volume counts as missing when its marker is absent, when `stat` on the marker fails with any
other error (a failing mount surfacing `EIO`), or when its name is invalid (logged once as an
error). The check runs right before each deletion batch. While a volume is missing:

- sync keeps indexing what it finds and keeps the rows of absent artists, albums and tracks; the
  `library_sync` result reports `skipped_missing_volumes` and `missing_volumes`, and the worker
  logs one warning per run naming the missing volumes
- repair skips stale artist, album and track deletions and duplicate or shadow track cleanups
  with an absent copy; the repair summary counts them in `skipped_missing_volumes` and the issues
  stay open. A stale row whose path exists again is skipped too, so a report taken during an
  outage cannot delete live rows later
- reviewed repair and sync plans refuse such deletions when prepared, and return
  `LIBRARY_VOLUME_UNAVAILABLE` when the volume drops before they are applied

Deletions a user asks for (deleting an artist, album or track, quarantine) are not affected.
Dot-prefixed paths are internal, so sync never indexes or removes the markers.

While a volume is missing, an indexed album whose folder is absent also counts as live, so its row
is never moved to another path. Avoid moving or renaming albums during an outage: an album moved
then (storage migration, folder repairs, acquisition) stays unindexed at its new path, and a
replaced copy keeps its old track rows, until the first sync after the volume returns.

The variable reaches the read-write workers (`crate-worker`, `crate-fast-worker`,
`crate-maintenance-worker`). Mount a network volume so that a dead server returns an error
instead of hanging (for CIFS, `soft`): a hung `stat` on the marker blocks the task that checks it.

## Storage models

### Legacy layout

Historically, Crate has used human-readable directory structures such as:

- `Artist/Album/Track.flac`
- `Artist/Year/Album/Track.flac`

These are easy to inspect manually but fragile:

- special characters
- leading dots
- rename cascades
- duplicate artist folder variants

### Storage V2

Crate is migrating toward UUID-backed storage paths via [app/crate/storage_layout.py](https://github.com/thecrateapp/crate/blob/main/app/crate/storage_layout.py).

The new shape is conceptually:

- artist directory by `artist.storage_id`
- album directory by `album.storage_id`
- track file name by `track.storage_id`

This makes physical paths opaque and stable, decoupling them from display names.

### Transitional reality

Current Crate supports both:

- legacy name-based folders
- v2 storage-id-based folders

Helpers like `resolve_artist_dir()` and `resolve_album_dir()` exist precisely because the migration is still in progress.

## Sync architecture

[app/crate/library_sync.py](https://github.com/thecrateapp/crate/blob/main/app/crate/library_sync.py) is the core filesystem indexing layer.

### Responsibilities

- walk artist and album directories
- infer canonical artist names
- read tags and media metadata
- upsert artists, albums, and tracks
- detect deletions
- maintain denormalized counters
- skip unnecessary rework when mtimes and track counts suggest no change

### Key design choices

#### Canonical artist grouping

Multiple artist folders can map to one canonical DB artist. This handles cases such as:

- casing differences
- renamed folders
- multi-folder transitional states

#### Album tree support

The sync layer supports both:

- two-level libraries
- three-level `Artist/Year/Album` libraries

#### Mtime short-circuiting

Sync avoids full rescans when:

- stored mtime is recent enough
- track counts still match

This keeps full library sync reasonably cheap on large libraries.

#### FFprobe fallback

When mutagen cannot parse enough info, the sync layer can fall back to `ffprobe` for duration and bitrate.

## Watcher-driven incremental sync

[app/crate/library_watcher.py](https://github.com/thecrateapp/crate/blob/main/app/crate/library_watcher.py) complements full sync with event-driven updates.

Key behaviors:

- only reacts to created or moved files, not every modification
- ignores known photo/cover outputs
- debounces by album directory
- respects processing flags to avoid reacting to worker-owned mutations
- queues `process_new_content` only when newly added content actually needs downstream work

The watcher is intentionally conservative because enrichment and repair themselves can write files.

## Imports and staging

Imports are separate from the canonical library.

[app/config.yaml](https://github.com/thecrateapp/crate/blob/main/app/config.yaml) defines import roots for:

- Tidal
- `tidalrr` (`/music/.imports/tidalrr`)
- Soulseek
- related staging areas

Crate treats these as raw intake zones, not final library destinations.

User uploads and Bandcamp purchase imports use per-task staging under `DATA_DIR`
before anything is moved into `/music`:

- direct uploads stage under `DATA_DIR/uploads`
- Bandcamp purchase archives stage under `DATA_DIR/bandcamp-imports`

Both paths converge on the same worker-owned upload/import routine once the
audio files are available locally.

## Acquisition to library flow

The normal ingestion path is:

1. external download or upload lands in a staging/import area
2. worker normalizes names and structure
3. target artist/album destination is resolved
4. files are moved into the canonical library
5. sync indexes them
6. post-ingest enrichment and analysis are queued
7. cache/domain events refresh affected read models and Listen home sections

The worker acquisition handler in [app/crate/worker_handlers/acquisition.py](https://github.com/thecrateapp/crate/blob/main/app/crate/worker_handlers/acquisition.py) owns a lot of this handoff logic.

## User contributions

Crate's library is shared per instance, but some imports have a clear user
provenance:

- Listen/Admin uploads include `uploader_user_id`.
- Bandcamp imports include the user and Bandcamp item that proved ownership.
- Imported albums are recorded in `library_contributions` with source,
  source_ref, album identity, track entity ids, and metadata.

The Listen library exposes a Contributions surface where a user can:

- see albums they contributed
- download a portable package for a contributed album
- withdraw their contribution

Withdrawal is deliberately conservative. The contribution row is marked
withdrawn first. The worker deletes the album from the shared library only when
no other active contributor remains for that album; otherwise the shared copy is
kept and only that user's provenance is removed.

When a user is deleted, Crate queues contribution cleanup so Bandcamp/imported
content owned only by that user can be removed from the instance.

## Name sanitation and directory resolution

Acquisition code does several important normalization steps:

- sanitize invalid path characters
- strip dangerous leading dots
- choose visible artist folder names over hidden variants
- align staged artist folders with existing library folders when possible

This is especially important for artist names that would otherwise create hidden directories or invalid paths.

## Repair layer

Beyond sync, Crate contains maintenance tooling for library shape:

- duplicate detection
- naming checks
- incomplete albums
- mergeable partials
- auto-repair and fix application

The scanner/fixer stack is configured in [app/config.yaml](https://github.com/thecrateapp/crate/blob/main/app/config.yaml) and implemented across:

- `https://github.com/thecrateapp/crate/blob/main/app/crate/scanners`
- repair modules
- related worker handlers

These tools let Crate act not just as an indexer, but as an opinionated library maintenance system.

## Storage migration

Storage migration is a first-class background capability:

- `migrate_storage_v2`
- `verify_storage_v2`

These tasks exist because storage-v2 is not merely a new naming pattern. It changes physical identity assumptions across:

- acquisition
- sync
- playback identity
- path-based operations

## Design decisions in this layer

### Why not write directly into final folders from every integration

Because every source has its own quirks:

- Tidal emits temporary/intermediate files
- Soulseek can produce inconsistent folder names
- Bandcamp downloads are user-owned archives that still need normalization
- uploads can contain zip structure surprises

Using staging/import logic gives Crate a place to normalize before the library becomes canonical.

### Why keep sync even with a watcher

The watcher is not enough by itself:

- it can miss events after outages or container restarts
- large restructures are easier to validate with full sync
- mtime-based full sync provides repair and correctness guarantees

The watcher is for freshness. Full sync is for truth reconciliation.

### Why storage-v2 matters

The storage-id model is ultimately about robustness:

- stable paths
- safe handling of weird names
- simpler renames
- cleaner reconciliation between DB identity and filesystem identity

## Related documents

- [Worker, Tasks, and Background Services](/technical/worker-tasks-and-background-services)
- [Enrichment, Acquisition, and External Integrations](/technical/enrichment-acquisition-and-integrations)
- [Development, Deployment, and Operations](/technical/development-deployment-and-operations)
