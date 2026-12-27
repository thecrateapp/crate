"""Tests for crate.library_sync — filesystem-to-DB synchronization."""

import logging
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from crate.entity_ids import artist_entity_uid
from crate.smart_mix.source import smart_mix_source_revision


ALBUM_ENTITY_UID = "22222222-2222-5222-8222-222222222222"


def _create_test_library(base: Path):
    """Create a minimal test music library structure."""
    # Artist 1
    artist1 = base / "Artist One"
    album1 = artist1 / "Album A"
    album1.mkdir(parents=True)
    (album1 / "01 - Track.flac").write_bytes(b"\x00" * 1024)
    (album1 / "02 - Track.flac").write_bytes(b"\x00" * 1024)

    album2 = artist1 / "Album B"
    album2.mkdir(parents=True)
    (album2 / "01 - Song.mp3").write_bytes(b"\x00" * 512)

    # Artist 2
    artist2 = base / "Artist Two"
    album3 = artist2 / "Album C"
    album3.mkdir(parents=True)
    (album3 / "track1.flac").write_bytes(b"\x00" * 2048)

    return base


def _stored_album_mtimes(artist_dir: Path) -> dict[str, float]:
    return {
        str(album): max(
            [album.stat().st_mtime]
            + [path.stat().st_mtime for path in album.rglob("*")]
        )
        + 1
        for album in artist_dir.iterdir()
        if album.is_dir()
    }


def _fake_upsert_scanned_album(
    *,
    artist_payload: dict,
    album_payload: dict,
    track_payloads: list[dict],
    indexed_album_path_is_live=None,
):
    return (
        artist_payload["name"],
        1,
        ALBUM_ENTITY_UID,
        {track["path"] for track in track_payloads},
    )


def _fake_upsert_artist(payload: dict):
    return payload["name"]


class TestLibrarySyncFullSync:
    @pytest.fixture(autouse=True)
    def _no_indexed_album_paths(self):
        with patch("crate.library_sync.get_all_album_paths", return_value=[]):
            yield

    def test_full_sync_discovers_artists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = _create_test_library(Path(tmpdir))
            (lib / "Artist One" / "artist.jpg").write_bytes(b"photo")
            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac", ".mp3"],
            }

            # Mock all DB calls
            with (
                patch("crate.library_sync.get_library_artist", return_value=None),
                patch("crate.library_sync.get_library_albums", return_value=[]),
                patch("crate.library_sync.get_library_artists", return_value=([], 0)),
                patch("crate.library_sync.get_album_dir_mtimes", return_value={}),
                patch(
                    "crate.library_sync.upsert_artist", side_effect=_fake_upsert_artist
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch("crate.library_sync.delete_artist"),
                patch("crate.library_sync.delete_album"),
                patch("crate.library_sync.mutagen.File", return_value=None),
                patch("crate.library_sync.read_tags", return_value={}),
                patch("crate.library_sync.queue_artwork_materialization") as mock_queue,
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                result = sync.full_sync()

                assert result["artists_added"] == 2
                # 3 albums total
                assert mock_upsert_scanned.call_count == 3
                assert (
                    sum(
                        len(call.kwargs["track_payloads"])
                        for call in mock_upsert_scanned.call_args_list
                    )
                    == 4
                )
                assert any(
                    call.args[0].kind == "artist-photo"
                    and call.args[0].entity_key
                    == str(artist_entity_uid(name="Artist One"))
                    and call.kwargs == {"reason": "library-sync"}
                    for call in mock_queue.call_args_list
                )

    def test_full_sync_skips_unchanged_artists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = _create_test_library(Path(tmpdir))
            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac", ".mp3"],
            }

            artist_dir = lib / "Artist One"
            dir_mtime = artist_dir.stat().st_mtime

            existing_artist = {
                "name": "Artist One",
                "album_count": 2,
                "track_count": 3,
                "total_size": 2560,
                "dir_mtime": dir_mtime + 1,  # Newer than actual = unchanged
                "formats": ["flac", "mp3"],
                "primary_format": "flac",
                "has_photo": 0,
            }

            def mock_get_artist(name):
                if name == "Artist One":
                    return existing_artist
                return None

            with (
                patch(
                    "crate.library_sync.get_library_artist", side_effect=mock_get_artist
                ),
                patch("crate.library_sync.get_library_albums", return_value=[]),
                patch(
                    "crate.library_sync.get_library_artists",
                    return_value=([existing_artist], 1),
                ),
                patch(
                    "crate.library_sync.get_album_dir_mtimes",
                    return_value=_stored_album_mtimes(artist_dir),
                ),
                patch(
                    "crate.library_sync.upsert_artist", side_effect=_fake_upsert_artist
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch("crate.library_sync.delete_artist"),
                patch("crate.library_sync.delete_album"),
                patch("crate.library_sync.mutagen.File", return_value=None),
                patch("crate.library_sync.read_tags", return_value={}),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                result = sync.full_sync()

                # Artist One was skipped, Artist Two was added
                assert result["artists_added"] == 1
                assert mock_upsert_scanned.call_count == 1

    def test_full_sync_rescans_an_artist_whose_file_was_overwritten(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = _create_test_library(Path(tmpdir))
            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac", ".mp3"],
            }
            artist_dir = lib / "Artist One"
            stored_mtimes = _stored_album_mtimes(artist_dir)
            artist_mtime = artist_dir.stat().st_mtime
            replaced = artist_dir / "Album A" / "01 - Track.flac"
            replaced.write_bytes(b"\x01" * 2048)
            stored_at = stored_mtimes[str(artist_dir / "Album A")]
            os.utime(replaced, (stored_at + 10, stored_at + 10))
            os.utime(artist_dir, (artist_mtime, artist_mtime))
            existing_artist = {
                "name": "Artist One",
                "album_count": 2,
                "track_count": 3,
                "total_size": 2560,
                "dir_mtime": artist_mtime + 1,
                "formats": ["flac", "mp3"],
                "primary_format": "flac",
                "has_photo": 0,
            }

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    side_effect=lambda name: (
                        existing_artist if name == "Artist One" else None
                    ),
                ),
                patch("crate.library_sync.get_library_albums", return_value=[]),
                patch(
                    "crate.library_sync.get_library_artists",
                    return_value=([existing_artist], 1),
                ),
                patch(
                    "crate.library_sync.get_album_dir_mtimes",
                    return_value=stored_mtimes,
                ),
                patch(
                    "crate.library_sync.upsert_artist", side_effect=_fake_upsert_artist
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch("crate.library_sync.delete_artist"),
                patch("crate.library_sync.delete_album"),
                patch("crate.library_sync.mutagen.File", return_value=None),
                patch("crate.library_sync.read_tags", return_value={}),
            ):
                from crate.library_sync import LibrarySync

                LibrarySync(config).full_sync()

            payloads = [
                track
                for call in mock_upsert_scanned.call_args_list
                for track in call.kwargs["track_payloads"]
            ]
            [rescanned] = [
                track for track in payloads if track["path"] == str(replaced)
            ]
            assert rescanned["smart_mix_source_revision"] == (
                smart_mix_source_revision(replaced)
            )


class TestSyncAlbum:
    @pytest.fixture(autouse=True)
    def _isolate_artwork_task_queue(self):
        with patch("crate.library_sync.queue_artwork_materialization"):
            yield

    def test_sync_album_preserves_existing_quality_metadata_for_unchanged_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "Album"
            album_dir.mkdir(parents=True)
            track_path = album_dir / "01.flac"
            track_path.write_bytes(b"\x00" * 1024)

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            existing_track = {
                "artist": "Artist",
                "album": "Album",
                "entity_uid": "track-entity-1",
                "filename": "01.flac",
                "title": "Track",
                "track_number": 1,
                "disc_number": 1,
                "bitrate": 1411,
                "sample_rate": 44100,
                "bit_depth": 16,
                "duration": 240.0,
                "year": "2024",
                "genre": "Rock",
                "albumartist": "Artist",
                "musicbrainz_albumid": None,
                "musicbrainz_trackid": None,
                "audio_fingerprint": None,
                "audio_fingerprint_source": None,
                "updated_at": datetime.now(UTC).isoformat(),
            }

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=1),
                patch(
                    "crate.library_sync.get_tracks_by_album_id",
                    return_value={str(track_path): existing_track},
                ),
                patch("crate.library_sync.delete_track_by_path"),
                patch(
                    "crate.library_sync.read_tags",
                    return_value={
                        "artist": "Artist",
                        "albumartist": "Artist",
                        "album": "Album",
                        "title": "Track",
                    },
                ),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                sync.sync_album(album_dir, "Artist")

                payload = mock_upsert_scanned.call_args.kwargs["track_payloads"][0]
                assert payload["sample_rate"] == 44100
                assert payload["bit_depth"] == 16
                assert payload["smart_mix_source_revision"] == (
                    smart_mix_source_revision(track_path)
                )

    def test_sync_album_reads_tracks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "Album"
            album_dir.mkdir(parents=True)
            (album_dir / "01.flac").write_bytes(b"\x00" * 1024)
            (album_dir / "02.flac").write_bytes(b"\x00" * 2048)
            (album_dir / "cover.jpg").write_bytes(b"cover")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            mock_mf = MagicMock()
            mock_mf.info.length = 240.0
            mock_mf.info.bitrate = 320000

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch("crate.library_sync.mutagen.File", return_value=mock_mf),
                patch(
                    "crate.library_sync.read_tags",
                    return_value={
                        "artist": "Artist",
                        "album": "Album",
                        "title": "Track",
                    },
                ),
                patch("crate.library_sync.queue_artwork_materialization") as mock_queue,
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                result = sync.sync_album(album_dir, "Artist")

                assert result["track_count"] == 2
                assert result["total_size"] == 3072
                assert "flac" in result["formats"]
                assert len(mock_upsert_scanned.call_args.kwargs["track_payloads"]) == 2
                payloads = mock_upsert_scanned.call_args.kwargs["track_payloads"]
                assert {
                    payload["path"]: payload["smart_mix_source_revision"]
                    for payload in payloads
                } == {
                    str(album_dir / name): smart_mix_source_revision(album_dir / name)
                    for name in ("01.flac", "02.flac")
                }
                queued_asset = mock_queue.call_args.args[0]
                assert queued_asset.kind == "album-cover"
                assert queued_asset.entity_key == ALBUM_ENTITY_UID
                assert mock_queue.call_args.kwargs == {"reason": "library-sync"}

    def test_sync_album_ignores_sidecar_only_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "album-uid"
            album_dir.mkdir(parents=True)
            (album_dir / "cover.jpg").write_bytes(b"cover")
            (album_dir / "album.json").write_text("{}")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            from crate.library_sync import LibrarySync

            with (
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.upsert_scanned_album") as mock_upsert,
                patch.object(
                    LibrarySync, "_refresh_artist_summary_unlocked"
                ) as mock_refresh,
                patch("crate.library_sync.delete_album") as mock_delete,
            ):
                result = LibrarySync(config).sync_album(album_dir, "Artist")

            assert result["album_id"] is None
            assert result["track_count"] == 0
            mock_upsert.assert_not_called()
            mock_delete.assert_not_called()
            mock_refresh.assert_called_once()

    def test_sync_album_refreshes_artist_summary_after_album_upsert(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "Album"
            album_dir.mkdir(parents=True)
            (album_dir / "01.flac").write_bytes(b"\x00" * 1024)
            (album_dir / "02.flac").write_bytes(b"\x00" * 2048)

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            mock_mf = MagicMock()
            mock_mf.info.length = 240.0
            mock_mf.info.bitrate = 320000
            captured: dict[str, object] = {}

            def _capture_artist(payload: dict):
                captured.update(payload)
                return payload["name"]

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={
                        "name": "Artist",
                        "entity_uid": "11111111-1111-5111-8111-111111111111",
                    },
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ),
                patch(
                    "crate.library_sync.get_library_albums",
                    return_value=[
                        {
                            "id": 1,
                            "track_count": 2,
                            "total_size": 3072,
                            "formats": ["flac"],
                        }
                    ],
                ),
                patch("crate.library_sync.upsert_artist", side_effect=_capture_artist),
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch("crate.library_sync.mutagen.File", return_value=mock_mf),
                patch(
                    "crate.library_sync.read_tags",
                    return_value={
                        "artist": "Artist",
                        "album": "Album",
                        "title": "Track",
                    },
                ),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                result = sync.sync_album(album_dir, "Artist")

                assert result["track_count"] == 2
                assert captured["album_count"] == 1
                assert captured["track_count"] == 2
                assert captured["total_size"] == 3072
                assert captured["formats"] == ["flac"]
                assert captured["primary_format"] == "flac"

    def test_sync_album_uses_native_quality_batch_for_new_tracks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "Album"
            album_dir.mkdir(parents=True)
            track_path = album_dir / "01.flac"
            track_path.write_bytes(b"\x00" * 1024)
            (album_dir / "cover.jpg").write_bytes(b"cover")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }
            native_quality = {
                "tracks": [
                    {
                        "path": str(track_path),
                        "ok": True,
                        "duration": 123.5,
                        "bitrate": 1411000,
                        "sample_rate": 96000,
                        "bit_depth": 24,
                    }
                ],
            }

            with (
                patch(
                    "crate.crate_cli.run_quality", return_value=native_quality
                ) as mock_quality,
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch(
                    "crate.library_sync.mutagen.File",
                    side_effect=AssertionError("mutagen info should not be needed"),
                ),
                patch(
                    "crate.library_sync.read_tags",
                    return_value={
                        "artist": "Artist",
                        "albumartist": "Artist",
                        "album": "Album",
                        "title": "Track",
                    },
                ),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                sync.sync_album(album_dir, "Artist")

                mock_quality.assert_called_once_with(
                    directory=str(album_dir), extensions="flac"
                )
                payload = mock_upsert_scanned.call_args.kwargs["track_payloads"][0]
                assert payload["duration"] == 123.5
                assert payload["bitrate"] == 1411000
                assert payload["sample_rate"] == 96000
                assert payload["bit_depth"] == 24

    def test_sync_album_returns_native_payload_shadow_summary(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "Album"
            album_dir.mkdir(parents=True)
            track_path = album_dir / "01.flac"
            track_path.write_bytes(b"\x00" * 1024)
            (album_dir / "cover.jpg").write_bytes(b"cover")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
                "native_scan_payload_shadow": True,
            }
            native_quality = {
                "tracks": [
                    {
                        "path": str(track_path),
                        "ok": True,
                        "duration": 123.5,
                        "bitrate": 1411000,
                        "sample_rate": 96000,
                        "bit_depth": 24,
                    }
                ],
            }
            native_scan = {
                "artists": [
                    {
                        "name": "Artist",
                        "albums": [
                            {
                                "name": "Album",
                                "path": str(album_dir),
                                "has_cover": True,
                                "has_embedded_art": False,
                                "tracks": [
                                    {
                                        "path": str(track_path),
                                        "filename": "01.flac",
                                        "size": 1024,
                                        "tags": {
                                            "title": "Track",
                                            "artist": "Artist",
                                            "album": "Album",
                                            "track_number": None,
                                            "duration_ms": 123500,
                                            "format": "flac",
                                            "bitrate": 1411000,
                                            "sample_rate": 96000,
                                            "bit_depth": 24,
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }

            with (
                patch("crate.crate_cli.run_quality", return_value=native_quality),
                patch("crate.crate_cli.run_scan", return_value=native_scan),
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ),
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch(
                    "crate.library_sync.mutagen.File",
                    side_effect=AssertionError("mutagen info should not be needed"),
                ),
                patch(
                    "crate.library_sync.read_tags",
                    return_value={
                        "artist": "Artist",
                        "albumartist": "Artist",
                        "album": "Album",
                        "title": "Track",
                    },
                ),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                result = sync.sync_album(album_dir, "Artist")

                assert result["native_scan_payload_shadow"]["ok"] is True
                assert result["native_scan_payload_shadow"]["python_tracks"] == 1
                assert result["native_scan_payload_shadow"]["native_tracks"] == 1

    def test_sync_album_can_prefer_native_payload_when_shadow_is_clean(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "Album"
            album_dir.mkdir(parents=True)
            track_path = album_dir / "01.flac"
            track_path.write_bytes(b"\x00" * 1024)
            (album_dir / "cover.jpg").write_bytes(b"cover")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
                "native_scan_payload_prefer": True,
            }
            native_quality = {
                "tracks": [
                    {
                        "path": str(track_path),
                        "ok": True,
                        "duration": 123.5,
                        "bitrate": 1411000,
                        "sample_rate": 96000,
                        "bit_depth": 24,
                    }
                ],
            }
            native_scan = {
                "artists": [
                    {
                        "name": "Artist",
                        "albums": [
                            {
                                "name": "Album",
                                "path": str(album_dir),
                                "has_cover": True,
                                "has_embedded_art": False,
                                "tracks": [
                                    {
                                        "path": str(track_path),
                                        "filename": "01.flac",
                                        "size": 1024,
                                        "tags": {
                                            "title": "Track",
                                            "artist": "Artist",
                                            "album_artist": "Artist",
                                            "album": "Album",
                                            "track_number": None,
                                            "disc_number": 1,
                                            "duration_ms": 123500,
                                            "format": "flac",
                                            "bitrate": 1411000,
                                            "sample_rate": 96000,
                                            "bit_depth": 24,
                                            "crate_identity": {
                                                "crate_track_uid": "11111111-1111-4111-8111-111111111111",
                                            },
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }

            with (
                patch("crate.crate_cli.run_quality", return_value=native_quality),
                patch("crate.crate_cli.run_scan", return_value=native_scan),
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch(
                    "crate.library_sync.mutagen.File",
                    side_effect=AssertionError("mutagen info should not be needed"),
                ),
                patch(
                    "crate.library_sync.read_tags",
                    return_value={
                        "artist": "Artist",
                        "albumartist": "Artist",
                        "album": "Album",
                        "title": "Track",
                    },
                ),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                result = sync.sync_album(album_dir, "Artist")

                assert result["native_scan_payload_used"] is True
                assert result["native_scan_payload_shadow"]["used_for_upsert"] is True
                assert (
                    result["native_scan_payload_shadow"][
                        "native_identity_override_count"
                    ]
                    == 1
                )
                payload = mock_upsert_scanned.call_args.kwargs["track_payloads"][0]
                assert payload["entity_uid"] == "11111111-1111-4111-8111-111111111111"
                assert "_crate_identity_tagged" not in payload

    def test_sync_album_reads_nested_disc_tracks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = lib / "Artist" / "Album Deluxe"
            disc1 = album_dir / "Disc 1"
            disc2 = album_dir / "Disc 2"
            disc1.mkdir(parents=True)
            disc2.mkdir(parents=True)
            (disc1 / "01.flac").write_bytes(b"\x00" * 1024)
            (disc1 / "02.flac").write_bytes(b"\x00" * 1024)
            (disc2 / "03.flac").write_bytes(b"\x00" * 2048)

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            mock_mf = MagicMock()
            mock_mf.info.length = 240.0
            mock_mf.info.bitrate = 320000

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.upsert_scanned_album",
                    side_effect=_fake_upsert_scanned_album,
                ) as mock_upsert_scanned,
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.get_tracks_by_album_id", return_value={}),
                patch("crate.library_sync.delete_track_by_path"),
                patch("crate.library_sync.mutagen.File", return_value=mock_mf),
                patch(
                    "crate.library_sync.read_tags",
                    return_value={
                        "artist": "Artist",
                        "album": "Album Deluxe",
                        "title": "Track",
                    },
                ),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                result = sync.sync_album(album_dir, "Artist")

                assert result["track_count"] == 3
                assert result["total_size"] == 4096
                assert len(mock_upsert_scanned.call_args.kwargs["track_payloads"]) == 3

    def test_sync_artist_resyncs_album_when_track_count_is_stale(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            artist_dir = lib / "Artist"
            album_dir = artist_dir / "2001" / "Album Deluxe"
            disc1 = album_dir / "Disc 1"
            disc2 = album_dir / "Disc 2"
            disc1.mkdir(parents=True)
            disc2.mkdir(parents=True)
            (disc1 / "01.flac").write_bytes(b"\x00" * 1024)
            (disc1 / "02.flac").write_bytes(b"\x00" * 1024)
            (disc2 / "03.flac").write_bytes(b"\x00" * 2048)

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            stale_album = {
                "id": 11,
                "path": str(album_dir),
                "track_count": 1,
                "dir_mtime": album_dir.stat().st_mtime,
                "total_size": 1024,
                "format": "flac",
            }

            from crate.library_sync import LibrarySync

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.get_library_albums", return_value=[stale_album]
                ),
                patch(
                    "crate.library_sync.upsert_artist", side_effect=_fake_upsert_artist
                ),
                patch.object(
                    LibrarySync, "_sync_album_unlocked", return_value={"track_count": 3}
                ) as mock_sync_album,
            ):
                sync = LibrarySync(config)
                count = sync.sync_artist(artist_dir)

                assert count == 3
                mock_sync_album.assert_called_once()

    def test_sync_artist_dirs_serializes_same_artist(self, pg_db):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            artist_dir = lib / "Terror"
            artist_dir.mkdir(parents=True)
            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            from crate.library_sync import LibrarySync

            sync = LibrarySync(config)
            overlap = {"active": 0, "max_active": 0}
            overlap_lock = threading.Lock()

            def _fake_unlocked(self, artist_name: str, artist_dirs: list[Path]) -> int:
                with overlap_lock:
                    overlap["active"] += 1
                    overlap["max_active"] = max(
                        overlap["max_active"], overlap["active"]
                    )
                time.sleep(0.15)
                with overlap_lock:
                    overlap["active"] -= 1
                return 0

            with patch.object(
                LibrarySync, "_sync_artist_dirs_unlocked", _fake_unlocked
            ):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    futures = [
                        executor.submit(sync.sync_artist_dirs, "Terror", [artist_dir]),
                        executor.submit(sync.sync_artist_dirs, "Terror", [artist_dir]),
                    ]
                    for future in futures:
                        assert future.result() == 0

                assert overlap["max_active"] == 1

    def test_sync_artist_dirs_does_not_delete_existing_albums_when_scan_is_empty(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            artist_dir = lib / "695179a0-3863-50c2-9302-61f5cf144daa"
            artist_dir.mkdir(parents=True)
            (artist_dir / "artist.jpg").write_bytes(b"art")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            existing_album = {
                "id": 11,
                "path": str(lib / "legacy-root" / "You, Me & the Violence"),
                "track_count": 11,
                "dir_mtime": 0,
                "total_size": 1024,
                "format": "flac",
            }

            from crate.library_sync import LibrarySync

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Birds In Row"},
                ),
                patch(
                    "crate.library_sync.get_library_albums",
                    return_value=[existing_album],
                ),
                patch(
                    "crate.library_sync.upsert_artist", side_effect=_fake_upsert_artist
                ),
                patch("crate.library_sync.delete_album") as mock_delete_album,
            ):
                sync = LibrarySync(config)
                count = sync.sync_artist_dirs("Birds In Row", [artist_dir])

                assert count == 0
                mock_delete_album.assert_not_called()

    def test_sync_artist_dirs_ignores_new_sidecar_only_album(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            artist_dir = lib / "artist-uid"
            album_dir = artist_dir / "album-uid"
            album_dir.mkdir(parents=True)
            (album_dir / "cover.jpg").write_bytes(b"art")
            (album_dir / "album.json").write_text("{}")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            from crate.library_sync import LibrarySync

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Between The Buried And Me"},
                ),
                patch("crate.library_sync.get_library_albums", return_value=[]),
                patch("crate.library_sync.get_album_id_by_path", return_value=None),
                patch("crate.library_sync.upsert_scanned_album") as mock_upsert,
                patch.object(LibrarySync, "_refresh_artist_summary_unlocked"),
                patch("crate.library_sync.delete_album") as mock_delete_album,
            ):
                count = LibrarySync(config).sync_artist_dirs(
                    "Between The Buried And Me",
                    [artist_dir],
                )

            assert count == 0
            mock_upsert.assert_not_called()
            mock_delete_album.assert_not_called()

    def test_sync_artist_dirs_deletes_indexed_sidecar_only_album_without_tracks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            artist_dir = lib / "artist-uid"
            album_dir = artist_dir / "album-uid"
            album_dir.mkdir(parents=True)
            (album_dir / "cover.jpg").write_bytes(b"art")
            (album_dir / "album.json").write_text("{}")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }
            existing_album = {
                "id": 143,
                "path": str(album_dir),
                "track_count": 0,
                "dir_mtime": 0,
            }

            from crate.library_sync import LibrarySync

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Between The Buried And Me"},
                ),
                patch(
                    "crate.library_sync.get_library_albums",
                    return_value=[existing_album],
                ),
                patch("crate.library_sync.get_album_id_by_path", return_value=143),
                patch("crate.library_sync.get_album_track_count", return_value=0),
                patch("crate.library_sync.upsert_scanned_album") as mock_upsert,
                patch.object(LibrarySync, "_refresh_artist_summary_unlocked"),
                patch("crate.library_sync.delete_album") as mock_delete_album,
            ):
                count = LibrarySync(config).sync_artist_dirs(
                    "Between The Buried And Me",
                    [artist_dir],
                )

            assert count == 0
            mock_upsert.assert_not_called()
            mock_delete_album.assert_called_once_with(str(album_dir))

    def test_sync_artist_dirs_preserves_indexed_album_on_transient_empty_scan(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            artist_dir = lib / "artist-uid"
            album_dir = artist_dir / "album-uid"
            album_dir.mkdir(parents=True)
            (album_dir / "cover.jpg").write_bytes(b"art")

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }
            existing_album = {
                "id": 143,
                "path": str(album_dir),
                "track_count": 11,
                "dir_mtime": 0,
            }

            from crate.library_sync import LibrarySync

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Between The Buried And Me"},
                ),
                patch(
                    "crate.library_sync.get_library_albums",
                    return_value=[existing_album],
                ),
                patch("crate.library_sync.get_album_id_by_path", return_value=143),
                patch("crate.library_sync.get_album_track_count", return_value=11),
                patch("crate.library_sync.upsert_scanned_album") as mock_upsert,
                patch.object(LibrarySync, "_refresh_artist_summary_unlocked"),
                patch("crate.library_sync.delete_album") as mock_delete_album,
            ):
                count = LibrarySync(config).sync_artist_dirs(
                    "Between The Buried And Me",
                    [artist_dir],
                )

            assert count == 11
            mock_upsert.assert_not_called()
            mock_delete_album.assert_not_called()

    def test_sync_artist_dirs_rolls_up_album_formats(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            artist_dir = lib / "Artist"
            album_dir = artist_dir / "Album"
            album_dir.mkdir(parents=True)
            (album_dir / "01.flac").write_bytes(b"\x00" * 1024)

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            existing_album = {
                "id": 11,
                "path": str(album_dir),
                "track_count": 1,
                "dir_mtime": time.time() + 1000,
                "total_size": 1024,
                "formats": ["flac"],
            }

            captured: dict[str, object] = {}

            def _capture_artist(payload: dict):
                captured.update(payload)
                return payload["name"]

            from crate.library_sync import LibrarySync

            with (
                patch(
                    "crate.library_sync.get_library_artist",
                    return_value={"name": "Artist"},
                ),
                patch(
                    "crate.library_sync.get_library_albums",
                    return_value=[existing_album],
                ),
                patch("crate.library_sync.get_album_track_count", return_value=1),
                patch("crate.library_sync.upsert_artist", side_effect=_capture_artist),
                patch("crate.library_sync.delete_album"),
            ):
                sync = LibrarySync(config)
                count = sync.sync_artist_dirs("Artist", [artist_dir])

                assert count == 1
                assert captured["formats"] == ["flac"]
                assert captured["primary_format"] == "flac"


class TestRemoveStale:
    def test_remove_stale_artists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            (lib / "Existing Artist").mkdir()

            config = {
                "library_path": str(lib),
                "audio_extensions": [".flac"],
            }

            artists_data = [
                {
                    "name": "Existing Artist",
                    "folder_name": "Existing Artist",
                    "album_count": 1,
                    "track_count": 5,
                    "total_size": 0,
                    "formats": [],
                    "primary_format": None,
                    "has_photo": 0,
                    "dir_mtime": None,
                    "updated_at": None,
                    "id": 1,
                    "storage_id": "fake-uuid-1",
                    "slug": "existing-artist",
                    "bio": None,
                    "tags_json": None,
                    "similar_json": None,
                    "spotify_id": None,
                    "spotify_popularity": None,
                    "mbid": None,
                    "country": None,
                    "area": None,
                    "formed": None,
                    "ended": None,
                    "artist_type": None,
                    "members_json": None,
                    "urls_json": None,
                    "listeners": None,
                    "enriched_at": None,
                    "discogs_id": None,
                    "spotify_followers": None,
                    "lastfm_playcount": None,
                    "discogs_profile": None,
                    "discogs_members_json": None,
                    "latest_release_date": None,
                    "content_hash": None,
                    "formats_json": "[]",
                },
                {
                    "name": "Gone Artist",
                    "folder_name": "Gone Artist",
                    "album_count": 1,
                    "track_count": 3,
                    "total_size": 0,
                    "formats": [],
                    "primary_format": None,
                    "has_photo": 0,
                    "dir_mtime": None,
                    "updated_at": None,
                    "id": 2,
                    "storage_id": "fake-uuid-2",
                    "slug": "gone-artist",
                    "bio": None,
                    "tags_json": None,
                    "similar_json": None,
                    "spotify_id": None,
                    "spotify_popularity": None,
                    "mbid": None,
                    "country": None,
                    "area": None,
                    "formed": None,
                    "ended": None,
                    "artist_type": None,
                    "members_json": None,
                    "urls_json": None,
                    "listeners": None,
                    "enriched_at": None,
                    "discogs_id": None,
                    "spotify_followers": None,
                    "lastfm_playcount": None,
                    "discogs_profile": None,
                    "discogs_members_json": None,
                    "latest_release_date": None,
                    "content_hash": None,
                    "formats_json": "[]",
                },
            ]

            with (
                patch(
                    "crate.library_sync.get_library_artists",
                    return_value=(artists_data, 2),
                ),
                patch("crate.library_sync.get_library_artist", return_value=None),
                patch("crate.library_sync.get_album_paths_for_artist", return_value=[]),
                patch("crate.library_sync.get_all_album_paths", return_value=[]),
                patch("crate.library_sync.delete_artist") as mock_delete,
                patch("crate.library_sync.delete_album"),
            ):
                from crate.library_sync import LibrarySync

                sync = LibrarySync(config)
                removed = sync.remove_stale()

                assert removed == 1
                mock_delete.assert_called_once_with("Gone Artist")


class TestDuplicateArtistMerge:
    def test_stale_artist_identity_is_not_counted_as_merged(self):
        from crate.artist_lifecycle import ArtistIdentityChangedError
        from crate.library_sync import LibrarySync

        sync = LibrarySync({"library_path": "/tmp/fake", "audio_extensions": [".flac"]})
        artists = [
            {"name": "Artist", "album_count": 2, "track_count": 20},
            {"name": "artist", "album_count": 1, "track_count": 10},
        ]

        with (
            patch(
                "crate.library_sync.get_all_artist_names_and_counts",
                return_value=artists,
            ),
            patch(
                "crate.library_sync.run_artist_deletion",
                side_effect=ArtistIdentityChangedError("stale artist"),
            ),
            patch("crate.library_sync.merge_artist_into") as mock_merge,
        ):
            merged = sync._merge_duplicate_artists()

        assert merged == 0
        mock_merge.assert_not_called()


class TestStaleArtistRemoval:
    def test_stale_identity_does_not_abort_the_remaining_cleanup(self):
        from crate.artist_lifecycle import ArtistIdentityChangedError
        from crate.library_sync import LibrarySync

        sync = LibrarySync({"library_path": "/tmp/fake", "audio_extensions": [".flac"]})
        artists = [
            {
                "name": ".internal",
                "folder_name": ".internal",
                "album_count": 0,
                "track_count": 0,
            }
        ]

        with (
            patch(
                "crate.library_sync.get_library_artists",
                return_value=(artists, 1),
            ),
            patch(
                "crate.library_sync.delete_artist",
                side_effect=ArtistIdentityChangedError("stale artist"),
            ),
            patch(
                "crate.library_sync.get_all_album_paths", return_value=[]
            ) as mock_album_scan,
        ):
            removed = sync.remove_stale()

        assert removed == 0
        mock_album_scan.assert_called_once()


class TestInternalLibraryPaths:
    def _sync(self, lib: Path):
        from crate.library_sync import LibrarySync

        return LibrarySync({"library_path": str(lib), "audio_extensions": [".flac"]})

    def _trash_album(self, lib: Path) -> Path:
        album_dir = lib / ".crate-trash" / "tracks" / "artist-uid" / "album-uid"
        album_dir.mkdir(parents=True)
        (album_dir / "01.flac").write_bytes(b"\x00" * 1024)
        return album_dir

    def test_sync_album_skips_album_inside_trash(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = self._trash_album(lib)

            with (
                patch("crate.library_sync.upsert_scanned_album") as mock_upsert,
                patch("crate.library_sync.upsert_artist") as mock_upsert_artist,
            ):
                result = self._sync(lib).sync_album(album_dir, ".crate-trash")

            assert result == {"skipped": "internal_path", "album_id": None}
            mock_upsert.assert_not_called()
            mock_upsert_artist.assert_not_called()

    def test_prepare_album_sync_skips_album_inside_trash(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            album_dir = self._trash_album(lib)

            with patch("crate.library_sync.get_album_id_by_path") as mock_lookup:
                result = self._sync(lib).prepare_album_sync(album_dir, ".crate-trash")

            assert result == {"skipped": "internal_path", "album_id": None}
            mock_lookup.assert_not_called()

    def test_sync_artist_dirs_ignores_internal_dirs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            self._trash_album(lib)

            with (
                patch("crate.library_sync.get_library_artist") as mock_lookup,
                patch("crate.library_sync.upsert_artist") as mock_upsert_artist,
            ):
                count = self._sync(lib).sync_artist_dirs(
                    ".crate-trash", [lib / ".crate-trash"]
                )

            assert count == 0
            mock_lookup.assert_not_called()
            mock_upsert_artist.assert_not_called()

    def test_remove_internal_rows_deletes_only_hidden_library_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            trash_album = str(lib / ".crate-trash" / "tracks")
            albums = [
                {"path": trash_album},
                {"path": str(lib / "Artist" / "Album")},
                {"path": "/elsewhere/.hidden/Album"},
            ]
            artists = [
                {"name": ".crate-trash", "folder_name": ".crate-trash"},
                {"name": "Artist", "folder_name": "Artist"},
            ]

            with (
                patch("crate.library_sync.get_all_album_paths", return_value=albums),
                patch(
                    "crate.library_sync.get_library_artists",
                    return_value=(artists, len(artists)),
                ) as mock_artists,
                patch("crate.library_sync.delete_album") as mock_delete_album,
                patch("crate.library_sync.delete_artist") as mock_delete_artist,
            ):
                removed = self._sync(lib).remove_internal_rows()

            assert removed == 2
            mock_delete_album.assert_called_once_with(trash_album)
            mock_delete_artist.assert_called_once_with(".crate-trash")
            assert mock_artists.call_args.kwargs["include_internal"] is True

    def test_full_sync_reports_internal_rows_removed(self):
        from crate.library_sync import LibrarySync

        with tempfile.TemporaryDirectory() as tmpdir:
            lib = Path(tmpdir)
            self._trash_album(lib)

            with (
                patch("crate.library_sync.get_album_dir_mtimes", return_value={}),
                patch("crate.library_sync.get_library_artists", return_value=([], 0)),
                patch("crate.library_sync.upsert_artist") as mock_upsert_artist,
                patch.object(
                    LibrarySync, "remove_internal_rows", return_value=2
                ) as mock_cleanup,
            ):
                result = self._sync(lib).full_sync()

            assert result["internal_removed"] == 2
            assert result["artists_added"] == 0
            mock_cleanup.assert_called_once_with()
            mock_upsert_artist.assert_not_called()


class TestParseInt:
    def test_normal_int(self):
        from crate.library_sync import _parse_int

        assert _parse_int("5") == 5

    def test_fraction_format(self):
        from crate.library_sync import _parse_int

        assert _parse_int("3/12") == 3

    def test_none(self):
        from crate.library_sync import _parse_int

        assert _parse_int(None) is None

    def test_invalid(self):
        from crate.library_sync import _parse_int

        assert _parse_int("abc") is None

    def test_default(self):
        from crate.library_sync import _parse_int

        assert _parse_int(None, 1) == 1


def test_album_dir_mtimes_are_read_by_path_in_one_query(pg_db) -> None:
    del pg_db
    from sqlalchemy import text

    from crate.db.jobs.sync import get_album_dir_mtimes
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text("INSERT INTO library_artists (name) VALUES ('Mtime Artist')")
        )
        session.execute(
            text(
                """
                INSERT INTO library_albums (artist, name, path, dir_mtime)
                VALUES
                    ('Mtime Artist', 'Synced', '/music/mtime/synced', 1700000000.5),
                    ('Mtime Artist', 'Unsynced', '/music/mtime/unsynced', NULL)
                """
            )
        )

    mtimes = get_album_dir_mtimes()

    assert mtimes["/music/mtime/synced"] == 1700000000.5
    assert mtimes["/music/mtime/unsynced"] is None


class TestLibraryVolumeGuard:
    """Absent rows stay while a CRATE_LIBRARY_VOLUMES marker is missing."""

    SCENARIOS = {
        # scenario: (CRATE_LIBRARY_VOLUMES, markers present, deletions expected)
        "box_missing": ("local,box", ("local",), False),
        "all_present": ("local,box", ("local", "box"), True),
        "unset": (None, (), True),
    }

    @pytest.fixture(autouse=True)
    def _isolate_artwork_task_queue(self):
        with patch("crate.library_sync.queue_artwork_materialization"):
            yield

    def _volumes(self, monkeypatch, lib: Path, scenario: str) -> bool:
        setting, markers, deletes = self.SCENARIOS[scenario]
        if setting is None:
            monkeypatch.delenv("CRATE_LIBRARY_VOLUMES", raising=False)
        else:
            monkeypatch.setenv("CRATE_LIBRARY_VOLUMES", setting)
        for name in markers:
            (lib / f".crate-volume-{name}").write_text("")
        return deletes

    @pytest.mark.parametrize("scenario", sorted(SCENARIOS))
    def test_sync_artist_dirs_deletes_absent_albums_only_with_all_volumes(
        self, monkeypatch, tmp_path, caplog, scenario
    ):
        from crate.library_sync import LibrarySync

        deletes = self._volumes(monkeypatch, tmp_path, scenario)
        artist_dir = tmp_path / "Artist"
        (artist_dir / "Present").mkdir(parents=True)
        (artist_dir / "Present" / "cover.jpg").write_bytes(b"art")
        gone = str(artist_dir / "Gone")

        with (
            patch(
                "crate.library_sync.get_library_artist",
                return_value={"name": "Artist"},
            ),
            patch(
                "crate.library_sync.get_library_albums",
                return_value=[{"id": 7, "path": gone, "track_count": 3}],
            ),
            patch("crate.library_sync.get_album_id_by_path", return_value=None),
            patch.object(LibrarySync, "_refresh_artist_summary_unlocked"),
            patch("crate.library_sync.delete_album") as mock_delete_album,
            caplog.at_level(logging.WARNING, logger="crate.library_volumes"),
        ):
            sync = LibrarySync({"library_path": str(tmp_path)})
            sync.sync_artist_dirs("Artist", [artist_dir])

        if deletes:
            mock_delete_album.assert_called_once_with(gone)
            assert sync.volume_guard.skipped == 0
            assert "library volumes are missing" not in caplog.text
        else:
            mock_delete_album.assert_not_called()
            assert sync.volume_guard.skipped == 1
            assert sync.volume_guard.missing_volumes == ["box"]
            assert "library volumes are missing: box" in caplog.text

    @pytest.mark.parametrize("scenario", sorted(SCENARIOS))
    def test_remove_stale_deletes_absent_rows_only_with_all_volumes(
        self, monkeypatch, tmp_path, scenario
    ):
        from crate.library_sync import LibrarySync

        deletes = self._volumes(monkeypatch, tmp_path, scenario)
        gone_album = str(tmp_path / "Gone Artist" / "Album")
        artists = [
            {
                "name": "Gone Artist",
                "folder_name": "Gone Artist",
                "album_count": 1,
                "track_count": 3,
            }
        ]

        with (
            patch(
                "crate.library_sync.get_library_artists",
                return_value=(artists, 1),
            ),
            patch("crate.library_sync.get_album_paths_for_artist", return_value=[]),
            patch(
                "crate.library_sync.get_all_album_paths",
                return_value=[{"path": gone_album}],
            ),
            patch("crate.library_sync.delete_artist") as mock_delete_artist,
            patch("crate.library_sync.delete_album") as mock_delete_album,
        ):
            sync = LibrarySync({"library_path": str(tmp_path)})
            removed = sync.remove_stale()

        if deletes:
            assert removed == 1
            mock_delete_artist.assert_called_once_with("Gone Artist")
            mock_delete_album.assert_called_once_with(gone_album)
            assert sync.volume_guard.skipped == 0
        else:
            assert removed == 0
            mock_delete_artist.assert_not_called()
            mock_delete_album.assert_not_called()
            assert sync.volume_guard.skipped == 2

    @pytest.mark.parametrize("scenario", sorted(SCENARIOS))
    def test_sync_album_deletes_absent_tracks_only_with_all_volumes(
        self, monkeypatch, tmp_path, scenario
    ):
        from crate.library_sync import LibrarySync

        deletes = self._volumes(monkeypatch, tmp_path, scenario)
        album_dir = tmp_path / "Artist" / "Album"
        album_dir.mkdir(parents=True)
        present = album_dir / "01.flac"
        present.write_bytes(b"\x00" * 1024)
        absent = str(album_dir / "02.flac")
        existing = {"updated_at": None, "title": "Two", "track_number": 2}

        with (
            patch(
                "crate.library_sync.get_library_artist",
                return_value={"name": "Artist"},
            ),
            patch(
                "crate.library_sync.upsert_scanned_album",
                side_effect=_fake_upsert_scanned_album,
            ),
            patch("crate.library_sync.get_album_id_by_path", return_value=1),
            patch(
                "crate.library_sync.get_tracks_by_album_id",
                return_value={absent: existing},
            ),
            patch(
                "crate.library_sync.read_tags",
                return_value={"artist": "Artist", "album": "Album", "title": "One"},
            ),
            patch.object(LibrarySync, "_refresh_artist_summary_unlocked"),
            patch("crate.library_sync.delete_track_by_path") as mock_delete_track,
        ):
            sync = LibrarySync(
                {"library_path": str(tmp_path), "audio_extensions": [".flac"]}
            )
            sync.sync_album(album_dir, "Artist")

        if deletes:
            mock_delete_track.assert_called_once_with(absent)
        else:
            mock_delete_track.assert_not_called()
            assert sync.volume_guard.skipped == 1

    def test_full_sync_reports_skipped_deletions(self, monkeypatch, tmp_path):
        from crate.library_sync import LibrarySync

        self._volumes(monkeypatch, tmp_path, "box_missing")
        (tmp_path / "Artist").mkdir()

        def _sync_artist_dirs(self, artist_name, artist_dirs):
            if self.volume_guard.missing():
                self.volume_guard.skipped += 4
            return 0

        with (
            patch("crate.library_sync.get_album_dir_mtimes", return_value={}),
            patch("crate.library_sync.get_library_artists", return_value=([], 0)),
            patch("crate.library_sync.get_all_album_paths", return_value=[]),
            patch.object(LibrarySync, "sync_artist_dirs", _sync_artist_dirs),
        ):
            sync = LibrarySync({"library_path": str(tmp_path)})
            first = sync.full_sync()
            (tmp_path / ".crate-volume-box").write_text("")
            second = sync.full_sync()

        assert first["skipped_missing_volumes"] == 4
        assert first["missing_volumes"] == ["box"]
        # Each run starts from zero.
        assert second["skipped_missing_volumes"] == 0
        assert second["missing_volumes"] == []

    def test_markers_at_the_library_root_are_not_synced(self, monkeypatch, tmp_path):
        from crate.library_sync import LibrarySync

        self._volumes(monkeypatch, tmp_path, "all_present")

        with (
            patch("crate.library_sync.get_album_dir_mtimes", return_value={}),
            patch("crate.library_sync.get_library_artists", return_value=([], 0)),
            patch("crate.library_sync.get_all_album_paths", return_value=[]),
            patch.object(LibrarySync, "sync_artist_dirs") as mock_sync_artist,
        ):
            result = LibrarySync({"library_path": str(tmp_path)}).full_sync()

        mock_sync_artist.assert_not_called()
        assert result["skipped_missing_volumes"] == 0


def _insert_artist_with_album(root: Path, album_path: Path) -> int:
    from sqlalchemy import text

    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO library_artists(name,entity_uid,folder_name,album_count,"
                "track_count,total_size,has_photo) VALUES ('Artist',"
                "CAST(:uid AS uuid),'Artist',1,1,100,0)"
            ),
            {"uid": str(uuid4())},
        )
        album_id = session.execute(
            text(
                "INSERT INTO library_albums(artist,name,path,entity_uid,track_count,"
                "total_size,total_duration,formats_json) VALUES ('Artist','Gone',"
                ":path,CAST(:uid AS uuid),1,100,180,'[\"flac\"]'::jsonb) RETURNING id"
            ),
            {"uid": str(uuid4()), "path": str(album_path)},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO library_tracks(album_id,artist,album,filename,title,path,"
                "entity_uid,track_number,disc_number,duration,size,format) VALUES "
                "(:album,'Artist','Gone','song.flac','Song',:path,CAST(:uid AS uuid),"
                "1,1,180,100,'flac')"
            ),
            {
                "album": album_id,
                "uid": str(uuid4()),
                "path": str(album_path / "song.flac"),
            },
        )
    return album_id


def _album_rows(album_id: int) -> int:
    from sqlalchemy import text

    from crate.db.tx import read_scope

    with read_scope() as session:
        return session.execute(
            text("SELECT COUNT(*) FROM library_albums WHERE id=:id"), {"id": album_id}
        ).scalar_one()


@pytest.mark.parametrize("scenario", sorted(TestLibraryVolumeGuard.SCENARIOS))
def test_sync_artist_keeps_absent_album_rows_while_a_volume_is_missing(
    pg_db, monkeypatch, tmp_path, scenario
):
    from crate.library_sync import LibrarySync

    setting, markers, deletes = TestLibraryVolumeGuard.SCENARIOS[scenario]
    if setting is None:
        monkeypatch.delenv("CRATE_LIBRARY_VOLUMES", raising=False)
    else:
        monkeypatch.setenv("CRATE_LIBRARY_VOLUMES", setting)
    for name in markers:
        (tmp_path / f".crate-volume-{name}").write_text("")
    artist_dir = tmp_path / "Artist"
    (artist_dir / "Present").mkdir(parents=True)
    (artist_dir / "Present" / "cover.jpg").write_bytes(b"art")
    album_id = _insert_artist_with_album(tmp_path, artist_dir / "Gone")

    with patch("crate.library_sync.queue_artwork_materialization"):
        sync = LibrarySync({"library_path": str(tmp_path)})
        sync.sync_artist(artist_dir)

    assert _album_rows(album_id) == (0 if deletes else 1)
    assert sync.volume_guard.skipped == (0 if deletes else 1)
