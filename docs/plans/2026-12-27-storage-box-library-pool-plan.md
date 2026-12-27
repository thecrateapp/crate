# Storage Box library pool: infrastructure plan

Date: 2026-12-27. Owner: Diego. Status: phases 0 to 3 done; the cutover ran on 2026-12-28 at
00:39 CET. Phase 4 (watch) is running.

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

## Mount options (as deployed on 2026-12-28)

CIFS, `/etc/fstab`:

```
//<user>.your-storagebox.de/<user> /mnt/storagebox cifs vers=3.1.1,seal,soft,credentials=/etc/crate-storagebox.cred,uid=crate,gid=crate,file_mode=0664,dir_mode=0775,_netdev,nofail 0 0
```

- `seal` encrypts the session.
- `soft`, not `hard`. With `hard`, an outage blocks I/O: listing folders that exist on both
  branches hangs, and so does the volume guard's marker check. With `soft` the calls return
  errors, the guard sees the marker as missing and skips deletions. The cost is that a write to
  the Storage Box can fail half way.
- For a sub-account the share is `//u765258-sub1.your-storagebox.de/u765258-sub1`.
- The credentials file is root-owned `0600`. Diego creates it; it never goes in the repo or chat.

mergerfs, `/etc/fstab`:

```
/mnt/music-local:/mnt/storagebox/music /mnt/music fuse.mergerfs category.create=ff,minfreespace=50G,inodecalc=path-hash,moveonenospc=true,cache.files=off,dropcacheonclose=true,allow_other,fsname=crate-music,x-systemd.requires-mounts-for=/mnt/music-local,x-systemd.after=mnt-storagebox.mount,_netdev 0 0
```

- `ff` (first found) writes to the local disk while it has more than `minfreespace`, then to
  the Storage Box. The plan first named `mspmfs`, which was dropped: a new artist folder only
  shares `/` with both branches, so `mspmfs` would send every new artist to the branch with more
  free space (the Storage Box) from day one. `mspmfs` also preserves paths, so a rename or
  hardlink across branches fails with `EXDEV`; `ff` clones the path on the source branch instead.
- `inodecalc=path-hash` keeps inode numbers stable whichever branch holds a file. The device
  number (`st_dev`) is the FUSE one and changes on every remount and reboot. Crate compares
  device and inode only as an optimistic check between preview and apply: agent plans and
  reviewed artwork prepared before a remount fail with `SOURCE_CHANGED` or
  `LIBRARY_ROOT_CHANGED` and have to be prepared again. Nothing is re-analysed.
- mergerfs is the Ubuntu 24.04 package (2.33.5), installed with apt.

systemd: a drop-in for `docker.service` (`/etc/systemd/system/docker.service.d/crate-music.conf`)
with `RequiresMountsFor=/mnt/music /mnt/music-local`. The Storage Box is left out on purpose:
when it is down at boot the stack still starts and serves the local music, and the guard keeps
the index intact.

The bare mount points `/mnt/music`, `/mnt/music-local` and `/mnt/storagebox` are `chattr +i`,
so nothing can write to the root SSD when a mount is missing.

## Phases

### Phase 0: order (Diego)

1. Order a BX21 in the server's location (done 2026-12-27). Enable SMB in the console. Create a sub-account for
   Crate. Keep external reachability off.
2. Put the credentials in `/etc/crate-storagebox.cred` on the server (root, `0600`).

### Phase 1: benchmark, no production change

1. Install `cifs-utils` and `mergerfs`.
2. Mount the share at `/mnt/storagebox`. Do not touch `/mnt/music`.
3. Measure: `fio` random reads (4k, 64k, 1M) and sequential reads; a `stat` walk over a 200 GB
   sample copied with `rsync -a`; seek latency with `ffmpeg -ss` on FLAC and MP3 from the sample.
4. Go/no-go: seeks under ~150 ms at p95, sequential reads above ~60 MB/s, the 200 GB stat walk
   within a few minutes. Below that, the Storage Box stays a cold tier only (phase 5) or the
   plan stops.

Result (2026-12-27, 204 GB / 8,642-file sample): stat walk 2.5 s; open plus first 64 KB p95
83 ms; seek plus 512 KB read p50 38 ms, p95 133 ms; sequential read 103 MB/s. Go.

### Phase 2: ship the guard

Merge and deploy the volume guard PR. With `CRATE_LIBRARY_VOLUMES` unset nothing changes.
Done: PR #533, deployed as `8b6412b` on 2026-12-28.

### Phase 3: cutover (done 2026-12-28)

Before the window the server was brought up to date in its own window: `apt full-upgrade`
(Docker 29.10.2, systemd, kernel `6.8.0-163`), the four RAID1 arrays reduced from three
declared devices to two (`mdadm --grow --raid-devices=2`, they were degraded since the HDD left
them), and a reboot.

The cutover is one root script, kept on the server as `/home/crate/phase3-cutover.sh`, with
its log in `/home/crate/phase3-cutover.log`:

- `bash phase3-cutover.sh --check`: preconditions only, no sudo, no changes.
- `sudo bash phase3-cutover.sh`: the cutover. It stops only the ten services that bind the
  music tree, moves the HDD to `/mnt/music-local`, mounts the Storage Box, writes the markers,
  mounts the pool, adds the docker drop-in, runs two drills, sets
  `CRATE_LIBRARY_VOLUMES=local,storagebox` in `.env` and recreates the services.
- `sudo bash phase3-cutover.sh --resume`: continue from the drills after steps 1 to 7.
- `sudo bash phase3-cutover.sh --rollback`: back to the plain HDD at `/mnt/music`. The fstab
  copy is `/etc/fstab.before-mergerfs-20261228`.

The drills, with the services stopped:

- A: lazy-unmount the Storage Box under a mounted pool. Only the local marker stays visible;
  remounting the share brings the other one back without remounting the pool.
- B: mount the pool while the Storage Box is unmounted (the boot case). The pool mounts with
  the local branch and picks up the share once it is mounted.

The first run stopped at drill A: FUSE caches directory entries for about a second, so the
check right after the unmount still saw the marker. The script now waits three seconds before
each check, and `--resume` finished the cutover.

Checks after the cutover: album and track counts unchanged (12,127 and 149,531), both markers
visible in every container, the worker sees no missing volume, an artist sync reported
`skipped_missing_volumes: 0`, and a write to `/cache` landed on the local disk.

Recreating `crate-api` and `crate-readplane` gave them new IP addresses, and Listen hung: the
`upstream` block in `app/listen/nginx.conf` resolved the container names once at start. It was
fixed on the server by restarting `crate-listen`, and in the repo with `resolve` on the upstream
servers. Admin was not affected because it proxies through a variable.

### Phase 4: watch

Two weeks of playback errors, sync results (`skipped_missing_volumes` must stay 0), SMB
reconnects in `dmesg`, and local free space.

### Phase 5 (optional, later): cold tier

A worker task that moves rarely played albums from the local branch to the Storage Box, using
listening stats, writing directly under the branch paths, and accounting for re-analysis. Only
if the local disk must be freed.

## Open risks

- The Storage Box allows 10 simultaneous connections per account. One CIFS mount uses one.
- Repair quarantine hardlinks files into `.crate-trash` (`agent_repairs.py`). With `ff`,
  mergerfs clones `.crate-trash` onto the Storage Box branch instead of returning `EXDEV`. Test it
  on the first repair that touches a Storage Box album.
- The pool has not been through a real reboot yet; drill B covers the share being absent at
  boot. Reboot once in a quiet window to confirm the boot order.
- `/cache` and `/stems` go through the pool. If FUSE overhead shows, bind them straight from
  `/mnt/music-local` in compose.
- The Storage Box is not a backup of the HDD, and the HDD has no redundancy. Backups of the
  library are a separate decision.
