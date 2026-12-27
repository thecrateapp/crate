import json
import logging
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

import mutagen

from crate.artwork_tasks import queue_artwork_materialization
from crate.artwork_variants import ArtworkAsset
from crate.artist_lifecycle import (
    ArtistIdentityChangedError,
    delete_artist,
    run_artist_deletion,
)
from crate.audio import read_tags
from crate.db.advisory_locks import artist_sync_lock as _artist_sync_lock
from crate.db.repositories.library import (
    delete_album,
    get_library_albums,
    get_library_artist,
    get_library_artists,
)
from crate.db.repositories.library_album_upserts import LibraryAlbumIdentityConflict
from crate.db.repositories.library_writes import upsert_artist
from crate.db.repositories.library_sync_writes import upsert_scanned_album
from crate.entity_ids import artist_entity_uid as build_artist_entity_uid
from crate.db.jobs.sync import (
    delete_track_by_path,
    get_album_dir_mtimes,
    get_album_id_by_path,
    get_album_track_count,
    get_all_album_paths,
    get_all_artist_names_and_counts,
    get_album_paths_for_artist,
    get_tracks_by_album_id,
    merge_artist_into,
)
from crate.library_volumes import LibraryVolumeGuard
from crate.storage_layout import canonical_entity_uid, entity_uid_for
from crate.utils import COVER_NAMES, PHOTO_NAMES, normalize_key, to_datetime
from crate.smart_mix.source import smart_mix_source_revision_from_stat

log = logging.getLogger(__name__)


def _ffprobe_duration_bitrate(filepath: Path) -> tuple[float, int]:
    """Use ffprobe to read duration and bitrate from files mutagen can't parse.

    Returns (duration_seconds, bitrate_bps). Falls back to (0.0, 0) on error.
    """
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                str(filepath),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return 0.0, 0
        info = json.loads(result.stdout).get("format", {})
        duration = float(info.get("duration") or 0)
        bitrate = int(info.get("bit_rate") or 0)
        return duration, bitrate
    except Exception:
        return 0.0, 0


def _audio_extension_arg(extensions: set[str]) -> str:
    return ",".join(sorted(ext.lstrip(".").lower() for ext in extensions if ext))


def _quality_track_info(track: dict) -> tuple[float, int, int, int] | None:
    if not track.get("ok"):
        return None
    return (
        float(track.get("duration") or 0.0),
        int(track.get("bitrate") or 0),
        int(track.get("sample_rate") or 0),
        int(track.get("bit_depth") or 0),
    )


def _path_keys(path: Path | str) -> set[str]:
    p = Path(path)
    keys = {str(p)}
    try:
        keys.add(str(p.resolve()))
    except OSError:
        pass
    return keys


def _album_formats(album: Mapping[str, Any]) -> list[str]:
    formats = album.get("formats")
    if isinstance(formats, list):
        return [str(fmt) for fmt in formats if fmt]
    if isinstance(formats, str) and formats:
        try:
            parsed = json.loads(formats)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return [str(fmt) for fmt in parsed if fmt]
        return [formats]
    fmt = album.get("format")
    return [str(fmt)] if fmt else []


def _read_audio_info_batch_native(
    album_dir: Path, extensions: set[str]
) -> dict[str, tuple[float, int, int, int]]:
    try:
        from crate.crate_cli import run_quality

        payload = run_quality(
            directory=str(album_dir), extensions=_audio_extension_arg(extensions)
        )
    except Exception:
        log.debug("crate-cli quality batch failed for %s", album_dir, exc_info=True)
        return {}

    if not payload or not payload.get("tracks"):
        return {}

    info_by_path: dict[str, tuple[float, int, int, int]] = {}
    for track in payload.get("tracks") or []:
        raw_path = track.get("path")
        info = _quality_track_info(track)
        if not raw_path or info is None:
            continue
        for key in _path_keys(raw_path):
            info_by_path[key] = info
    return info_by_path


def _native_info_for_path(
    native_info_by_path: dict[str, tuple[float, int, int, int]],
    filepath: Path,
) -> tuple[float, int, int, int] | None:
    for key in _path_keys(filepath):
        if key in native_info_by_path:
            return native_info_by_path[key]
    return None


def _read_audio_info(
    filepath: Path,
    fmt: str,
    mf: Any | None = None,
    native_info: tuple[float, int, int, int] | None = None,
) -> tuple[float, int, int, int]:
    """Read duration/bitrate/sample rate/bit depth, with ffprobe fallback for Tidal M4A."""
    duration, bitrate, sample_rate, bit_depth = native_info or (0.0, 0, 0, 0)

    if mf is None:
        needs_mutagen = (
            not duration
            or not bitrate
            or not sample_rate
            or (fmt in {"flac", "wav", "alac"} and not bit_depth)
        )
        if needs_mutagen:
            try:
                mf = getattr(mutagen, "File")(filepath)
            except Exception:
                mf = None

    if mf and mf.info:
        duration = duration or mf.info.length or 0.0
        bitrate = bitrate or getattr(mf.info, "bitrate", 0) or 0
        sample_rate = sample_rate or getattr(mf.info, "sample_rate", 0) or 0
        bit_depth = bit_depth or getattr(mf.info, "bits_per_sample", 0) or 0

    if duration == 0.0 and fmt == "m4a":
        duration, bitrate = _ffprobe_duration_bitrate(filepath)

    return duration, bitrate, sample_rate, bit_depth


def _album_artist_root(album_dir: Path) -> Path:
    parent = album_dir.parent
    if parent.name.isdigit() and len(parent.name) == 4 and parent.parent.exists():
        return parent.parent
    return parent


class LibrarySync:
    def __init__(self, config: dict):
        self.config = config
        self.library_path = Path(config["library_path"])
        self.extensions = set(
            config.get("audio_extensions", [".flac", ".mp3", ".m4a", ".ogg", ".opus"])
        )
        self.exclude_dirs = set(config.get("exclude_dirs", []))
        # Rows of absent paths stay while a configured library volume is missing.
        self.volume_guard = LibraryVolumeGuard(self.library_path)

    def full_sync(self, progress_callback=None) -> dict:
        self.volume_guard.reset()
        artists_added = 0
        artists_updated = 0
        tracks_total = 0
        failed_artists: list[str] = []

        artist_dirs = sorted(
            [
                d
                for d in self.library_path.iterdir()
                if d.is_dir()
                and not d.name.startswith(".")
                and d.name not in self.exclude_dirs
            ]
        )

        # Group folders by canonical artist name (multiple folders may map to one artist)
        # Uses case-insensitive key to merge "At the Drive-In" / "At The Drive-In"
        canonical_map: dict[str, list[Path]] = {}  # canonical_name → [dirs]
        name_key_map: dict[str, str] = {}  # lower_key → best canonical_name
        for artist_dir in artist_dirs:
            canonical = self._canonical_artist_name(artist_dir, artist_dir.name)
            lower_key = canonical.lower()
            # Keep the first canonical name seen (from audio tags) as the authoritative one
            if lower_key not in name_key_map:
                name_key_map[lower_key] = canonical
            best_name = name_key_map[lower_key]
            canonical_map.setdefault(best_name, []).append(artist_dir)

        total_artists = len(canonical_map)

        # Pre-fetch all existing artists and album tree mtimes to avoid N+1 queries
        album_mtimes = get_album_dir_mtimes()
        all_existing, _ = get_library_artists(per_page=100000)
        existing_by_name = {a["name"].lower(): a for a in all_existing}
        existing_by_folder = {
            (a.get("folder_name") or "").lower(): a
            for a in all_existing
            if a.get("folder_name")
        }

        for i, (artist_name, dirs) in enumerate(sorted(canonical_map.items())):
            try:
                existing = existing_by_name.get(
                    artist_name.lower()
                ) or existing_by_folder.get(dirs[0].name.lower())

                # Check if any folder has changed
                max_mtime = max(d.stat().st_mtime for d in dirs)
                dir_mtime = existing.get("dir_mtime") if existing else None
                if (
                    existing
                    and isinstance(dir_mtime, (int, float))
                    and dir_mtime >= max_mtime
                    and self._album_trees_unchanged(dirs, album_mtimes)
                ):
                    tracks_total += existing.get("track_count", 0)
                    if progress_callback and i % 50 == 0:
                        progress_callback(
                            {
                                "phase": "sync",
                                "artist": artist_name,
                                "artists_done": i + 1,
                                "artists_total": total_artists,
                                "tracks_total": tracks_total,
                            }
                        )
                    continue

                count = self.sync_artist_dirs(artist_name, dirs)
                tracks_total += count

                if existing:
                    artists_updated += 1
                else:
                    artists_added += 1

            except Exception:
                log.exception("Failed to sync artist %s", artist_name)
                failed_artists.append(artist_name)

            if progress_callback and i % 10 == 0:
                progress_callback(
                    {
                        "phase": "sync",
                        "artist": artist_name,
                        "artists_done": i + 1,
                        "artists_total": total_artists,
                        "tracks_total": tracks_total,
                    }
                )

        try:
            internal_removed = self.remove_internal_rows()
        except Exception:
            log.warning("Failed to remove internal library rows", exc_info=True)
            internal_removed = 0

        return {
            "artists_added": artists_added,
            "artists_updated": artists_updated,
            "artists_removed": 0,
            "artists_merged": 0,
            "internal_removed": internal_removed,
            "tracks_total": tracks_total,
            "failed_artists": failed_artists,
            "skipped_missing_volumes": self.volume_guard.skipped,
            "missing_volumes": list(self.volume_guard.missing_volumes),
        }

    def _is_internal_path(self, path: Path) -> bool:
        try:
            relative = path.resolve(strict=False).relative_to(
                self.library_path.resolve(strict=False)
            )
        except ValueError:
            return False
        return any(part.startswith(".") for part in relative.parts)

    def remove_internal_rows(self) -> int:
        removed = 0
        for row in get_all_album_paths():
            if self._is_internal_path(Path(row["path"])):
                delete_album(row["path"])
                removed += 1
                log.info("Removed internal library album row: %s", row["path"])

        artists, _ = get_library_artists(per_page=100000, include_internal=True)
        for row in artists:
            if row["name"].startswith(".") or (row.get("folder_name") or "").startswith(
                "."
            ):
                if self._delete_artist_if_current(row["name"]):
                    removed += 1
                    log.info("Removed internal library artist row: %s", row["name"])
        return removed

    def sync_artist(self, artist_dir: Path) -> int:
        """Sync a single artist folder (used by watcher for incremental sync)."""
        if artist_dir.name.startswith(".") or artist_dir.name in self.exclude_dirs:
            return 0
        folder_name = artist_dir.name
        artist_name = self._canonical_artist_name(artist_dir, folder_name)
        return self.sync_artist_dirs(artist_name, [artist_dir])

    def _scan_album_tree(self, album_dir: Path) -> tuple[list[Path], float]:
        latest_mtime = album_dir.stat().st_mtime
        all_audio: list[Path] = []

        for path in sorted(album_dir.rglob("*")):
            if any(part.startswith(".") for part in path.relative_to(album_dir).parts):
                continue
            try:
                latest_mtime = max(latest_mtime, path.stat().st_mtime)
            except OSError:
                continue
            if path.is_file() and path.suffix.lower() in self.extensions:
                all_audio.append(path)

        # When an album directory contains both FLAC and M4A files, skip the
        # M4A.  Tidal's lossless tier delivers FLAC-in-MP4 DASH containers
        # without metadata alongside proper FLAC files.  Indexing both would
        # double the track count and pollute tags with empty values.
        has_flac = any(f.suffix.lower() == ".flac" for f in all_audio)
        if has_flac:
            all_audio = [f for f in all_audio if f.suffix.lower() != ".m4a"]
        return all_audio, latest_mtime

    def _album_trees_unchanged(
        self, artist_dirs: list[Path], album_mtimes: Mapping[str, float | None]
    ) -> bool:
        for album_dir in self._album_dirs(artist_dirs):
            stored = album_mtimes.get(str(album_dir))
            if not isinstance(stored, (int, float)):
                return False
            if self._album_tree_mtime(album_dir) > stored:
                return False
        return True

    def _album_dirs(self, artist_dirs: list[Path]) -> list[Path]:
        # Supports both 2-level (Artist/Album) and 3-level (Artist/Year/Album) structures
        album_dirs = []
        for artist_dir in artist_dirs:
            for sub in sorted(artist_dir.iterdir()):
                if not sub.is_dir() or sub.name.startswith("."):
                    continue
                # Check if this is a year subdirectory (contains album dirs, not audio files)
                if sub.name.isdigit() and len(sub.name) == 4:
                    # Year directory — collect album dirs inside it
                    album_dirs.extend(
                        sorted(
                            [
                                d
                                for d in sub.iterdir()
                                if d.is_dir() and not d.name.startswith(".")
                            ]
                        )
                    )
                else:
                    album_dirs.append(sub)
        return album_dirs

    def _indexed_album_path_is_live(self, path: str) -> bool:
        """Whether an album indexed at ``path`` still has audio on disk.

        An unreadable folder counts as live so that its row is never taken over.
        """
        album_dir = Path(path)
        try:
            if not album_dir.is_dir():
                live = False
            else:
                audio_files, _latest_mtime = self._scan_album_tree(album_dir)
                live = bool(audio_files)
        except OSError:
            return True
        # Its audio may be on a missing library volume: keep the row where it is.
        return live or bool(self.volume_guard.missing())

    def _iter_album_audio_files(self, album_dir: Path) -> list[Path]:
        all_audio, _latest_mtime = self._scan_album_tree(album_dir)
        return all_audio

    def _album_tree_mtime(self, album_dir: Path) -> float:
        _all_audio, latest_mtime = self._scan_album_tree(album_dir)
        return latest_mtime

    def sync_artist_dirs(self, artist_name: str, artist_dirs: list[Path]) -> int:
        artist_dirs = [d for d in artist_dirs if not self._is_internal_path(d)]
        if not artist_dirs:
            return 0
        with _artist_sync_lock(artist_name):
            return self._sync_artist_dirs_unlocked(artist_name, artist_dirs)

    def refresh_artist_summary(self, artist_name: str, artist_dirs: list[Path]) -> None:
        with _artist_sync_lock(artist_name):
            self._refresh_artist_summary_unlocked(artist_name, artist_dirs)

    def _refresh_artist_summary_unlocked(
        self, artist_name: str, artist_dirs: list[Path]
    ) -> None:
        if not artist_dirs:
            return

        primary_dir = artist_dirs[0]
        primary_folder = primary_dir.name
        existing = get_library_artist(artist_name)
        canonical = existing["name"] if existing else artist_name

        has_photo = int(
            any((d / name).exists() for d in artist_dirs for name in PHOTO_NAMES)
        )

        all_albums = get_library_albums(canonical)
        db_track_count = sum(a.get("track_count", 0) for a in all_albums)
        db_total_size = sum(a.get("total_size", 0) for a in all_albums)
        db_formats: Counter = Counter()
        for album in all_albums:
            for fmt in _album_formats(album):
                db_formats[fmt] += 1

        formats_list = sorted(db_formats.keys())
        primary_format = db_formats.most_common(1)[0][0] if db_formats else None
        dir_mtimes = [d.stat().st_mtime for d in artist_dirs if d.exists()]
        artist_entity_uid = (
            entity_uid_for(existing, "entity_uid")
            if existing
            else canonical_entity_uid(primary_folder)
        )
        if artist_entity_uid is None:
            artist_entity_uid = build_artist_entity_uid(
                name=canonical,
                mbid=existing.get("mbid") if existing else None,
            )

        upsert_artist(
            {
                "name": canonical,
                "entity_uid": artist_entity_uid,
                "folder_name": primary_folder,
                "album_count": len(all_albums),
                "track_count": db_track_count,
                "total_size": db_total_size,
                "formats": formats_list,
                "primary_format": primary_format,
                "has_photo": has_photo,
                "dir_mtime": max(dir_mtimes) if dir_mtimes else None,
            }
        )
        if has_photo:
            queue_artwork_materialization(
                ArtworkAsset("artist-photo", str(artist_entity_uid)),
                reason="library-sync",
            )
        if any((directory / "background.jpg").is_file() for directory in artist_dirs):
            queue_artwork_materialization(
                ArtworkAsset("artist-background", str(artist_entity_uid)),
                reason="library-sync",
            )

    def _sync_artist_dirs_unlocked(
        self, artist_name: str, artist_dirs: list[Path]
    ) -> int:
        """Sync one or more folders that all belong to the same canonical artist."""
        primary_dir = artist_dirs[0]
        primary_folder = primary_dir.name

        # Ensure artist exists in DB; use exact DB name for FK consistency
        existing = get_library_artist(artist_name)
        if existing:
            artist_name = existing["name"]
        else:
            artist_name = upsert_artist(
                {
                    "name": artist_name,
                    "entity_uid": canonical_entity_uid(primary_folder),
                    "folder_name": primary_folder,
                    "album_count": 0,
                    "track_count": 0,
                    "total_size": 0,
                    "formats": [],
                    "dir_mtime": primary_dir.stat().st_mtime,
                }
            )

        # Collect album dirs from ALL folders for this artist
        album_dirs = self._album_dirs(artist_dirs)

        # Get existing albums for this artist to detect deletions
        existing_albums = get_library_albums(artist_name)
        existing_paths = {a["path"] for a in existing_albums}

        total_tracks = 0
        synced_paths = set()
        sync_failures = 0
        duplicate_albums = 0

        for album_dir in album_dirs:
            try:
                album_path = str(album_dir)

                existing_album = next(
                    (a for a in existing_albums if a["path"] == album_path), None
                )
                audio_files, tree_mtime = self._scan_album_tree(album_dir)
                actual_track_count = len(audio_files)

                if actual_track_count == 0:
                    result = self._sync_album_unlocked(
                        album_dir,
                        artist_name,
                        audio_files=audio_files,
                        tree_mtime=tree_mtime,
                    )
                    total_tracks += result["track_count"]
                    synced_paths.add(album_path)
                    continue

                dir_mtime = existing_album.get("dir_mtime") if existing_album else None
                if (
                    existing_album
                    and isinstance(dir_mtime, (int, float))
                    and dir_mtime >= tree_mtime
                    and existing_album.get("track_count", 0) == actual_track_count
                ):
                    # Self-heal: the denormalized track_count on library_albums
                    # can drift from the actual library_tracks rows (historically
                    # caused by sync_album crashing mid-insert). If the album
                    # row claims N tracks but fewer rows exist in library_tracks,
                    # force a full sync instead of trusting the counter.
                    actual_row_count = get_album_track_count(existing_album["id"])
                    if actual_row_count == actual_track_count:
                        total_tracks += existing_album.get("track_count", 0)
                        synced_paths.add(album_path)
                        continue

                result = self._sync_album_unlocked(
                    album_dir,
                    artist_name,
                    audio_files=audio_files,
                    tree_mtime=tree_mtime,
                )
                total_tracks += result["track_count"]
                synced_paths.add(album_path)

            except LibraryAlbumIdentityConflict as conflict:
                # A second live copy of an indexed album: leave it unindexed
                # until the copies are consolidated, without failing the pass.
                duplicate_albums += 1
                log.warning(
                    "Skipping album folder %s: album %d is already indexed at %s",
                    album_dir.name,
                    conflict.existing_album_id,
                    conflict.existing_path,
                )
            except Exception:
                sync_failures += 1
                log.exception("Failed to sync album %s", album_dir.name)

        # Remove deleted albums
        if sync_failures:
            log.warning(
                "Skipping deletion of existing albums for %s because %d album syncs failed",
                artist_name,
                sync_failures,
            )
        elif duplicate_albums:
            # The indexed copy may live in a folder this pass did not scan.
            log.warning(
                "Skipping deletion of existing albums for %s because %d album "
                "folders duplicate indexed albums",
                artist_name,
                duplicate_albums,
            )
        elif not album_dirs and existing_paths:
            log.warning(
                "Skipping deletion of existing albums for %s because scan found no album directories",
                artist_name,
            )
        else:
            stale_paths = existing_paths - synced_paths
            if stale_paths and self.volume_guard.missing():
                self.volume_guard.skipped += len(stale_paths)
                log.debug(
                    "Kept %d absent albums of %s while library volumes are missing",
                    len(stale_paths),
                    artist_name,
                )
            else:
                for path in stale_paths:
                    delete_album(path)

        self._refresh_artist_summary_unlocked(artist_name, artist_dirs)

        return total_tracks

    def sync_album(
        self,
        album_dir: Path,
        artist_name: str,
        *,
        audio_files: list[Path] | None = None,
        tree_mtime: float | None = None,
    ) -> dict:
        if self._is_internal_path(album_dir):
            return {"skipped": "internal_path", "album_id": None}
        with _artist_sync_lock(artist_name):
            result = self._sync_album_unlocked(
                album_dir,
                artist_name,
                audio_files=audio_files,
                tree_mtime=tree_mtime,
            )
            try:
                self._refresh_artist_summary_unlocked(
                    artist_name, [_album_artist_root(album_dir)]
                )
            except Exception:
                log.warning(
                    "Failed to refresh artist summary after syncing %s",
                    album_dir,
                    exc_info=True,
                )
            return result

    def prepare_album_sync(self, album_dir: Path, artist_name: str) -> dict:
        """Compile the normal scanner payload without changing the library index."""
        if self._is_internal_path(album_dir):
            return {"skipped": "internal_path", "album_id": None}
        with _artist_sync_lock(artist_name):
            return self._sync_album_unlocked(album_dir, artist_name, prepare_only=True)

    def _sync_album_unlocked(
        self,
        album_dir: Path,
        artist_name: str,
        *,
        audio_files: list[Path] | None = None,
        tree_mtime: float | None = None,
        prepare_only: bool = False,
    ) -> dict:
        artist_root = _album_artist_root(album_dir)

        if audio_files is None or tree_mtime is None:
            audio_files, scanned_mtime = self._scan_album_tree(album_dir)
            if tree_mtime is None:
                tree_mtime = scanned_mtime

        # Get existing tracks for this album to reuse data for unchanged files
        existing_album_id = get_album_id_by_path(str(album_dir))

        if not audio_files:
            if prepare_only:
                return {"skipped": "empty_audio_scan", "album_id": existing_album_id}
            indexed_track_count = (
                get_album_track_count(existing_album_id) if existing_album_id else 0
            )
            if (
                existing_album_id
                and indexed_track_count == 0
                and self.volume_guard.missing()
            ):
                # Its audio may sit on the missing volume of a split folder.
                self.volume_guard.skipped += 1
            elif existing_album_id and indexed_track_count == 0:
                log.info(
                    "Removing empty album index for sidecar-only directory %s",
                    album_dir,
                )
                delete_album(str(album_dir))
                existing_album_id = None
            elif existing_album_id:
                log.warning(
                    "Preserving album %s after an empty filesystem scan because "
                    "%d indexed tracks remain",
                    album_dir,
                    indexed_track_count,
                )

            return {
                "album_id": existing_album_id,
                "track_count": indexed_track_count,
                "total_size": 0,
                "formats": [],
                "native_scan_payload_shadow": None,
                "native_scan_payload_used": False,
            }

        existing_tracks_by_path: dict[str, dict] = {}
        if existing_album_id:
            existing_tracks_by_path = get_tracks_by_album_id(existing_album_id)

        total_size = 0
        total_duration = 0.0
        formats: Counter = Counter()
        year = None
        genre = None
        mb_albumid = None
        tag_album = None
        track_data_list = []
        album_entity_uid = canonical_entity_uid(album_dir.name)
        native_info_by_path = (
            _read_audio_info_batch_native(album_dir, self.extensions)
            if audio_files
            else {}
        )

        for f in audio_files:
            fpath = str(f)
            native_info = _native_info_for_path(native_info_by_path, f)
            fstat = f.stat()
            total_size += fstat.st_size
            ext = f.suffix.lower()
            fmt = ext.lstrip(".")
            formats[fmt] += 1

            # Check if file is unchanged — reuse existing DB row
            existing = existing_tracks_by_path.get(fpath)
            if not prepare_only and existing and existing.get("updated_at"):
                try:
                    stored_dt = to_datetime(existing["updated_at"])
                    stored_ts = stored_dt.timestamp() if stored_dt else 0.0
                    if stored_ts and fstat.st_mtime <= stored_ts:
                        duration = existing.get("duration") or 0.0
                        bitrate = existing.get("bitrate")
                        sample_rate = existing.get("sample_rate")
                        bit_depth = existing.get("bit_depth")
                        if (
                            not duration
                            or bitrate in (None, 0)
                            or sample_rate in (None, 0)
                            or (
                                fmt in {"flac", "wav", "alac"}
                                and bit_depth in (None, 0)
                            )
                        ):
                            (
                                scanned_duration,
                                scanned_bitrate,
                                scanned_sample_rate,
                                scanned_bit_depth,
                            ) = _read_audio_info(
                                f,
                                fmt,
                                native_info=native_info,
                            )
                            duration = duration or scanned_duration
                            bitrate = bitrate or scanned_bitrate or None
                            sample_rate = sample_rate or scanned_sample_rate or None
                            bit_depth = bit_depth or scanned_bit_depth or None
                        total_duration += duration
                        if not year and existing.get("year"):
                            year = existing["year"]
                        if not genre and existing.get("genre"):
                            genre = existing["genre"]
                        if not mb_albumid and existing.get("musicbrainz_albumid"):
                            mb_albumid = existing["musicbrainz_albumid"]
                        if not tag_album and existing.get("album"):
                            tag_album = existing["album"]
                        track_data_list.append(
                            {
                                "artist": existing["artist"],
                                "album": existing["album"],
                                "entity_uid": entity_uid_for(existing, "entity_uid"),
                                "filename": existing["filename"],
                                "title": existing.get("title"),
                                "track_number": existing.get("track_number"),
                                "disc_number": existing.get("disc_number", 1),
                                "format": fmt,
                                "bitrate": bitrate,
                                "sample_rate": sample_rate,
                                "bit_depth": bit_depth,
                                "duration": duration,
                                "size": fstat.st_size,
                                "smart_mix_source_revision": smart_mix_source_revision_from_stat(
                                    fstat
                                ),
                                "year": existing.get("year"),
                                "genre": existing.get("genre"),
                                "albumartist": existing.get("albumartist"),
                                "musicbrainz_albumid": existing.get(
                                    "musicbrainz_albumid"
                                ),
                                "musicbrainz_trackid": existing.get(
                                    "musicbrainz_trackid"
                                ),
                                "audio_fingerprint": existing.get("audio_fingerprint"),
                                "audio_fingerprint_source": existing.get(
                                    "audio_fingerprint_source"
                                ),
                                "path": fpath,
                            }
                        )
                        continue
                except (ValueError, OSError, TypeError):
                    pass

            # New or changed file — read tags + technical audio info
            mf = None
            if native_info is None:
                try:
                    mf = getattr(mutagen, "File")(f)
                except Exception:
                    mf = None

            duration, bitrate, sample_rate, bit_depth = _read_audio_info(
                f,
                fmt,
                mf,
                native_info=native_info,
            )

            total_duration += duration

            tags = read_tags(f)
            if not year and tags.get("date"):
                year = (
                    tags["date"][:4]
                    if len(tags.get("date", "")) >= 4
                    else tags.get("date")
                )
            if not genre:
                genre = tags.get("genre")
            if not mb_albumid:
                mb_albumid = tags.get("musicbrainz_albumid")
            if not tag_album and tags.get("album"):
                tag_album = tags["album"]

            track_data_list.append(
                {
                    "artist": tags.get("artist") or artist_name,
                    "album": tags.get("album") or album_dir.name,
                    "entity_uid": canonical_entity_uid(f.stem),
                    "filename": f.name,
                    "title": tags.get("title"),
                    "track_number": _parse_int(tags.get("tracknumber")),
                    "disc_number": _parse_int(tags.get("discnumber"), 1),
                    "format": fmt,
                    "bitrate": bitrate,
                    "sample_rate": sample_rate or None,
                    "bit_depth": bit_depth or None,
                    "duration": duration,
                    "size": fstat.st_size,
                    "smart_mix_source_revision": smart_mix_source_revision_from_stat(
                        fstat
                    ),
                    "year": tags.get("date", "")[:4] if tags.get("date") else None,
                    "genre": tags.get("genre"),
                    "albumartist": tags.get("albumartist"),
                    "musicbrainz_albumid": tags.get("musicbrainz_albumid"),
                    "musicbrainz_trackid": tags.get("musicbrainz_trackid"),
                    "audio_fingerprint": None,
                    "audio_fingerprint_source": None,
                    "path": fpath,
                }
            )

        album_name = (
            tag_album
            or (track_data_list[0]["album"] if track_data_list else None)
            or album_dir.name
        )

        # Detect cover — check files on disk first, then embedded in audio
        has_cover = int(any((album_dir / name).exists() for name in COVER_NAMES))
        if not has_cover and audio_files:
            try:
                first = getattr(mutagen, "File")(audio_files[0])
                if first:
                    if hasattr(first, "pictures") and first.pictures:
                        has_cover = 1
                    elif hasattr(first, "tags") and first.tags:
                        if any(
                            isinstance(k, str) and k.startswith("APIC")
                            for k in first.tags
                        ):
                            has_cover = 1
                        # MP4/M4A embedded covers use the "covr" atom
                        elif "covr" in first.tags:
                            has_cover = 1
            except Exception:
                pass

        formats_list = sorted(formats.keys())

        artist_payload = {
            "name": artist_name,
            "entity_uid": canonical_entity_uid(artist_root.name),
            "folder_name": artist_root.name,
            "album_count": 0,
            "track_count": 0,
            "total_size": 0,
            "formats": [],
            "dir_mtime": artist_root.stat().st_mtime,
        }
        album_payload = {
            "name": album_name,
            "entity_uid": album_entity_uid,
            "path": str(album_dir),
            "track_count": len(track_data_list),
            "total_size": total_size,
            "total_duration": total_duration,
            "formats": formats_list,
            "year": year,
            "genre": genre,
            "has_cover": has_cover,
            "musicbrainz_albumid": mb_albumid,
            "tag_album": tag_album,
            "dir_mtime": tree_mtime,
        }

        native_payload_shadow = None
        native_payload_used = False
        try:
            from crate.native_scan import (
                adopt_native_album_projection,
                maybe_prepare_native_album_payload,
            )

            native_payload_result = maybe_prepare_native_album_payload(
                album_dir,
                artist_name,
                album_payload,
                track_data_list,
                self.extensions,
                self.config,
            )
            if native_payload_result:
                native_payload_shadow = native_payload_result["summary"]
                native_payload_shadow["used_for_upsert"] = False
                if (
                    native_payload_result.get("prefer")
                    and native_payload_shadow.get("ok", False)
                    and native_payload_result.get("projection")
                ):
                    album_payload, track_data_list = adopt_native_album_projection(
                        album_payload,
                        native_payload_result["projection"],
                    )
                    total_size = int(album_payload.get("total_size") or 0)
                    total_duration = float(album_payload.get("total_duration") or 0.0)
                    formats_list = list(album_payload.get("formats") or [])
                    native_payload_shadow["used_for_upsert"] = True
                    native_payload_used = True
            if native_payload_shadow and not native_payload_shadow.get("ok", False):
                log.warning(
                    "Native album payload shadow mismatch for %s: %s",
                    album_dir,
                    native_payload_shadow,
                )
        except Exception:
            log.debug(
                "Failed to run native album payload shadow compare for %s",
                album_dir,
                exc_info=True,
            )

        if prepare_only:
            return {
                "artist_payload": artist_payload,
                "album_payload": album_payload,
                "track_payloads": track_data_list,
                "has_cover": bool(has_cover),
            }

        _, album_id, persisted_album_entity_uid, synced_paths = upsert_scanned_album(
            artist_payload=artist_payload,
            album_payload=album_payload,
            track_payloads=track_data_list,
            indexed_album_path_is_live=self._indexed_album_path_is_live,
        )
        if has_cover:
            queue_artwork_materialization(
                ArtworkAsset("album-cover", persisted_album_entity_uid),
                reason="library-sync",
            )

        # Remove deleted tracks
        stale_track_paths = set(existing_tracks_by_path.keys()) - synced_paths
        if album_id != existing_album_id:
            # The row was adopted from another path (a moved folder): drop the
            # tracks it still indexes there whose files are gone.
            stale_track_paths |= {
                old_path
                for old_path in set(get_tracks_by_album_id(album_id)) - synced_paths
                if not Path(old_path).exists()
            }
        if stale_track_paths and self.volume_guard.missing():
            self.volume_guard.skipped += len(stale_track_paths)
            log.debug(
                "Kept %d absent tracks of %s while library volumes are missing",
                len(stale_track_paths),
                album_dir,
            )
            stale_track_paths = set()
        for old_path in stale_track_paths:
            delete_track_by_path(old_path)

        return {
            "album_id": album_id,
            "track_count": len(track_data_list),
            "total_size": total_size,
            "formats": formats_list,
            "native_scan_payload_shadow": native_payload_shadow,
            "native_scan_payload_used": native_payload_used,
        }

    def _canonical_artist_name(self, artist_dir: Path, fallback: str) -> str:
        """Return the canonical artist name from audio tags, falling back to folder name."""
        for sub in artist_dir.iterdir():
            if not sub.is_dir() or sub.name.startswith("."):
                continue
            # Handle year subdirectories (Artist/Year/Album)
            dirs_to_check = [sub]
            if sub.name.isdigit() and len(sub.name) == 4:
                dirs_to_check = [d for d in sub.iterdir() if d.is_dir()]
            for album_dir in dirs_to_check:
                for f in album_dir.iterdir():
                    if f.is_file() and f.suffix.lower() in self.extensions:
                        try:
                            tags = read_tags(f)
                            name = tags.get("albumartist") or tags.get("artist")
                            if name and name.strip():
                                return name.strip()
                        except Exception:
                            pass
        return fallback

    def _merge_duplicate_artists(self) -> int:
        """Merge artists with same normalized name into one canonical entry."""
        merged = 0
        all_artists = get_all_artist_names_and_counts()

        # Group by normalized key
        groups: dict[str, list[dict]] = {}
        for row in all_artists:
            key = normalize_key(row["name"])
            groups.setdefault(key, []).append(dict(row))

        for key, artists in groups.items():
            if len(artists) < 2:
                continue
            # Sort: most albums first, then most tracks
            artists.sort(
                key=lambda a: (a["album_count"], a["track_count"]), reverse=True
            )
            keep = artists[0]["name"]
            for other in artists[1:]:
                discard = other["name"]
                try:
                    run_artist_deletion(
                        discard, lambda: merge_artist_into(discard, keep)
                    )
                except ArtistIdentityChangedError:
                    log.info(
                        "Skipped duplicate artist merge for stale identity '%s'",
                        discard,
                    )
                    continue
                merged += 1
                log.info("Merged duplicate artist '%s' into '%s'", discard, keep)

        return merged

    def remove_stale(self) -> int:
        """Drop rows whose folders are gone; ``volume_guard.skipped`` counts kept ones."""
        self.volume_guard.reset()
        removed = 0
        artists, _ = get_library_artists(per_page=100000, include_internal=True)
        # Checked once per batch: a marker stat per row would cost a network
        # round trip each on a remote volume.
        volumes_missing = bool(self.volume_guard.missing())

        # Build set of canonical artist names (those with albums) and their claimed folders
        canonical_folders = set()
        for row in artists:
            if row.get("folder_name") and row["album_count"] > 0:
                canonical_folders.add(row["folder_name"])

        for row in artists:
            if row["name"].startswith(".") or (row.get("folder_name") or "").startswith(
                "."
            ):
                if self._delete_artist_if_current(row["name"]):
                    removed += 1
                    log.info("Removed internal library artist row: %s", row["name"])
                continue

            # Remove empty entries whose name is a folder name already owned by a canonical artist
            # e.g. "ModelActriz" (0 albums) when "Model/Actriz" (folder_name=ModelActriz) exists with albums
            if row["album_count"] == 0 and row["track_count"] == 0:
                # Check if this artist's name matches a folder that belongs to a canonical artist
                if row["name"] in canonical_folders:
                    if self._delete_artist_if_current(row["name"]):
                        removed += 1
                        log.info(
                            "Removed duplicate artist: %s (folder claimed by canonical entry)",
                            row["name"],
                        )
                    continue
                # Also check if a folder with this name resolves to a canonical artist via tags
                folder_dir = self.library_path / row["name"]
                if folder_dir.is_dir():
                    canonical = self._canonical_artist_name(folder_dir, row["name"])
                    if canonical != row["name"] and get_library_artist(canonical):
                        if self._delete_artist_if_current(row["name"]):
                            removed += 1
                            log.info(
                                "Removed duplicate artist: %s (canonical name is %s)",
                                row["name"],
                                canonical,
                            )
                        continue

            # Use folder_name to locate the directory; fall back to name for legacy rows
            dir_name = row.get("folder_name") or row["name"]
            artist_dir = self.library_path / dir_name
            if not artist_dir.is_dir():
                # Also check if any album paths still exist
                album_paths = get_album_paths_for_artist(row["name"])
                if any(Path(p).is_dir() for p in album_paths):
                    continue
                if volumes_missing:
                    self.volume_guard.skipped += 1
                    continue
                if self._delete_artist_if_current(row["name"]):
                    removed += 1
                    log.info("Removed stale artist: %s", row["name"])

        albums = get_all_album_paths()
        volumes_missing = bool(self.volume_guard.missing())

        for row in albums:
            try:
                relative_album_path = (
                    Path(row["path"])
                    .resolve(strict=False)
                    .relative_to(self.library_path.resolve(strict=False))
                )
            except ValueError:
                relative_album_path = None
            if relative_album_path and any(
                part.startswith(".") for part in relative_album_path.parts
            ):
                delete_album(row["path"])
                log.info("Removed internal library album row: %s", row["path"])
                continue
            if not Path(row["path"]).is_dir():
                if volumes_missing:
                    self.volume_guard.skipped += 1
                    continue
                delete_album(row["path"])
                log.info("Removed stale album: %s", row["path"])

        return removed

    @staticmethod
    def _delete_artist_if_current(name: str) -> bool:
        try:
            delete_artist(name)
        except ArtistIdentityChangedError:
            log.info("Skipped stale artist removal for changed identity '%s'", name)
            return False
        return True


def _parse_int(val, default=None):
    if val is None:
        return default
    try:
        # Handle "1/12" format
        return int(str(val).split("/")[0])
    except (ValueError, TypeError):
        return default
