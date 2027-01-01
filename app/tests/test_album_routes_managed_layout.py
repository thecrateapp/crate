"""Album cover upload and album deletion for albums in the managed (UUID) layout."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

ARTIST = "Marilyn Manson"
ALBUM = "Born Villain (96khz 24bit Vinyl)"
ARTIST_UID = "d4f8aeb9-0000-4000-8000-000000000001"
ALBUM_UID = "34bc4660-0000-4000-8000-000000000002"
MANAGEMENT = "crate.worker_handlers.management"


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), color="black").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def library(tmp_path) -> Path:
    root = tmp_path / "music"
    root.mkdir()
    return root


@pytest.fixture
def managed_album(library) -> dict:
    album_dir = library / ARTIST_UID / ALBUM_UID
    album_dir.mkdir(parents=True)
    (album_dir / "7a000000-0000-4000-8000-000000000001.flac").write_bytes(b"fake")
    return {
        "id": 7,
        "entity_uid": ALBUM_UID,
        "artist": ARTIST,
        "name": ALBUM,
        "path": str(album_dir),
    }


# ── Cover upload ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("route", "getter"),
    [
        ("/api/artwork/albums/7/upload-cover", "get_library_album_by_id"),
        (
            f"/api/artwork/albums/by-entity/{ALBUM_UID}/upload-cover",
            "get_library_album_by_entity_uid",
        ),
    ],
)
def test_cover_upload_queues_the_managed_album_by_id(
    test_app, library, managed_album, route, getter
):
    with (
        patch(f"crate.api.artwork.{getter}", return_value=managed_album),
        patch("crate.api._deps.library_path", return_value=library),
        patch("crate.api.artwork.create_task", return_value="cover-1") as create,
    ):
        response = test_app.post(
            route, files={"file": ("cover.png", _png(), "image/png")}
        )

    assert response.status_code == 200
    assert response.json()["task_id"] == "cover-1"
    task_type, params = create.call_args[0]
    assert task_type == "upload_image"
    assert params["type"] == "cover"
    assert params["album_id"] == 7
    assert (params["artist"], params["album"]) == (ARTIST, ALBUM)
    assert base64.b64decode(params["data_b64"]) == _png()


@pytest.mark.parametrize(
    "album_path",
    [
        None,  # unknown album
        "missing",  # stored folder is gone
        "outside",  # stored folder lies outside the library
    ],
)
def test_cover_upload_rejects_unresolvable_albums(
    test_app, tmp_path, library, managed_album, album_path
):
    album = None
    if album_path == "missing":
        album = {**managed_album, "path": str(library / ARTIST_UID / "gone")}
    elif album_path == "outside":
        outside = tmp_path / "music-private" / "Album"
        outside.mkdir(parents=True)
        album = {**managed_album, "path": str(outside)}

    with (
        patch("crate.api.artwork.get_library_album_by_id", return_value=album),
        patch("crate.api._deps.library_path", return_value=library),
        patch("crate.api.artwork.create_task") as create,
    ):
        response = test_app.post(
            "/api/artwork/albums/7/upload-cover",
            files={"file": ("cover.png", _png(), "image/png")},
        )

    assert response.status_code == 404
    create.assert_not_called()


def _upload_cover(library: Path, params: dict, monkeypatch) -> dict:
    from crate.worker_handlers.artwork import _handle_upload_image

    monkeypatch.setattr(
        "crate.worker_handlers.artwork.set_album_has_cover", lambda _id: None
    )
    monkeypatch.setattr(
        "crate.worker_handlers.artwork.queue_artwork_materialization",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr("crate.worker_handlers.artwork.start_scan", lambda: None)
    for name in ("emit_task_event", "emit_progress"):
        monkeypatch.setattr(
            f"crate.worker_handlers.artwork.{name}", lambda *_a, **_k: None
        )
    import requests

    monkeypatch.setattr(requests, "post", lambda *_a, **_k: MagicMock())
    return _handle_upload_image(
        "task-1",
        {
            "type": "cover",
            "data_b64": base64.b64encode(_png()).decode(),
            **params,
        },
        {"library_path": str(library)},
    )


def test_cover_worker_uses_the_album_row_named_by_id(
    library, managed_album, monkeypatch
):
    by_name = MagicMock(return_value=None)
    monkeypatch.setattr(
        "crate.worker_handlers.artwork.get_library_album_by_id",
        lambda album_id: managed_album if album_id == 7 else None,
    )
    monkeypatch.setattr("crate.worker_handlers.artwork.get_library_album", by_name)

    result = _upload_cover(
        library, {"album_id": 7, "artist": ARTIST, "album": ALBUM}, monkeypatch
    )

    assert result["type"] == "cover"
    assert (Path(managed_album["path"]) / "cover.jpg").is_file()
    by_name.assert_not_called()


def test_cover_worker_still_accepts_name_only_tasks(
    library, managed_album, monkeypatch
):
    monkeypatch.setattr(
        "crate.worker_handlers.artwork.get_library_album",
        lambda artist, album: (
            managed_album if (artist, album) == (ARTIST, ALBUM) else None
        ),
    )

    result = _upload_cover(library, {"artist": ARTIST, "album": ALBUM}, monkeypatch)

    assert result["type"] == "cover"
    assert (Path(managed_album["path"]) / "cover.jpg").is_file()


# ── Album deletion ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("route", "getter"),
    [
        ("/api/manage/albums/7/delete", "get_library_album_by_id"),
        (
            f"/api/manage/albums/by-entity/{ALBUM_UID}/delete",
            "get_library_album_by_entity_uid",
        ),
    ],
)
def test_album_delete_queues_the_managed_album_by_id(
    test_app, managed_album, route, getter
):
    with (
        patch(f"crate.api.management.{getter}", return_value=managed_album),
        patch("crate.api.management.create_task", return_value="delete-1") as create,
    ):
        response = test_app.post(route, json={"mode": "full"})

    assert response.status_code == 200
    assert response.json()["task_id"] == "delete-1"
    create.assert_called_once_with(
        "delete_album",
        {"album_id": 7, "artist": ARTIST, "album": ALBUM, "mode": "full"},
    )


def test_album_delete_of_unknown_album_is_404(test_app):
    with (
        patch("crate.api.management.get_library_album_by_id", return_value=None),
        patch("crate.api.management.create_task") as create,
    ):
        response = test_app.post("/api/manage/albums/999/delete", json={"mode": "full"})

    assert response.status_code == 404
    create.assert_not_called()


@pytest.fixture
def quiet_delete(monkeypatch) -> list[str]:
    deleted: list[str] = []
    monkeypatch.setattr(f"{MANAGEMENT}.db_delete_album", deleted.append)
    monkeypatch.setattr(f"{MANAGEMENT}.emit_task_event", lambda *_a, **_k: None)
    monkeypatch.setattr(f"{MANAGEMENT}.log_audit", lambda *_a, **_k: None)
    monkeypatch.setattr(f"{MANAGEMENT}.start_scan", lambda: None)
    monkeypatch.setattr(f"{MANAGEMENT}.get_library_artist", lambda _name: None)
    return deleted


def test_delete_worker_removes_the_managed_folder_named_by_id(
    library, managed_album, quiet_delete, monkeypatch
):
    from crate.worker_handlers.management import _handle_delete_album

    by_name = MagicMock(return_value=None)
    monkeypatch.setattr(
        f"{MANAGEMENT}.get_library_album_by_id",
        lambda album_id: managed_album if album_id == 7 else None,
    )
    monkeypatch.setattr(f"{MANAGEMENT}.find_album_path", by_name)

    result = _handle_delete_album(
        "task",
        {"album_id": 7, "artist": ARTIST, "album": ALBUM, "mode": "full"},
        {"library_path": str(library)},
    )

    assert result == {"deleted": f"{ARTIST}/{ALBUM}", "mode": "full"}
    assert not Path(managed_album["path"]).exists()
    assert (library / ARTIST_UID).is_dir()
    assert quiet_delete == [managed_album["path"]]
    by_name.assert_not_called()


def test_delete_worker_refuses_a_stored_path_outside_the_library(
    tmp_path, library, managed_album, quiet_delete, monkeypatch
):
    from crate.worker_handlers.management import _handle_delete_album

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    monkeypatch.setattr(
        f"{MANAGEMENT}.get_library_album_by_id",
        lambda _album_id: {**managed_album, "path": str(outside)},
    )

    result = _handle_delete_album(
        "task",
        {"album_id": 7, "artist": ARTIST, "album": ALBUM, "mode": "full"},
        {"library_path": str(library)},
    )

    assert "error" in result
    assert (outside / "keep.txt").exists()
    assert quiet_delete == []


def test_delete_worker_skips_a_vanished_album_without_a_name_lookup(
    library, managed_album, quiet_delete, monkeypatch
):
    """A repeated delete must not fall back to names and hit another album."""
    from crate.worker_handlers.management import _handle_delete_album

    # The artist's other live album, which the year-prefix name lookup matches.
    other = library / "Artist" / "1969 - Abbey Road"
    other.mkdir(parents=True)
    (other / "01.flac").write_bytes(b"fake")
    monkeypatch.setattr(f"{MANAGEMENT}.get_library_album_by_id", lambda _id: None)
    monkeypatch.setattr(f"{MANAGEMENT}.find_album_path", lambda *_args: str(other))

    result = _handle_delete_album(
        "task",
        {"album_id": 42, "artist": "Artist", "album": "Abbey Road", "mode": "full"},
        {"library_path": str(library)},
    )

    assert result == {
        "status": "skipped",
        "reason": "Album no longer exists",
        "album_id": 42,
    }
    assert (other / "01.flac").exists()
    assert quiet_delete == []


def test_cover_worker_does_not_fall_back_to_names_for_a_vanished_album(
    library, managed_album, monkeypatch
):
    other_dir = library / ARTIST / "2012 - Born Villain"
    other_dir.mkdir(parents=True)
    monkeypatch.setattr(
        "crate.worker_handlers.artwork.get_library_album_by_id", lambda _id: None
    )
    monkeypatch.setattr(
        "crate.worker_handlers.artwork.get_library_album",
        lambda *_args: {"id": 8, "path": str(other_dir)},
    )

    result = _upload_cover(
        library, {"album_id": 7, "artist": ARTIST, "album": ALBUM}, monkeypatch
    )

    assert result == {"error": "Album not found"}
    assert not (other_dir / "cover.jpg").exists()
