"""Contract tests for the Tags API router."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


MANAGED_ARTIST_UID = "d4f8aeb9-0000-4000-8000-000000000001"
MANAGED_ALBUM_UID = "34bc4660-0000-4000-8000-000000000002"
MANAGED_TRACK_UID = "7a000000-0000-4000-8000-000000000003"


@pytest.fixture
def library(tmp_path) -> Path:
    root = tmp_path / "music"
    root.mkdir()
    return root


@pytest.fixture
def managed_album(library) -> dict:
    album_dir = library / MANAGED_ARTIST_UID / MANAGED_ALBUM_UID
    album_dir.mkdir(parents=True)
    return {
        "id": 7,
        "entity_uid": MANAGED_ALBUM_UID,
        "artist": "Marilyn Manson",
        "name": "Born Villain (96khz 24bit Vinyl)",
        "path": str(album_dir),
    }


class TestAlbumTagsByID:
    """PUT /api/albums/{album_id}/tags — update album tags by DB ID."""

    def test_enqueues_update_task_for_managed_album(
        self, test_app, library, managed_album
    ):
        with (
            patch(
                "crate.api.tags.get_library_album_by_id", return_value=managed_album
            ) as mock_get,
            patch("crate.api._deps.library_path", return_value=library),
            patch(
                "crate.api.tags.create_task", return_value="tag-task-1"
            ) as mock_create,
        ):
            resp = test_app.put(
                "/api/albums/7/tags",
                json={
                    "artist": "Marilyn Manson",
                    "album": "Born Villain",
                    "date": "2012",
                    "genre": "Industrial Metal",
                },
            )

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "tag-task-1"
        mock_get.assert_called_once_with(7)
        task_type, params = mock_create.call_args[0]
        assert task_type == "update_album_tags"
        assert params["album_path"] == f"{MANAGED_ARTIST_UID}/{MANAGED_ALBUM_UID}"
        assert params["album_id"] == 7
        assert params["album_entity_uid"] == MANAGED_ALBUM_UID
        assert params["artist_name"] == "Marilyn Manson"
        assert params["album_name"] == "Born Villain (96khz 24bit Vinyl)"
        assert params["album_fields"] == {
            "artist": "Marilyn Manson",
            "album": "Born Villain",
            "date": "2012",
            "genre": "Industrial Metal",
        }
        assert "artist_folder" not in params

    def test_enqueues_update_task_for_legacy_album(self, test_app, library):
        album_dir = library / "Tool" / "Lateralus"
        album_dir.mkdir(parents=True)
        album = {"id": 8, "artist": "Tool", "name": "Lateralus", "path": str(album_dir)}
        with (
            patch("crate.api.tags.get_library_album_by_id", return_value=album),
            patch("crate.api._deps.library_path", return_value=library),
            patch(
                "crate.api.tags.create_task", return_value="tag-task-2"
            ) as mock_create,
        ):
            resp = test_app.put(
                "/api/albums/8/tags",
                json={
                    "artist": "Tool",
                    "tracks": {"01 - The Grudge.flac": {"title": "The Grudge"}},
                },
            )

        assert resp.status_code == 200
        params = mock_create.call_args[0][1]
        assert params["album_path"] == "Tool/Lateralus"
        assert params["track_tags"] == {"01 - The Grudge.flac": {"title": "The Grudge"}}

    def test_album_not_found(self, test_app):
        with (
            patch("crate.api.tags.get_library_album_by_id", return_value=None),
            patch("crate.api.tags.create_task") as mock_create,
        ):
            resp = test_app.put("/api/albums/999/tags", json={})

        assert resp.status_code == 404
        mock_create.assert_not_called()

    def test_album_dir_not_found(self, test_app, library, managed_album):
        managed_album["path"] = str(library / MANAGED_ARTIST_UID / "missing")
        with (
            patch("crate.api.tags.get_library_album_by_id", return_value=managed_album),
            patch("crate.api._deps.library_path", return_value=library),
            patch("crate.api.tags.create_task") as mock_create,
        ):
            resp = test_app.put("/api/albums/7/tags", json={})

        assert resp.status_code == 404
        mock_create.assert_not_called()

    def test_album_path_outside_library_is_rejected(
        self, test_app, tmp_path, library, managed_album
    ):
        outside = tmp_path / "music-private" / "Album"
        outside.mkdir(parents=True)
        managed_album["path"] = str(outside)
        with (
            patch("crate.api.tags.get_library_album_by_id", return_value=managed_album),
            patch("crate.api._deps.library_path", return_value=library),
            patch("crate.api.tags.create_task") as mock_create,
        ):
            resp = test_app.put("/api/albums/7/tags", json={})

        assert resp.status_code == 404
        mock_create.assert_not_called()

    def test_requires_admin(self, test_app, managed_album):
        with (
            patch("crate.api.tags.get_library_album_by_id", return_value=managed_album),
            patch(
                "crate.api.tags.require_permission", side_effect=Exception("forbidden")
            ),
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.put("/api/albums/1/tags", json={})

    def test_updates_only_supplied_fields(self, test_app, library, managed_album):
        with (
            patch("crate.api.tags.get_library_album_by_id", return_value=managed_album),
            patch("crate.api._deps.library_path", return_value=library),
            patch(
                "crate.api.tags.create_task", return_value="tag-task-3"
            ) as mock_create,
        ):
            resp = test_app.put(
                "/api/albums/7/tags",
                json={"genre": "Alternative Metal"},
            )

        assert resp.status_code == 200
        params = mock_create.call_args[0][1]
        assert params["album_fields"] == {"genre": "Alternative Metal"}


class TestAlbumTagsByEntityUID:
    """PUT /api/albums/by-entity/{album_entity_uid}/tags — update album tags by entity UID."""

    def test_enqueues_update_task(self, test_app, library, managed_album):
        with (
            patch(
                "crate.api.tags.get_library_album_by_entity_uid",
                return_value=managed_album,
            ) as mock_get,
            patch("crate.api._deps.library_path", return_value=library),
            patch(
                "crate.api.tags.create_task", return_value="tag-task-e1"
            ) as mock_create,
        ):
            resp = test_app.put(
                f"/api/albums/by-entity/{MANAGED_ALBUM_UID}/tags",
                json={"album": "Born Villain", "date": "2012"},
            )

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "tag-task-e1"
        mock_get.assert_called_once_with(MANAGED_ALBUM_UID)
        params = mock_create.call_args[0][1]
        assert params["album_path"] == f"{MANAGED_ARTIST_UID}/{MANAGED_ALBUM_UID}"
        assert params["album_fields"] == {"album": "Born Villain", "date": "2012"}

    def test_entity_uid_not_found(self, test_app):
        uid = "123e4567-e89b-12d3-a456-426614174999"
        with patch("crate.api.tags.get_library_album_by_entity_uid", return_value=None):
            resp = test_app.put(f"/api/albums/by-entity/{uid}/tags", json={})

        assert resp.status_code == 404

    def test_requires_admin(self, test_app, managed_album):
        with (
            patch(
                "crate.api.tags.get_library_album_by_entity_uid",
                return_value=managed_album,
            ),
            patch(
                "crate.api.tags.require_permission", side_effect=Exception("forbidden")
            ),
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.put(f"/api/albums/by-entity/{MANAGED_ALBUM_UID}/tags", json={})


class TestTrackTagsByID:
    """PUT /api/tracks/{track_id}/tags — update track tags by DB ID."""

    def test_enqueues_update_task(self, test_app):
        with (
            patch(
                "crate.api.tags.get_track_path_by_id",
                return_value="/music/Artist/Album/01 - Track.flac",
            ),
            patch("crate.api.tags.library_path", return_value=Path("/music")),
            patch("crate.api.tags.safe_path") as mock_safe,
            patch(
                "crate.api.tags.create_task", return_value="track-tag-1"
            ) as mock_create,
        ):
            mock_file = MagicMock()
            mock_file.is_file.return_value = True
            mock_safe.return_value = mock_file

            resp = test_app.put(
                "/api/tracks/42/tags",
                json={"title": "New Title", "artist": "New Artist"},
            )

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "track-tag-1"
        params = mock_create.call_args[0][1]
        assert params["filepath"] == "Artist/Album/01 - Track.flac"
        assert params["tags"] == {"title": "New Title", "artist": "New Artist"}

    def test_enqueues_with_empty_tags(self, test_app):
        with (
            patch(
                "crate.api.tags.get_track_path_by_id",
                return_value="/music/Artist/Album/01.flac",
            ),
            patch("crate.api.tags.library_path", return_value=Path("/music")),
            patch("crate.api.tags.safe_path") as mock_safe,
            patch(
                "crate.api.tags.create_task", return_value="track-tag-2"
            ) as mock_create,
        ):
            mock_file = MagicMock()
            mock_file.is_file.return_value = True
            mock_safe.return_value = mock_file

            resp = test_app.put("/api/tracks/42/tags", json={})

        assert resp.status_code == 200
        params = mock_create.call_args[0][1]
        assert params["filepath"] == "Artist/Album/01.flac"
        assert params["tags"] == {}

    def test_enqueues_update_task_for_managed_track(self, test_app, library):
        track = (
            library
            / MANAGED_ARTIST_UID
            / MANAGED_ALBUM_UID
            / f"{MANAGED_TRACK_UID}.flac"
        )
        track.parent.mkdir(parents=True)
        track.write_bytes(b"fake")
        with (
            patch("crate.api.tags.get_track_path_by_id", return_value=str(track)),
            patch("crate.api.tags.library_path", return_value=library),
            patch(
                "crate.api.tags.create_task", return_value="track-tag-m"
            ) as mock_create,
        ):
            resp = test_app.put("/api/tracks/42/tags", json={"title": "Overneath"})

        assert resp.status_code == 200
        params = mock_create.call_args[0][1]
        assert params["filepath"] == (
            f"{MANAGED_ARTIST_UID}/{MANAGED_ALBUM_UID}/{MANAGED_TRACK_UID}.flac"
        )

    def test_track_not_found_in_db(self, test_app):
        with patch("crate.api.tags.get_track_path_by_id", return_value=None):
            resp = test_app.put("/api/tracks/999/tags", json={})

        assert resp.status_code == 404

    def test_file_not_found_on_disk(self, test_app):
        with (
            patch(
                "crate.api.tags.get_track_path_by_id",
                return_value="/music/Artist/Album/01.flac",
            ),
            patch("crate.api.tags.library_path", return_value=Path("/music")),
            patch("crate.api.tags.safe_path") as mock_safe,
        ):
            mock_file = MagicMock()
            mock_file.is_file.return_value = False
            mock_safe.return_value = mock_file

            resp = test_app.put("/api/tracks/42/tags", json={})

        assert resp.status_code == 404

    def test_path_traversal_blocked(self, test_app):
        with (
            patch(
                "crate.api.tags.get_track_path_by_id",
                return_value="/music/../../etc/passwd",
            ),
            patch("crate.api.tags.library_path", return_value=Path("/music")),
            patch("crate.api.tags.safe_path", return_value=None),
        ):
            resp = test_app.put("/api/tracks/42/tags", json={})

        assert resp.status_code == 404

    def test_requires_admin(self, test_app):
        with (
            patch(
                "crate.api.tags.get_track_path_by_id",
                return_value="/music/Artist/Album/Track.flac",
            ),
            patch(
                "crate.api.tags.require_permission", side_effect=Exception("forbidden")
            ),
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.put("/api/tracks/1/tags", json={})

    def test_handles_music_prefix_path(self, test_app):
        with (
            patch(
                "crate.api.tags.get_track_path_by_id",
                return_value="/music/Artist/Album/Track.flac",
            ),
            patch("crate.api.tags.library_path", return_value=Path("/data/library")),
            patch("crate.api.tags.safe_path") as mock_safe,
            patch(
                "crate.api.tags.create_task", return_value="track-tag-3"
            ) as mock_create,
        ):
            mock_file = MagicMock()
            mock_file.is_file.return_value = True
            mock_safe.return_value = mock_file

            resp = test_app.put(
                "/api/tracks/42/tags",
                json={"title": "Track"},
            )

        assert resp.status_code == 200
        params = mock_create.call_args[0][1]
        assert params["filepath"] == "Artist/Album/Track.flac"


class TestTagsAuth:
    """Auth requirements for all tag endpoints."""

    def test_album_tags_by_id_requires_admin(self, test_app):
        with (
            patch("crate.api.tags.get_library_album_by_id", return_value=None),
            patch(
                "crate.api.tags.require_permission", side_effect=Exception("forbidden")
            ),
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.put("/api/albums/1/tags", json={})

    def test_album_tags_by_entity_uid_requires_admin(self, test_app):
        uid = "123e4567-e89b-12d3-a456-426614174000"
        with (
            patch("crate.api.tags.get_library_album_by_entity_uid", return_value=None),
            patch(
                "crate.api.tags.require_permission", side_effect=Exception("forbidden")
            ),
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.put(f"/api/albums/by-entity/{uid}/tags", json={})

    def test_track_tags_requires_admin(self, test_app):
        with (
            patch(
                "crate.api.tags.get_track_path_by_id",
                return_value="/music/Artist/Album/Track.flac",
            ),
            patch(
                "crate.api.tags.require_permission", side_effect=Exception("forbidden")
            ),
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.put("/api/tracks/1/tags", json={})
