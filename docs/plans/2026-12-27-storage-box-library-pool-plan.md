# Storage Box library pool: infrastructure plan

Date: 2026-12-27. Status: proposed. Owner: Diego. Nothing in this plan has been run on production.

## Problem

Production is an auction server whose disks cannot be upgraded.

- `/mnt/music` is a single 6 TB HDD (no RAID): 4.3 TB used, 864 GB free (84%). It holds the
  library and also `.crate-cache` (mounted as `/cache`), `.smart-mix-stems` (`/stems`) and
  `.crate-trash`. `/home/crate/crate/media/music` is a symlink to it.
- `/var` (2 x 240 GB SSD, RAID1) is at 85% with Postgres (24 GB), Docker volumes (70 GB) and
  images (25 GB). Network storage does not help here; it is a separate cleanup.

## Decision

Add a Hetzner Storage Box BX21 (5 TB, ordered 2026-12-27, about 13 EUR/month incl. VAT) in the
same location as the server, mounted over SMB3, and pool it with the local HDD using mergerfs.
The box can be upgraded in place (BX31, 10 TB; BX41, 20 TB) when it fills up; mergerfs sees the
larger share without any change.
Crate keeps seeing one `/music` tree, so paths, the database and the code stay as they are.
Existing files are not moved: new content fills the local disk while it has room, then spills
to the Storage Box.

Rejected: Google Drive and Dropbox (daily quotas, 403s on library scans, latency, terms of use),
S3 object storage (Crate needs a POSIX tree; an rclone mount is slower for scans and seeks).

## Target layout

| Path                    | What                                                                                        |
| ----------------------- | ------------------------------------------------------------------------------------------- |
| `/mnt/music-local`      | the 6 TB HDD (today mounted at `/mnt/music`)                                                |
| `/mnt/storagebox`       | CIFS mount of the Storage Box sub-account                                                   |
| `/mnt/storagebox/music` | the Storage Box branch (a subdirectory, so it does not exist when the share is not mounted) |
| `/mnt/music`            | the mergerfs pool of `/mnt/music-local` and `/mnt/storagebox/music`                         |

Marker files, one per branch, used by the volume guard (PR `fix/library-volume-guard`):
`/mnt/music-local/.crate-volume-local` and `/mnt/storagebox/music/.crate-volume-storagebox`,
with `CRATE_LIBRARY_VOLUMES=local,storagebox`. While a marker is missing, sync and repair skip
every deletion caused by a path being absent, so a dropped share cannot empty the index.

## Mount options (starting point, confirm in phase 1)

CIFS, `/etc/fstab`:

```
//<user>.your-storagebox.de/<user> /mnt/storagebox cifs vers=3.1.1,seal,hard,credentials=/etc/crate-storagebox.cred,uid=crate,gid=crate,file_mode=0664,dir_mode=0775,_netdev,nofail 0 0
```

- `seal` encrypts the session.
- `hard` or `soft` is decided in phase 3. `hard` blocks I/O during an outage: listing folders
  that exist on both branches hangs, and so does the volume guard's marker check. `soft` returns
  errors instead: the guard then sees the marker as missing and skips deletions, but a write to
  the Storage Box can fail half way. The guard docs recommend `soft`; phase 1 tested with `hard`.
- For a sub-account the share is `//u765258-sub1.your-storagebox.de/u765258-sub1`.
- The credentials file is root-owned `0600`. Diego creates it; it never goes in the repo or chat.

mergerfs, `/etc/fstab`:

```
/mnt/music-local:/mnt/storagebox/music /mnt/music fuse.mergerfs category.create=mspmfs,minfreespace=50G,inodecalc=path-hash,moveonenospc=true,cache.files=off,dropcacheonclose=true,allow_other,fsname=crate-music,x-systemd.requires-mounts-for=/mnt/storagebox,_netdev 0 0
```

- `mspmfs` (most shared path, most free space) keeps an album where its directory already is and
  spills to the Storage Box only when the local disk drops below `minfreespace`. Verify the
  policy names against the installed mergerfs version.
- `inodecalc=path-hash` keeps inode numbers stable whichever branch holds a file. Crate records
  device and inode in analysis provenance and repair fingerprints.

systemd: a drop-in for `docker.service` with `RequiresMountsFor=/mnt/music /mnt/storagebox`, so
the stack does not start without the pool.

## Phases

### Phase 0: order (Diego)

1. Order a BX21 in the server's location (done 2026-12-27). Enable SMB in the console. Create a sub-account for
   Crate. Keep external reachability off.
2. Put the credentials in `/etc/crate-storagebox.cred` on the server (root, `0600`).

### Phase 1: benchmark, no production change

1. Install `cifs-utils` and `mergerfs` (the release package from the mergerfs project; the
   download needs approval).
2. Mount the share at `/mnt/storagebox`. Do not touch `/mnt/music`.
3. Measure: `fio` random reads (4k, 64k, 1M) and sequential reads; a `stat` walk over a 200 GB
   sample copied with `rsync -a`; seek latency with `ffmpeg -ss` on FLAC and MP3 from the sample.
4. Go/no-go: seeks under ~150 ms at p95, sequential reads above ~60 MB/s, the 200 GB stat walk
   within a few minutes. Below that, the Storage Box stays a cold tier only (phase 5) or the
   plan stops.

### Phase 2: ship the guard

Merge and deploy the volume guard PR. With `CRATE_LIBRARY_VOLUMES` unset nothing changes.

### Phase 3: cutover (maintenance window, about 15 minutes)

1. Stop the stack.
2. Unmount the HDD, change its fstab mount point to `/mnt/music-local`, mount it.
3. Create the branch directory and both marker files.
4. Mount the pool at `/mnt/music`; add the docker drop-in; `systemctl daemon-reload`.
5. Set `CRATE_LIBRARY_VOLUMES=local,storagebox` in `.env`.
6. Start the stack. Check: album and track counts unchanged, playback of a local track, one
   artist sync, storage health, logs.

Rollback: stop the stack, unmount the pool, mount the HDD back at `/mnt/music`, remove the env
setting, start. Anything written to the Storage Box after the cutover is copied back first with
`rsync -a`.

### Phase 4: watch

Two weeks of playback errors, sync results (`skipped_missing_volumes` must stay 0), SMB
reconnects in `dmesg`, and local free space.

### Phase 5 (optional, later): cold tier

A worker task that moves rarely played albums from the local branch to the Storage Box, using
listening stats, writing directly under the branch paths, and accounting for re-analysis. Only
if the local disk must be freed.

## Open risks

- The Storage Box allows 10 simultaneous connections per account. One CIFS mount uses one.
- Repair quarantine hardlinks files into `.crate-trash` (`agent_repairs.py`). A file on the
  Storage Box cannot be hardlinked into the local branch (EXDEV). Test a repair on a Storage
  Box album in phase 3 and fall back to copy if needed.
- `/cache` and `/stems` go through the pool. If FUSE overhead shows, bind them straight from
  `/mnt/music-local` in compose.
- The Storage Box is not a backup of the HDD, and the HDD has no redundancy. Backups of the
  library are a separate decision.
