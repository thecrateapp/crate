"""Tests for the library repair system."""

from unittest.mock import MagicMock, patch
from pathlib import Path
import tempfile

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
CRATE_ROOT = APP_ROOT / "crate"


class TestRepairCatalog:
    def test_auto_fixable_checks_have_registered_fixers(self):
        import re

        from crate.repair import LibraryRepair

        source = (CRATE_ROOT / "health_check.py").read_text()
        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})

        auto_fixable_checks = {
            match.group(1)
            for match in re.finditer(
                r'"check": "([a-z0-9_]+)"[\s\S]{0,260}?"auto_fixable": True,',
                source,
            )
        }
        missing = sorted(
            check for check in auto_fixable_checks if check not in repair.FIXER_METHODS
        )
        assert missing == []

    def test_repair_skips_duplicate_tracks_when_no_safe_automatic_resolution_exists(
        self,
    ):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        report = {
            "issues": [
                {
                    "check": "duplicate_tracks",
                    "details": {
                        "artist": "Terror",
                        "album": "Keepers Of The Faith",
                        "title": "Return to strength",
                    },
                }
            ]
        }

        result = repair.repair(report, dry_run=True, auto_only=False)
        assert result["unsupported_checks"] == []
        assert result["summary"]["unsupported"] == 0
        assert result["summary"]["skipped"] == 1
        assert result["item_results"][0]["check_type"] == "duplicate_tracks"
        assert result["item_results"][0]["outcome"] == "skipped"

    def test_repair_resolves_duplicate_track_issue_when_copies_are_gone(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        report = {
            "issues": [
                {
                    "id": 179813,
                    "check": "duplicate_tracks",
                    "details": {
                        "artist": "Peace Test",
                        "album": "Repercussion",
                        "title": "Repercussion",
                        "paths": ["/music/a.flac", "/music/b.flac"],
                    },
                }
            ]
        }

        with patch(
            "crate.repair.get_tracks_by_paths",
            return_value=[{"id": 1, "path": "/music/a.flac", "album_id": 7}],
        ):
            result = repair.repair(report, dry_run=False, auto_only=False)

        assert result["resolved_ids"] == [179813]
        assert result["summary"]["applied"] == 0

        with patch(
            "crate.repair.get_tracks_by_paths",
            return_value=[{"id": 1, "path": "/music/a.flac", "album_id": 7}],
        ):
            preview = repair.repair(report, dry_run=True, auto_only=False)

        assert preview["resolved_ids"] == []
        assert result["fs_changed"] is False
        assert result["db_changed"] is False
        assert result["actions"][0]["details"]["reason"] == (
            "the copies are no longer in the library"
        )

    def test_repair_keeps_blocked_duplicate_track_issue_open(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        report = {
            "issues": [
                {
                    "id": 42,
                    "check": "duplicate_tracks",
                    "details": {
                        "artist": "Cult of Luna",
                        "album": "Mariner",
                        "title": "A Greater Call",
                        "paths": ["/music/a.flac", "/music/b.flac"],
                    },
                }
            ]
        }

        with patch(
            "crate.repair.get_tracks_by_paths",
            return_value=[
                {"id": 1, "path": "/music/x/a.flac", "album_id": 7},
                {"id": 2, "path": "/music/y/b.flac", "album_id": 8},
            ],
        ):
            result = repair.repair(report, dry_run=False, auto_only=False)

        assert result["resolved_ids"] == []
        assert result["summary"]["skipped"] == 1
        assert result["actions"][0]["details"]["reason"] == (
            "the copies belong to different albums"
        )

    def test_preview_returns_executable_duplicate_album_action(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        report = {
            "issues": [
                {
                    "id": 9,
                    "check": "duplicate_albums",
                    "details": {
                        "artist": "Birds In Row",
                        "album": "UGLY",
                        "paths": ["/music/a", "/music/b"],
                    },
                }
            ]
        }

        with patch.object(
            repair,
            "_fix_duplicate_albums",
            return_value={
                "action": "delete_loose",
                "target": "Birds In Row/UGLY",
                "details": {"reason": "identical track list"},
                "applied": False,
                "fs_write": True,
                "message": "Would delete loose duplicate album folder for Birds In Row/UGLY",
            },
        ) as mock_fix:
            result = repair.preview(report, auto_only=False)

        mock_fix.assert_called_once()
        assert result["total"] == 1
        assert result["executable"] == 1
        assert result["plan_version"].startswith("repair-preview:")
        assert result["items"][0]["check_type"] == "duplicate_albums"
        assert result["items"][0]["plan_item_id"].startswith("repair-plan:")
        assert result["items"][0]["item_key"] == "issue:9"
        assert result["items"][0]["executable"] is True
        assert result["items"][0]["risk"] == "caution"
        assert result["items"][0]["scope"] == "db"
        assert result["items"][0]["requires_confirmation"] is True
        assert (
            result["items"][0]["message"]
            == "Would delete loose duplicate album folder for Birds In Row/UGLY"
        )

    def test_preview_returns_executable_duplicate_track_action(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        report = {
            "issues": [
                {
                    "id": 11,
                    "check": "duplicate_tracks",
                    "details": {
                        "artist": "Terror",
                        "album": "Still Suffer",
                        "title": "A Deeper Struggle",
                        "paths": ["/music/a.m4a", "/music/b.m4a"],
                    },
                }
            ]
        }

        with patch.object(
            repair,
            "_fix_duplicate_tracks",
            return_value={
                "action": "quarantine_duplicate_tracks",
                "target": "Terror/Still Suffer/A Deeper Struggle",
                "details": {
                    "keep_path": "/music/a.m4a",
                    "remove_paths": ["/music/b.m4a"],
                    "duplicate_count": 2,
                    "reason": "same album/title/track number and matching duration",
                    "enrich_artist": "Terror",
                },
                "applied": False,
                "fs_write": True,
                "message": "Would quarantine 1 duplicate track file(s) for Terror/Still Suffer/A Deeper Struggle",
            },
        ) as mock_fix:
            result = repair.preview(report, auto_only=False)

        mock_fix.assert_called_once()
        assert result["total"] == 1
        assert result["executable"] == 1
        assert result["items"][0]["check_type"] == "duplicate_tracks"
        assert result["items"][0]["item_key"] == "issue:11"
        assert result["items"][0]["plan_item_id"].startswith("repair-plan:")
        assert result["items"][0]["executable"] is True
        assert result["items"][0]["risk"] == "destructive"
        assert result["items"][0]["scope"] == "hybrid"
        assert result["items"][0]["requires_confirmation"] is True
        assert result["items"][0]["message"] == (
            "Would quarantine 1 duplicate track file(s) for Terror/Still Suffer/A Deeper Struggle"
        )

    def test_preview_returns_executable_artist_layout_fix_action(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        report = {
            "issues": [
                {
                    "check": "artist_layout_fix",
                    "auto_fixable": True,
                    "details": {"artist": "Quicksand"},
                    "description": "Artist layout fix needed for Quicksand",
                }
            ]
        }

        with patch.object(
            repair,
            "_fix_artist_layout",
            return_value={
                "action": "fix_artist_layout",
                "target": "Quicksand",
                "details": {
                    "target_artist_dir": "/music/b81635c8-3132-57d2-8d22-920251dc2627"
                },
                "applied": False,
                "fs_write": True,
                "message": "Would consolidate 4 album directories into canonical entity_uid layout",
            },
        ) as mock_fix:
            result = repair.preview(report, auto_only=False)

        mock_fix.assert_called_once()
        assert result["total"] == 1
        assert result["executable"] == 1
        assert result["plan_version"].startswith("repair-preview:")
        assert result["items"][0]["check_type"] == "artist_layout_fix"
        assert result["items"][0]["plan_item_id"].startswith("repair-plan:")
        assert result["items"][0]["executable"] is True
        assert result["items"][0]["risk"] == "caution"
        assert result["items"][0]["scope"] == "hybrid"
        assert result["items"][0]["requires_confirmation"] is True
        assert (
            result["items"][0]["message"]
            == "Would consolidate 4 album directories into canonical entity_uid layout"
        )


class TestFieldNormalization:
    """Test that repair handles both check/check_type and details/details_json field names."""

    def test_normalize_check_type_field(self):
        """Issues from DB use check_type, repair code should read via 'check' or 'check_type'."""
        from crate.repair import LibraryRepair

        config = {"library_path": "/tmp/fake_lib"}
        repair = LibraryRepair(config)

        # Simulate DB-style issue (check_type instead of check)
        report = {
            "issues": [
                {
                    "check_type": "zombie_artists",
                    "auto_fixable": True,
                    "details_json": {"artist": "Ghost Artist"},
                }
            ]
        }

        with patch.object(
            repair,
            "_fix_zombie_artists",
            return_value={"action": "delete_zombie_artist", "applied": False},
        ) as mock_fix:
            repair.repair(report, dry_run=True, auto_only=True)
            mock_fix.assert_called_once()
            # The issue passed to fixer should have 'details' populated from details_json
            issue_arg = mock_fix.call_args[0][0]
            assert issue_arg["details"] == {"artist": "Ghost Artist"}

    def test_normalize_details_json_field(self):
        """Issues from DB use details_json; repair should expose it as 'details'."""
        from crate.repair import LibraryRepair

        config = {"library_path": "/tmp/fake_lib"}
        repair = LibraryRepair(config)

        report = {
            "issues": [
                {
                    "check": "stale_artists",
                    "auto_fixable": True,
                    "details_json": {"artist": "Stale Band"},
                }
            ]
        }

        with patch.object(repair, "_fix_stale_entries", return_value=None) as mock_fix:
            repair.repair(report, dry_run=True)
            issue_arg = mock_fix.call_args[0][0]
            assert issue_arg.get("details") == {"artist": "Stale Band"}

    def test_health_check_style_issues_work_unchanged(self):
        """Issues from health check already use 'check' and 'details' — should pass through."""
        from crate.repair import LibraryRepair

        config = {"library_path": "/tmp/fake_lib"}
        repair = LibraryRepair(config)

        report = {
            "issues": [
                {
                    "check": "zombie_artists",
                    "auto_fixable": True,
                    "details": {"artist": "Dead Band"},
                }
            ]
        }

        with patch.object(repair, "_fix_zombie_artists", return_value=None) as mock_fix:
            repair.repair(report, dry_run=True)
            issue_arg = mock_fix.call_args[0][0]
            assert issue_arg["details"] == {"artist": "Dead Band"}


class TestStaleArtistLifecycleRepair:
    @pytest.mark.parametrize("check", ["stale_artists", "zombie_artists"])
    def test_stale_identity_is_skipped_instead_of_failed(self, check):
        from crate.artist_lifecycle import ArtistIdentityChangedError
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        report = {
            "issues": [
                {
                    "check": check,
                    "auto_fixable": True,
                    "details": {"artist": "Changed Artist"},
                }
            ]
        }

        with patch(
            "crate.repair.delete_artist",
            side_effect=ArtistIdentityChangedError("stale artist"),
        ):
            result = repair.repair(report, dry_run=False, auto_only=False)

        assert result["summary"]["skipped"] == 1
        assert result["summary"]["failed"] == 0
        assert result["item_results"][0]["outcome"] == "skipped"
        assert result["item_results"][0]["details"] == {
            "error": "stale artist identity"
        }


class TestDuplicateTrackRepair:
    def test_duplicate_track_dry_run_keeps_best_tagged_copy(self):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            album_dir = Path(lib) / "Terror" / "Still Suffer"
            album_dir.mkdir(parents=True)
            keep_file = album_dir / "08 - A Deeper Struggle.m4a"
            dupe_file = album_dir / "08 - A Deeper Struggle (1).m4a"
            keep_file.write_bytes(b"\x00" * 2000)
            dupe_file.write_bytes(b"\x00" * 1000)

            tracks = [
                {
                    "album_id": 7,
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "path": str(keep_file),
                    "track_number": 8,
                    "disc_number": 1,
                    "duration": 97.0,
                    "size": 2000,
                    "bitrate": 256000,
                    "audio_fingerprint": "fingerprint-1",
                },
                {
                    "album_id": 7,
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "path": str(dupe_file),
                    "track_number": 8,
                    "disc_number": 1,
                    "duration": 97.0,
                    "size": 1000,
                    "bitrate": 128000,
                    "audio_fingerprint": "fingerprint-1",
                },
            ]
            tag_map = {
                str(keep_file): {
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "tracknumber": "8",
                },
                str(dupe_file): {},
            }

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "duplicate_tracks",
                "details": {
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "paths": [str(keep_file), str(dupe_file)],
                },
            }

            with (
                patch("crate.repair.get_tracks_by_paths", return_value=tracks),
                patch(
                    "crate.repair.read_tags",
                    side_effect=lambda path: tag_map[str(path)],
                ),
            ):
                result = repair._fix_duplicate_tracks(issue, dry_run=True)

            assert result is not None
            assert result["applied"] is False
            assert result["details"]["keep_path"] == str(keep_file)
            assert result["details"]["remove_paths"] == [str(dupe_file)]
            assert result["details"]["duplicate_count"] == 2
            assert result["details"]["enrich_artist"] == "Terror"

    def test_duplicate_track_dry_run_prefers_flac_over_larger_m4a(self):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            album_dir = Path(lib) / "Little Simz" / "Lotus"
            album_dir.mkdir(parents=True)
            flac_file = album_dir / "01 - Thief.flac"
            m4a_file = album_dir / "01 - Thief.m4a"
            flac_file.write_bytes(b"\x00" * 1000)
            m4a_file.write_bytes(b"\x00" * 5000)

            tracks = [
                {
                    "album_id": 1353,
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "Thief",
                    "path": str(flac_file),
                    "track_number": 1,
                    "disc_number": 1,
                    "format": "flac",
                    "duration": 240.0,
                    "size": 1000,
                    "bitrate": 800000,
                    "bit_depth": 16,
                    "sample_rate": 44100,
                    "audio_fingerprint": "fingerprint-1",
                },
                {
                    "album_id": 1353,
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "Thief",
                    "path": str(m4a_file),
                    "track_number": 1,
                    "disc_number": 1,
                    "format": "m4a",
                    "duration": 240.0,
                    "size": 5000,
                    "bitrate": 1200000,
                    "bit_depth": 24,
                    "sample_rate": 96000,
                    "audio_fingerprint": "fingerprint-1",
                },
            ]
            tags = {
                "artist": "Little Simz",
                "album": "Lotus",
                "title": "Thief",
                "tracknumber": "1",
            }

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "duplicate_tracks",
                "details": {
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "Thief",
                    "paths": [str(flac_file), str(m4a_file)],
                },
            }

            with (
                patch("crate.repair.get_tracks_by_paths", return_value=tracks),
                patch("crate.repair.read_tags", return_value=tags),
            ):
                result = repair._fix_duplicate_tracks(issue, dry_run=True)

            assert result is not None
            assert result["details"]["keep_path"] == str(flac_file)
            assert result["details"]["remove_paths"] == [str(m4a_file)]

    def _featured_duplicate_resolution(self, tags_by_name: dict):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            album_dir = Path(lib) / "Cult of Luna" / "Mariner"
            album_dir.mkdir(parents=True)
            first = album_dir / "a.flac"
            second = album_dir / "b.flac"
            first.write_bytes(b"\x00" * 1000)
            second.write_bytes(b"\x00" * 1000)
            tracks = [
                {
                    "album_id": 62,
                    "artist": "Cult of Luna",
                    "album": "Mariner",
                    "title": "A Greater Call",
                    "path": str(path),
                    "track_number": 1,
                    "disc_number": 1,
                    "format": "flac",
                    "duration": 499.066,
                    "size": 1000,
                    "bitrate": 854000,
                    "bit_depth": 16,
                    "sample_rate": 44100,
                    "audio_fingerprint": "fingerprint-1",
                }
                for path in (first, second)
            ]
            issue = {
                "check": "duplicate_tracks",
                "details": {
                    "artist": "Cult of Luna",
                    "album": "Mariner",
                    "title": "A Greater Call",
                    "paths": [str(first), str(second)],
                },
            }
            with (
                patch("crate.repair.get_tracks_by_paths", return_value=tracks),
                patch(
                    "crate.repair.read_tags",
                    side_effect=lambda path: tags_by_name[Path(path).name],
                ),
            ):
                return LibraryRepair({"library_path": lib}).duplicate_track_resolution(
                    issue
                )

    def test_duplicate_track_with_featured_track_artist_is_cleanable(self):
        base = {
            "albumartist": "Cult of Luna",
            "album": "Mariner",
            "title": "A Greater Call",
            "tracknumber": "1",
        }
        resolution = self._featured_duplicate_resolution(
            {
                "a.flac": {**base, "artist": "Cult of Luna, Julie Christmas"},
                "b.flac": {**base, "artist": "Cult of Luna"},
            }
        )

        assert not isinstance(resolution, str)

    def test_duplicate_track_with_a_different_album_artist_stays_blocked(self):
        base = {
            "artist": "Cult of Luna",
            "album": "Mariner",
            "title": "A Greater Call",
            "tracknumber": "1",
        }
        resolution = self._featured_duplicate_resolution(
            {
                "a.flac": {**base, "albumartist": "Cult of Luna"},
                "b.flac": {**base, "albumartist": "Various Artists"},
            }
        )

        assert resolution == "file tags disagree on artist, album or title"

    def test_duplicate_track_apply_quarantines_redundant_file(self):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            album_dir = Path(lib) / "Terror" / "Still Suffer"
            album_dir.mkdir(parents=True)
            keep_file = album_dir / "08 - A Deeper Struggle.m4a"
            dupe_file = album_dir / "08 - A Deeper Struggle (1).m4a"
            keep_file.write_bytes(b"\x00" * 2000)
            dupe_file.write_bytes(b"\x00" * 1000)

            tracks = [
                {
                    "album_id": 7,
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "path": str(keep_file),
                    "track_number": 8,
                    "disc_number": 1,
                    "duration": 97.0,
                    "size": 2000,
                    "bitrate": 256000,
                    "audio_fingerprint": "fingerprint-1",
                },
                {
                    "album_id": 7,
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "path": str(dupe_file),
                    "track_number": 8,
                    "disc_number": 1,
                    "duration": 97.0,
                    "size": 1000,
                    "bitrate": 128000,
                    "audio_fingerprint": "fingerprint-1",
                },
            ]
            tag_map = {
                str(keep_file): {
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "tracknumber": "8",
                },
                str(dupe_file): {},
            }

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "duplicate_tracks",
                "details": {
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "paths": [str(keep_file), str(dupe_file)],
                },
            }

            with (
                patch("crate.repair.get_tracks_by_paths", return_value=tracks),
                patch(
                    "crate.repair.read_tags",
                    side_effect=lambda path: tag_map[str(path)],
                ),
                patch("crate.repair.delete_track") as mock_delete_track,
                patch("crate.repair.log_audit") as mock_log_audit,
            ):
                result = repair._fix_duplicate_tracks(
                    issue, dry_run=False, task_id="task-1"
                )

            assert result is not None
            assert result["applied"] is True
            assert dupe_file.exists() is False
            assert (
                Path(lib)
                / ".crate-trash"
                / "tracks"
                / "Terror"
                / "Still Suffer"
                / "08 - A Deeper Struggle (1).m4a"
            ).exists()
            assert keep_file.exists() is True
            mock_delete_track.assert_called_once_with(str(dupe_file))
            mock_log_audit.assert_called_once()
            assert result["details"]["removed_paths"] == [str(dupe_file)]
            assert result["details"]["quarantined_paths"]
            assert result["details"]["enrich_artist"] == "Terror"

    def test_duplicate_track_dry_run_allows_conflicting_fingerprints_with_strong_tags(
        self,
    ):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            album_dir = Path(lib) / "Hatebreed" / "Hatebreed"
            album_dir.mkdir(parents=True)
            first = album_dir / "13 - Merciless Tide.flac"
            second = album_dir / "13 - Merciless Tide (1).flac"
            first.write_bytes(b"\x00" * 1000)
            second.write_bytes(b"\x00" * 1200)

            tracks = [
                {
                    "album_id": 113609,
                    "artist": "Hatebreed",
                    "album": "Hatebreed",
                    "title": "Merciless Tide",
                    "path": str(first),
                    "track_number": 13,
                    "disc_number": 1,
                    "format": "flac",
                    "duration": 160.973,
                    "size": 1000,
                    "bitrate": 1030000,
                    "sample_rate": 44100,
                    "bit_depth": 16,
                    "audio_fingerprint": "fp-1",
                },
                {
                    "album_id": 113609,
                    "artist": "Hatebreed",
                    "album": "Hatebreed",
                    "title": "Merciless Tide",
                    "path": str(second),
                    "track_number": 13,
                    "disc_number": 1,
                    "format": "flac",
                    "duration": 160.973,
                    "size": 1200,
                    "bitrate": 1030000,
                    "sample_rate": 44100,
                    "bit_depth": 16,
                    "audio_fingerprint": "fp-2",
                },
            ]
            tags = {
                "artist": "Hatebreed",
                "album": "Hatebreed",
                "title": "Merciless Tide",
                "tracknumber": "13",
            }

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "duplicate_tracks",
                "details": {
                    "artist": "Hatebreed",
                    "album": "Hatebreed",
                    "title": "Merciless Tide",
                    "paths": [str(first), str(second)],
                },
            }

            with (
                patch("crate.repair.get_tracks_by_paths", return_value=tracks),
                patch("crate.repair.read_tags", return_value=tags),
            ):
                result = repair._fix_duplicate_tracks(issue, dry_run=True)

            assert result is not None
            assert result["details"]["keep_path"] == str(second)
            assert result["details"]["remove_paths"] == [str(first)]
            assert result["details"]["reason"] == (
                "same album/title/track number, near-identical duration, "
                "and matching readable tags"
            )

    def test_duplicate_track_stays_manual_when_fingerprints_conflict_without_tags(self):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            album_dir = Path(lib) / "Terror" / "Still Suffer"
            album_dir.mkdir(parents=True)
            first = album_dir / "08 - A Deeper Struggle.m4a"
            second = album_dir / "08 - A Deeper Struggle (alt).m4a"
            first.write_bytes(b"\x00" * 1000)
            second.write_bytes(b"\x00" * 1000)

            tracks = [
                {
                    "album_id": 7,
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "path": str(first),
                    "track_number": 8,
                    "disc_number": 1,
                    "duration": 97.0,
                    "size": 1000,
                    "bitrate": 128000,
                    "audio_fingerprint": "fp-1",
                },
                {
                    "album_id": 7,
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "path": str(second),
                    "track_number": 8,
                    "disc_number": 1,
                    "duration": 97.0,
                    "size": 1000,
                    "bitrate": 128000,
                    "audio_fingerprint": "fp-2",
                },
            ]

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "duplicate_tracks",
                "details": {
                    "artist": "Terror",
                    "album": "Still Suffer",
                    "title": "A Deeper Struggle",
                    "paths": [str(first), str(second)],
                },
            }

            with (
                patch("crate.repair.get_tracks_by_paths", return_value=tracks),
                patch("crate.repair.read_tags", return_value={}),
            ):
                result = repair._fix_duplicate_tracks(issue, dry_run=True)

            assert result["applied"] is False
            assert (
                result["details"]["reason"]
                == "audio fingerprints differ and the tags are not conclusive"
            )

    def test_duplicate_track_stays_manual_when_metadata_is_broken(self):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            album_dir = Path(lib) / "Little Simz" / "Lotus"
            album_dir.mkdir(parents=True)
            first = album_dir / "01. Thief.m4a"
            second = album_dir / "02. Flood.m4a"
            first.write_bytes(b"\x00" * 1000)
            second.write_bytes(b"\x00" * 1000)

            tracks = [
                {
                    "album_id": 1353,
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "",
                    "path": str(first),
                    "track_number": 0,
                    "disc_number": 0,
                    "format": "m4a",
                    "duration": 0,
                },
                {
                    "album_id": 1353,
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "",
                    "path": str(second),
                    "track_number": 0,
                    "disc_number": 0,
                    "format": "m4a",
                    "duration": 0,
                },
            ]

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "duplicate_tracks",
                "details": {
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "",
                    "paths": [str(first), str(second)],
                },
            }

            with patch("crate.repair.get_tracks_by_paths", return_value=tracks):
                result = repair._fix_duplicate_tracks(issue, dry_run=True)

            assert result["applied"] is False
            assert (
                result["details"]["reason"]
                == "missing artist, album, title or paths to compare"
            )

    def test_shadow_quality_tracks_apply_removes_legacy_upgrade_residue(self):
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            canonical_dir = Path(lib) / "artist-uid" / "album-uid"
            legacy_dir = Path(lib) / "Little Simz" / "2025" / "Lotus"
            canonical_dir.mkdir(parents=True)
            legacy_dir.mkdir(parents=True)
            legacy_first = legacy_dir / "01. Thief.m4a"
            legacy_second = legacy_dir / "02. Flood.m4a"
            legacy_first.write_bytes(b"\x00" * 2000)
            legacy_second.write_bytes(b"\x00" * 2000)

            tracks = [
                {
                    "album_id": 1353,
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "",
                    "path": str(legacy_first),
                    "track_number": 0,
                    "disc_number": 0,
                    "format": "m4a",
                    "duration": 0,
                },
                {
                    "album_id": 1353,
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "title": "",
                    "path": str(legacy_second),
                    "track_number": 0,
                    "disc_number": 0,
                    "format": "m4a",
                    "duration": 0,
                },
            ]

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "shadow_quality_tracks",
                "details": {
                    "album_id": 1353,
                    "artist": "Little Simz",
                    "album": "Lotus",
                    "canonical_album_path": str(canonical_dir),
                    "paths": [str(legacy_first), str(legacy_second)],
                },
            }

            with (
                patch("crate.repair.get_tracks_by_paths", return_value=tracks),
                patch("crate.repair.count_valid_album_tracks", return_value=13),
                patch("crate.repair.delete_track") as mock_delete_track,
                patch("crate.repair.log_audit") as mock_log_audit,
            ):
                result = repair._fix_shadow_quality_tracks(
                    issue, dry_run=False, task_id="task-1"
                )

            assert result is not None
            assert result["applied"] is True
            assert legacy_first.exists() is False
            assert legacy_second.exists() is False
            assert mock_delete_track.call_count == 2
            mock_log_audit.assert_called_once()
            assert result["details"]["removed_paths"] == [
                str(legacy_first),
                str(legacy_second),
            ]

    def test_shadow_quality_tracks_stays_manual_without_valid_replacement(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake_lib"})
        issue = {
            "check": "shadow_quality_tracks",
            "details": {
                "album_id": 1353,
                "artist": "Little Simz",
                "album": "Lotus",
                "canonical_album_path": "/music/canonical",
                "paths": ["/music/legacy/01. Thief.m4a"],
            },
        }

        with patch("crate.repair.count_valid_album_tracks", return_value=0):
            result = repair._fix_shadow_quality_tracks(issue, dry_run=True)

        assert result is None


class TestFolderNamingRepair:
    """Test folder naming repair with actual filesystem operations."""

    def test_move_year_prefix_folder(self):
        """'2020 - Album' should move to '2020/Album' when target doesn't exist."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            artist_dir = Path(lib) / "TestArtist"
            current = artist_dir / "2020 - Great Album"
            expected = artist_dir / "2020" / "Great Album"
            current.mkdir(parents=True)
            (current / "01 - Track.flac").write_bytes(b"\x00" * 100)

            config = {"library_path": lib}
            repair = LibraryRepair(config)

            issue = {
                "check": "folder_naming",
                "auto_fixable": True,
                "details": {
                    "artist": "TestArtist",
                    "current_folder": "2020 - Great Album",
                    "clean_name": "Great Album",
                    "year": "2020",
                    "current_path": str(current),
                    "expected_path": str(expected),
                    "reason": "Year prefix in folder name",
                    "path": str(current),
                },
            }

            with (
                patch("crate.repair.update_album_path_and_name"),
                patch("crate.repair.log_audit"),
            ):
                result = repair._fix_folder_naming(issue, dry_run=False)

            assert result is not None
            assert result["applied"]
            assert result["fs_write"]
            assert expected.is_dir()
            assert (expected / "01 - Track.flac").exists()
            assert not current.exists()

    def test_merge_keeps_higher_quality(self):
        """When both folders exist, FLAC should replace MP3 of the same track."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            artist_dir = Path(lib) / "TestArtist"
            current = artist_dir / "2020 - Album"
            expected = artist_dir / "2020" / "Album"

            current.mkdir(parents=True)
            expected.mkdir(parents=True)

            # Source has FLAC (higher quality)
            (current / "01 - Song.flac").write_bytes(b"\x00" * 5000)
            # Destination has MP3 (lower quality) with same stem
            (expected / "01 - Song.mp3").write_bytes(b"\x00" * 1000)
            # Destination has a track not in source
            (expected / "02 - Bonus.mp3").write_bytes(b"\x00" * 800)

            config = {"library_path": lib}
            repair = LibraryRepair(config)

            issue = {
                "check": "folder_naming",
                "auto_fixable": True,
                "details": {
                    "artist": "TestArtist",
                    "current_folder": "2020 - Album",
                    "clean_name": "Album",
                    "year": "2020",
                    "current_path": str(current),
                    "expected_path": str(expected),
                    "reason": "Year prefix",
                    "path": str(current),
                },
            }

            with (
                patch("crate.repair.merge_album_folder"),
                patch("crate.repair.log_audit"),
            ):
                result = repair._fix_folder_naming(issue, dry_run=False)

            assert result is not None
            assert result["applied"]
            assert result["details"].get("merged")
            # FLAC should be in target, MP3 of same track removed
            assert (expected / "01 - Song.flac").exists()
            assert not (expected / "01 - Song.mp3").exists()
            # Bonus track preserved
            assert (expected / "02 - Bonus.mp3").exists()
            # Source folder removed
            assert not current.exists()

    def test_skip_when_source_not_exists(self):
        """Don't fail when source folder is already gone."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            config = {"library_path": lib}
            repair = LibraryRepair(config)

            issue = {
                "check": "folder_naming",
                "auto_fixable": True,
                "details": {
                    "artist": "TestArtist",
                    "current_folder": "Gone Album",
                    "clean_name": "Gone Album",
                    "year": "2020",
                    "current_path": str(Path(lib) / "TestArtist" / "Gone Album"),
                    "expected_path": str(
                        Path(lib) / "TestArtist" / "2020" / "Gone Album"
                    ),
                    "reason": "test",
                    "path": str(Path(lib) / "TestArtist" / "Gone Album"),
                },
            }

            result = repair._fix_folder_naming(issue, dry_run=False)
            assert result is not None
            assert not result["applied"]
            assert "error" in result["details"]

    def test_dry_run_does_not_move(self):
        """Dry run should report action but not touch filesystem."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            current = Path(lib) / "Artist" / "2020 - Album"
            expected = Path(lib) / "Artist" / "2020" / "Album"
            current.mkdir(parents=True)
            (current / "track.flac").write_bytes(b"\x00")

            config = {"library_path": lib}
            repair = LibraryRepair(config)

            issue = {
                "check": "folder_naming",
                "auto_fixable": True,
                "details": {
                    "artist": "Artist",
                    "current_folder": "2020 - Album",
                    "clean_name": "Album",
                    "year": "2020",
                    "current_path": str(current),
                    "expected_path": str(expected),
                    "reason": "test",
                    "path": str(current),
                },
            }

            result = repair._fix_folder_naming(issue, dry_run=True)
            assert result is not None
            assert not result["applied"]
            # Source should still exist
            assert current.is_dir()
            assert not expected.exists()
            assert (
                result["message"]
                == "Would reorganize album folder for Artist/2020 - Album"
            )

    def test_direct_album_folder_preview_is_executable_not_skipped(self):
        """'Artist/Album' preview should describe the move instead of looking skipped."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            current = Path(lib) / "Audioslave" / "Like A Stone"
            expected = Path(lib) / "Audioslave" / "2002" / "Like A Stone"
            current.mkdir(parents=True)
            (current / "01 - Like A Stone.flac").write_bytes(b"\x00")

            repair = LibraryRepair({"library_path": lib})
            issue = {
                "check": "folder_naming",
                "auto_fixable": True,
                "details": {
                    "artist": "Audioslave",
                    "current_folder": "Like A Stone",
                    "clean_name": "Like A Stone",
                    "year": "2002",
                    "current_path": str(current),
                    "expected_path": str(expected),
                    "reason": "Album directly under artist — should be under 2002/ subdirectory",
                    "path": str(current),
                },
            }

            plan = repair.preview({"issues": [issue]}, auto_only=False)

        assert plan["total"] == 1
        assert plan["executable"] == 1
        assert plan["items"][0]["message"] == (
            "Would reorganize album folder for Audioslave/Like A Stone"
        )


class TestUnindexedFilesRepair:
    def test_detects_old_naming_residue_and_removes(self):
        """'YYYY - AlbumName' with matching 'YYYY/AlbumName' should merge and remove."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            artist = Path(lib) / "Band"
            old_dir = artist / "2019 - Album"
            correct_dir = artist / "2019" / "Album"

            old_dir.mkdir(parents=True)
            correct_dir.mkdir(parents=True)

            # Old dir has a leftover file
            (old_dir / "bonus.flac").write_bytes(b"\x00" * 100)
            # Correct dir has the main tracks
            (correct_dir / "01.flac").write_bytes(b"\x00" * 200)

            config = {"library_path": lib}
            repair = LibraryRepair(config)

            issue = {
                "check": "unindexed_files",
                "auto_fixable": True,
                "details": {"dir": str(old_dir), "count": 1},
            }

            with patch("crate.repair.log_audit"):
                result = repair._fix_unindexed_files(issue, dry_run=False)

            assert result is not None
            assert result["action"] == "remove_duplicate_folder"
            assert result["fs_write"]
            # Old dir should be removed
            assert not old_dir.exists()
            # Bonus file should be merged into correct dir
            assert (correct_dir / "bonus.flac").exists()
            assert (correct_dir / "01.flac").exists()

    def test_triggers_reindex_for_real_unindexed(self):
        """Non-duplicate unindexed files trigger a sync via LibrarySync."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            artist = Path(lib) / "NewBand"
            album_dir = artist / "2023" / "NewAlbum"
            album_dir.mkdir(parents=True)
            (album_dir / "track.flac").write_bytes(b"\x00")

            config = {"library_path": lib}
            repair = LibraryRepair(config)

            issue = {
                "check": "unindexed_files",
                "auto_fixable": True,
                "details": {"dir": str(album_dir), "count": 1},
            }

            mock_syncer_instance = MagicMock()
            with (
                patch(
                    "crate.repair.find_canonical_artist_by_folder", return_value=None
                ),
                patch("crate.repair.log_audit"),
                patch("crate.config.load_config", return_value=config),
                patch(
                    "crate.library_sync.LibrarySync", return_value=mock_syncer_instance
                ),
                patch.object(repair, "_count_artist_tracks", side_effect=[0, 1]),
            ):
                result = repair._fix_unindexed_files(issue, dry_run=False)

            assert result is not None
            assert result["action"] == "reindex_unindexed"
            assert result["applied"] is True
            mock_syncer_instance.sync_artist.assert_called_once()


class TestDuplicateFoldersRepair:
    def test_merge_duplicate_folders(self):
        """Merges contents of duplicate-named folders into the alphabetically first."""
        from crate.repair import LibraryRepair

        with tempfile.TemporaryDirectory() as lib:
            primary_name = "Band - Name"
            duplicate_name = "Band \u2013 Name"
            primary = Path(lib) / primary_name
            duplicate = Path(lib) / duplicate_name
            primary.mkdir()
            duplicate.mkdir()
            (primary / "album1").mkdir()
            (duplicate / "album2").mkdir()

            config = {"library_path": lib}
            repair = LibraryRepair(config)

            issue = {
                "check": "duplicate_folders",
                "auto_fixable": True,
                "details": {"folders": [primary_name, duplicate_name]},
            }

            with patch("crate.repair.log_audit"):
                result = repair._fix_duplicate_folders(issue, dry_run=False)

            assert result is not None
            assert result["applied"]
            assert (primary / "album1").is_dir()
            assert (primary / "album2").is_dir()
            assert not duplicate.exists()

    def test_dry_run_returns_plan(self):
        from crate.repair import LibraryRepair

        config = {"library_path": "/tmp/fake"}
        repair = LibraryRepair(config)

        issue = {
            "check": "duplicate_folders",
            "auto_fixable": True,
            "details": {"folders": ["A", "a"]},
        }

        result = repair._fix_duplicate_folders(issue, dry_run=True)
        assert result is not None
        assert not result["applied"]
        assert result["action"] == "merge_duplicate_folders"


class TestCanonicalMismatchRepair:
    def test_rename_runs_through_artist_merge_lifecycle(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake"})
        issue = {
            "details": {
                "artist": "Source Artist",
                "tag_name": "Canonical Artist",
                "folder": "source-artist",
            }
        }

        with (
            patch("crate.repair.rename_artist", return_value=True) as mock_rename,
            patch(
                "crate.repair.run_artist_merge",
                side_effect=lambda _name, operation: operation(),
            ) as mock_lifecycle,
            patch("crate.repair.log_audit"),
        ):
            result = repair._fix_canonical_mismatch(issue, dry_run=False)

        assert result is not None
        assert result["applied"] is True
        mock_lifecycle.assert_called_once()
        mock_rename.assert_called_once_with(
            "Source Artist", "Canonical Artist", "source-artist"
        )

    def test_dry_run_does_not_start_artist_merge_lifecycle(self):
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake"})
        issue = {
            "details": {
                "artist": "Source Artist",
                "tag_name": "Canonical Artist",
            }
        }

        with patch("crate.repair.run_artist_merge") as mock_lifecycle:
            result = repair._fix_canonical_mismatch(issue, dry_run=True)

        assert result is not None
        assert result["applied"] is False
        mock_lifecycle.assert_not_called()

    def test_stale_artist_identity_is_reported_as_not_applied(self):
        from crate.artist_lifecycle import ArtistIdentityChangedError
        from crate.repair import LibraryRepair

        repair = LibraryRepair({"library_path": "/tmp/fake"})
        issue = {
            "details": {
                "artist": "Source Artist",
                "tag_name": "Canonical Artist",
                "folder": "source-artist",
            }
        }

        with (
            patch(
                "crate.repair.run_artist_merge",
                side_effect=ArtistIdentityChangedError("stale artist"),
            ),
            patch("crate.repair.log_audit") as mock_audit,
        ):
            result = repair._fix_canonical_mismatch(issue, dry_run=False)

        assert result is not None
        assert result["applied"] is False
        assert result["details"]["error"] == "stale artist identity"
        mock_audit.assert_not_called()


class TestRepairOrchestration:
    """Test the top-level repair() method orchestration."""

    def test_skips_non_auto_fixable_when_auto_only(self):
        from crate.repair import LibraryRepair

        config = {"library_path": "/tmp/fake"}
        repair = LibraryRepair(config)

        report = {
            "issues": [
                {"check": "duplicate_albums", "auto_fixable": False, "details": {}},
                {
                    "check": "zombie_artists",
                    "auto_fixable": True,
                    "details": {"artist": "X"},
                },
            ]
        }

        with patch.object(
            repair, "_fix_zombie_artists", return_value={"action": "x", "applied": True}
        ) as mock_z:
            repair.repair(report, dry_run=True, auto_only=True)
            mock_z.assert_called_once()

    def test_global_only_skips_non_global_repairs(self):
        from crate.repair import LibraryRepair

        config = {"library_path": "/tmp/fake"}
        repair = LibraryRepair(config)

        report = {
            "issues": [
                {
                    "check": "artist_layout_fix",
                    "auto_fixable": True,
                    "details": {"artist": "X"},
                },
                {
                    "check": "stale_tracks",
                    "auto_fixable": True,
                    "details": {"path": "/tmp/fake/x.flac"},
                },
            ]
        }

        with (
            patch.object(
                repair,
                "_fix_artist_layout",
                return_value={"action": "layout", "applied": True},
            ) as mock_layout,
            patch.object(
                repair,
                "_fix_stale_tracks",
                return_value={"action": "stale", "applied": True},
            ) as mock_stale,
        ):
            result = repair.repair(
                report, dry_run=True, auto_only=True, global_only=True
            )

        mock_layout.assert_not_called()
        mock_stale.assert_called_once()
        assert len(result["actions"]) == 1
        assert result["actions"][0]["action"] == "stale"

    def test_unknown_check_type_ignored(self):
        from crate.repair import LibraryRepair

        config = {"library_path": "/tmp/fake"}
        repair = LibraryRepair(config)

        report = {
            "issues": [
                {"check": "totally_unknown_check", "auto_fixable": True, "details": {}},
            ]
        }

        result = repair.repair(report, dry_run=True)
        assert result["actions"] == []


VOLUME_SCENARIOS = {
    # scenario: (CRATE_LIBRARY_VOLUMES, markers present, deletions expected)
    "box_missing": ("local,box", ("local",), False),
    "all_present": ("local,box", ("local", "box"), True),
    "unset": (None, (), True),
}


def _library_volumes(monkeypatch, lib: Path, scenario: str) -> bool:
    setting, markers, deletes = VOLUME_SCENARIOS[scenario]
    if setting is None:
        monkeypatch.delenv("CRATE_LIBRARY_VOLUMES", raising=False)
    else:
        monkeypatch.setenv("CRATE_LIBRARY_VOLUMES", setting)
    for name in markers:
        (lib / f".crate-volume-{name}").write_text("")
    return deletes


class TestLibraryVolumeGuardRepair:
    @pytest.mark.parametrize("scenario", sorted(VOLUME_SCENARIOS))
    def test_stale_rows_are_deleted_only_with_all_volumes(
        self, monkeypatch, tmp_path, scenario
    ):
        from crate.repair import LibraryRepair

        deletes = _library_volumes(monkeypatch, tmp_path, scenario)
        album_path = str(tmp_path / "Artist" / "Album")
        track_path = str(tmp_path / "Artist" / "Album" / "01.flac")
        report = {
            "issues": [
                {
                    "id": 1,
                    "check": "stale_albums",
                    "auto_fixable": True,
                    "details": {
                        "artist": "Artist",
                        "album": "Album",
                        "path": album_path,
                    },
                },
                {
                    "id": 2,
                    "check": "stale_tracks",
                    "auto_fixable": True,
                    "details": {"track_path": track_path, "artist": "Artist"},
                },
            ]
        }

        with (
            patch("crate.repair.delete_album") as mock_delete_album,
            patch("crate.repair.delete_track") as mock_delete_track,
            patch("crate.repair.log_audit"),
        ):
            result = LibraryRepair({"library_path": str(tmp_path)}).repair(
                report, dry_run=False, auto_only=False
            )

        if deletes:
            mock_delete_album.assert_called_once_with(album_path)
            mock_delete_track.assert_called_once_with(track_path)
            assert result["summary"]["applied"] == 2
            assert result["summary"]["skipped_missing_volumes"] == 0
            assert result["missing_volumes"] == []
            assert result["resolved_ids"] == [1, 2]
        else:
            mock_delete_album.assert_not_called()
            mock_delete_track.assert_not_called()
            assert result["summary"]["applied"] == 0
            assert result["summary"]["skipped"] == 2
            assert result["summary"]["skipped_missing_volumes"] == 2
            assert result["missing_volumes"] == ["box"]
            assert result["resolved_ids"] == []
            for item in result["item_results"]:
                assert item["outcome"] == "skipped"
                assert "library volumes are missing: box" in item["message"]

    def test_dry_run_preview_is_unchanged_while_a_volume_is_missing(
        self, monkeypatch, tmp_path
    ):
        from crate.repair import LibraryRepair

        _library_volumes(monkeypatch, tmp_path, "box_missing")
        issue = {"details": {"path": str(tmp_path / "Gone"), "album": "Gone"}}

        result = LibraryRepair({"library_path": str(tmp_path)})._fix_stale_albums(
            issue, dry_run=True
        )

        assert "skipped_missing_volumes" not in result
        assert "details" not in result

    @pytest.mark.parametrize(
        "check,fixer,kind",
        [
            ("stale_albums", "_fix_stale_albums", "directory"),
            ("stale_artists", "_fix_stale_entries", "directory"),
            ("stale_tracks", "_fix_stale_tracks", "file"),
        ],
    )
    def test_stale_row_whose_path_is_back_is_kept(
        self, monkeypatch, tmp_path, check, fixer, kind
    ):
        from crate.repair import LibraryRepair

        monkeypatch.delenv("CRATE_LIBRARY_VOLUMES", raising=False)
        path = tmp_path / "Artist" / "Album"
        if kind == "directory":
            path.mkdir(parents=True)
        else:
            path.parent.mkdir(parents=True)
            path.write_bytes(b"audio")
        issue = {
            "details": {
                "artist": "Artist",
                "album": "Album",
                "path": str(path),
                "expected_path": str(path),
                "track_path": str(path),
            }
        }

        with (
            patch("crate.repair.delete_album") as mock_delete_album,
            patch("crate.repair.delete_artist") as mock_delete_artist,
            patch("crate.repair.delete_track") as mock_delete_track,
        ):
            result = getattr(LibraryRepair({"library_path": str(tmp_path)}), fixer)(
                issue, dry_run=False
            )

        assert result["applied"] is False
        assert "exists again" in result["details"]["reason"]
        mock_delete_album.assert_not_called()
        mock_delete_artist.assert_not_called()
        mock_delete_track.assert_not_called()

    @pytest.mark.parametrize("scenario", sorted(VOLUME_SCENARIOS))
    def test_shadow_quality_rows_of_absent_files_wait_for_missing_volumes(
        self, monkeypatch, tmp_path, scenario
    ):
        from crate.repair import LibraryRepair

        deletes = _library_volumes(monkeypatch, tmp_path, scenario)
        canonical_dir = tmp_path / "artist-uid" / "album-uid"
        legacy_dir = tmp_path / "Little Simz" / "2025" / "Lotus"
        canonical_dir.mkdir(parents=True)
        legacy_dir.mkdir(parents=True)
        present = legacy_dir / "01. Thief.m4a"
        present.write_bytes(b"\x00" * 2000)
        absent = legacy_dir / "02. Flood.m4a"
        tracks = [
            {
                "album_id": 1353,
                "title": "",
                "path": str(path),
                "track_number": 0,
                "duration": 0,
            }
            for path in (present, absent)
        ]
        issue = {
            "details": {
                "album_id": 1353,
                "artist": "Little Simz",
                "album": "Lotus",
                "canonical_album_path": str(canonical_dir),
                "paths": [str(present), str(absent)],
            }
        }

        with (
            patch("crate.repair.get_tracks_by_paths", return_value=tracks),
            patch("crate.repair.count_valid_album_tracks", return_value=13),
            patch("crate.repair.delete_track") as mock_delete_track,
            patch("crate.repair.log_audit"),
        ):
            result = LibraryRepair(
                {"library_path": str(tmp_path)}
            )._fix_shadow_quality_tracks(issue, dry_run=False, task_id="task-1")

        if deletes:
            assert result["applied"] is True
            assert mock_delete_track.call_count == 2
            assert present.exists() is False
        else:
            assert result["applied"] is False
            assert result["skipped_missing_volumes"] is True
            mock_delete_track.assert_not_called()
            assert present.exists() is True
