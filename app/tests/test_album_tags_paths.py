"""Album folder resolution for the album tag endpoints (legacy and managed layouts)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from crate.api._deps import album_library_dir, library_relative_path

ARTIST_UID = "d4f8aeb9-0000-4000-8000-000000000001"
ALBUM_UID = "34bc4660-0000-4000-8000-000000000002"


@pytest.fixture
def library(tmp_path) -> Path:
    root = tmp_path / "music"
    root.mkdir()
    return root


def _resolve(library: Path, album: dict | None):
    with patch("crate.api._deps.library_path", return_value=library):
        return album_library_dir(album)


@pytest.mark.parametrize(
    ("stored", "base", "expected"),
    [
        ("/music/Artist/Album", "/music", "Artist/Album"),
        (f"/music/{ARTIST_UID}/{ALBUM_UID}", "/music", f"{ARTIST_UID}/{ALBUM_UID}"),
        ("/music/Artist/Album/01.flac", "/data/library", "Artist/Album/01.flac"),
        ("/data/library/Artist/Album", "/data/library", "Artist/Album"),
        # A sibling that shares the string prefix is not inside the library.
        ("/music-private/Album", "/music", "/music-private/Album"),
        ("/elsewhere/Album", "/music", "/elsewhere/Album"),
    ],
)
def test_library_relative_path(stored, base, expected):
    assert library_relative_path(stored, Path(base)) == expected


def test_resolves_managed_album_from_stored_path(library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    album_dir.mkdir(parents=True)

    resolved = _resolve(library, {"path": str(album_dir), "name": "Born Villain"})

    assert resolved == (album_dir.resolve(), f"{ARTIST_UID}/{ALBUM_UID}")


def test_resolves_legacy_album_from_stored_path(library):
    album_dir = library / "Marilyn Manson" / "Born Villain"
    album_dir.mkdir(parents=True)

    resolved = _resolve(library, {"path": str(album_dir)})

    assert resolved == (album_dir.resolve(), "Marilyn Manson/Born Villain")


def test_maps_default_music_mount_onto_the_library(library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    album_dir.mkdir(parents=True)

    resolved = _resolve(library, {"path": f"/music/{ARTIST_UID}/{ALBUM_UID}"})

    assert resolved == (album_dir.resolve(), f"{ARTIST_UID}/{ALBUM_UID}")


@pytest.mark.parametrize("album", [None, {}, {"path": ""}, {"path": None}])
def test_rejects_unknown_album(library, album):
    assert _resolve(library, album) is None


def test_rejects_missing_folder(library):
    assert _resolve(library, {"path": str(library / ARTIST_UID / ALBUM_UID)}) is None


def test_rejects_folder_outside_the_library(tmp_path, library):
    outside = tmp_path / "music-private" / "Album"
    outside.mkdir(parents=True)

    assert _resolve(library, {"path": str(outside)}) is None


def test_rejects_traversal_out_of_the_library(tmp_path, library):
    (tmp_path / "secret").mkdir()

    assert _resolve(library, {"path": str(library / ".." / "secret")}) is None


def test_rejects_symlink_out_of_the_library(tmp_path, library):
    outside = tmp_path / "other-disk" / "Album"
    outside.mkdir(parents=True)
    (library / "Linked").symlink_to(outside, target_is_directory=True)

    assert _resolve(library, {"path": str(library / "Linked")}) is None


def test_rejects_the_library_root(library):
    assert _resolve(library, {"path": str(library)}) is None
