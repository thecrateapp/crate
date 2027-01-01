"""The ``update_album_tags`` worker handler on legacy and managed library layouts."""

from __future__ import annotations

import struct
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import mutagen
import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

ARTIST = "Marilyn Manson"
ALBUM = "Born Villain (96khz 24bit Vinyl)"
ARTIST_UID = "d4f8aeb9-0000-4000-8000-000000000001"
ALBUM_UID = "34bc4660-0000-4000-8000-000000000002"
TRACK_UIDS = (
    "7a000000-0000-4000-8000-000000000001",
    "7a000000-0000-4000-8000-000000000002",
)

requires_pg = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


def _flac_bytes() -> bytes:
    """A minimal FLAC file: the marker and one STREAMINFO block, no frames."""
    packed = (44_100 << 44) | ((2 - 1) << 41) | ((16 - 1) << 36) | 44_100
    streaminfo = (
        struct.pack(">HH", 4096, 4096)
        + b"\x00" * 6
        + packed.to_bytes(8, "big")
        + b"\x00" * 16
    )
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + streaminfo


def _write_album(album_dir: Path, stems: tuple[str, ...]) -> list[Path]:
    album_dir.mkdir(parents=True)
    tracks = []
    for number, stem in enumerate(stems, start=1):
        track = album_dir / f"{stem}.flac"
        track.write_bytes(_flac_bytes())
        audio = mutagen.File(track, easy=True)
        audio["artist"] = ARTIST
        audio["albumartist"] = ARTIST
        audio["album"] = ALBUM
        audio["date"] = "2012"
        audio["title"] = f"Track {number}"
        audio["tracknumber"] = str(number)
        audio.save()
        tracks.append(track)
    return tracks


def _tags(track: Path) -> dict:
    audio = mutagen.File(track, easy=True)
    return {key: list(values) for key, values in audio.items()}


def _rows(sql: str, **params) -> list[dict]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return [dict(row) for row in session.execute(text(sql), params).mappings()]


def _execute(sql: str, **params) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(text(sql), params)


@contextmanager
def _offline_scan():
    """Keep LibrarySync on mutagen: no crate-cli, native payloads or artwork jobs."""
    with (
        patch("crate.library_sync._read_audio_info_batch_native", return_value={}),
        patch(
            "crate.native_scan.maybe_prepare_native_album_payload", return_value=None
        ),
        patch("crate.library_sync.queue_artwork_materialization"),
    ):
        yield


def _index_album(library: Path, album_dir: Path) -> int:
    from crate.library_sync import LibrarySync

    with _offline_scan():
        result = LibrarySync({"library_path": str(library)}).sync_album(
            album_dir, ARTIST
        )
    # Index rows older than the files, as after any earlier scan, so the
    # re-sync must read the rewritten tags instead of reusing the rows.
    _execute(
        "UPDATE library_tracks SET updated_at = now() - interval '1 day' "
        "WHERE album_id = :album_id",
        album_id=result["album_id"],
    )
    return int(result["album_id"])


def _album(album_id: int) -> dict:
    return _rows(
        "SELECT id, name, artist, year, path, entity_uid::text AS entity_uid "
        "FROM library_albums WHERE id = :id",
        id=album_id,
    )[0]


@contextmanager
def _handler_side_effects():
    with (
        patch("crate.worker_handlers.management.emit_task_event") as events,
        patch("crate.worker_handlers.management.log_audit") as audit,
        patch(
            "crate.worker_handlers.management._broadcast_album_tags_invalidation"
        ) as invalidation,
        _offline_scan(),
    ):
        yield MagicMock(events=events, audit=audit, invalidation=invalidation)


def _run(library: Path, params: dict) -> dict:
    from crate.worker_handlers.management import _handle_update_album_tags

    return _handle_update_album_tags("task-1", params, {"library_path": str(library)})


@pytest.fixture
def library(tmp_path) -> Path:
    root = tmp_path / "music"
    root.mkdir()
    return root


@requires_pg
def test_managed_album_tags_are_written_and_reindexed_in_place(pg_db, library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    tracks = _write_album(album_dir, TRACK_UIDS)
    album_id = _index_album(library, album_dir)
    before = _album(album_id)
    assert before["name"] == ALBUM

    with _handler_side_effects() as effects:
        result = _run(
            library,
            {
                "album_id": album_id,
                "album_entity_uid": before["entity_uid"],
                "album_path": f"{ARTIST_UID}/{ALBUM_UID}",
                "artist_folder": ARTIST,
                "album_folder": ALBUM,
                "album_fields": {"album": "Born Villain", "date": "2013"},
                "track_tags": {f"{TRACK_UIDS[0]}.flac": {"title": "Hey, Cruel World"}},
                "actor_user_id": 42,
            },
        )

    assert result == {"updated": 2, "errors": [], "album_id": album_id}
    assert sorted(album_dir.iterdir()) == sorted(tracks)
    assert _tags(tracks[0])["album"] == ["Born Villain"]
    assert _tags(tracks[0])["date"] == ["2013"]
    assert _tags(tracks[0])["title"] == ["Hey, Cruel World"]
    assert _tags(tracks[1])["title"] == ["Track 2"]

    after = _album(album_id)
    assert after["name"] == "Born Villain"
    assert after["year"] == "2013"
    assert after["artist"] == ARTIST
    assert after["path"] == before["path"] == str(album_dir)
    assert after["entity_uid"] == before["entity_uid"]
    indexed = _rows(
        "SELECT path, album, title FROM library_tracks "
        "WHERE album_id = :album_id ORDER BY path",
        album_id=album_id,
    )
    assert indexed == [
        {"path": str(tracks[0]), "album": "Born Villain", "title": "Hey, Cruel World"},
        {"path": str(tracks[1]), "album": "Born Villain", "title": "Track 2"},
    ]

    effects.invalidation.assert_called_once_with(album_id)
    audit_args = effects.audit.call_args
    assert audit_args.args[:3] == (
        "manual_update_album_tags",
        "album",
        f"{ARTIST}/{ALBUM}",
    )
    assert audit_args.kwargs["user_id"] == 42


@requires_pg
def test_legacy_task_params_still_update_a_legacy_album(pg_db, library):
    album_dir = library / ARTIST / ALBUM
    tracks = _write_album(album_dir, ("01 - Hey, Cruel World",))
    album_id = _index_album(library, album_dir)

    with _handler_side_effects():
        result = _run(
            library,
            {
                "artist_folder": ARTIST,
                "album_folder": ALBUM,
                "album_fields": {"album": "Born Villain"},
                "track_tags": {},
            },
        )

    assert result["updated"] == 1
    assert result["album_id"] == album_id
    assert _tags(tracks[0])["album"] == ["Born Villain"]
    assert _album(album_id)["name"] == "Born Villain"
    assert _album(album_id)["path"] == str(album_dir)


@requires_pg
def test_legacy_task_params_find_a_managed_album_through_its_row(pg_db, library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    tracks = _write_album(album_dir, TRACK_UIDS[:1])
    album_id = _index_album(library, album_dir)

    with _handler_side_effects():
        result = _run(
            library,
            {
                "artist_folder": ARTIST,
                "album_folder": ALBUM,
                "album_fields": {"album": "Born Villain"},
            },
        )

    assert result["updated"] == 1
    assert _tags(tracks[0])["album"] == ["Born Villain"]
    assert _album(album_id)["name"] == "Born Villain"


def test_album_path_outside_the_library_is_refused(tmp_path, library):
    outside = tmp_path / "outside"
    tracks = _write_album(outside, ("01",))

    with _handler_side_effects() as effects:
        result = _run(
            library, {"album_path": "../outside", "album_fields": {"album": "X"}}
        )

    assert "outside the allowed roots" in result["error"]
    assert _tags(tracks[0])["album"] == [ALBUM]
    effects.invalidation.assert_not_called()


@pytest.mark.parametrize(
    "params",
    [
        {"album_path": f"{ARTIST_UID}/{ALBUM_UID}"},
        {"artist_folder": "", "album_folder": ""},
        {},
    ],
)
def test_missing_album_is_reported(library, params):
    with (
        _handler_side_effects(),
        patch("crate.worker_handlers.management.get_library_album", return_value=None),
    ):
        result = _run(library, {**params, "album_fields": {"album": "X"}})

    assert result == {"error": "Album not found"}


def test_failed_reindex_fails_the_task_after_writing_tags(library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    tracks = _write_album(album_dir, TRACK_UIDS[:1])

    with (
        _handler_side_effects() as effects,
        patch(
            "crate.worker_handlers.management._resync_album_after_tag_update",
            side_effect=RuntimeError("duplicate album name"),
        ),
    ):
        result = _run(
            library,
            {
                "album_path": f"{ARTIST_UID}/{ALBUM_UID}",
                "artist_folder": ARTIST,
                "album_fields": {"album": "Born Villain"},
            },
        )

    assert _tags(tracks[0])["album"] == ["Born Villain"]
    assert result["updated"] == 1
    assert "could not be refreshed: duplicate album name" in result["error"]
    effects.invalidation.assert_not_called()


def _run_track(library: Path, params: dict) -> dict:
    from crate.worker_handlers.management import _handle_update_track_tags

    return _handle_update_track_tags("task-2", params, {"library_path": str(library)})


@requires_pg
def test_track_tag_edit_reindexes_the_managed_album(pg_db, library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    tracks = _write_album(album_dir, TRACK_UIDS)
    album_id = _index_album(library, album_dir)
    track_id = _rows(
        "SELECT id FROM library_tracks WHERE path = :path", path=str(tracks[1])
    )[0]["id"]

    with _handler_side_effects() as effects:
        result = _run_track(
            library,
            {
                "filepath": f"{ARTIST_UID}/{ALBUM_UID}/{TRACK_UIDS[1]}.flac",
                "track_id": track_id,
                "tags": {"title": "Overneath the Path of Misery"},
            },
        )

    assert result == {
        "status": "ok",
        "file": f"{TRACK_UIDS[1]}.flac",
        "album_id": album_id,
    }
    assert _tags(tracks[1])["title"] == ["Overneath the Path of Misery"]
    assert sorted(album_dir.iterdir()) == sorted(tracks)
    indexed = _rows(
        "SELECT id, title, path FROM library_tracks WHERE path = :path",
        path=str(tracks[1]),
    )
    assert indexed == [
        {
            "id": track_id,
            "title": "Overneath the Path of Misery",
            "path": str(tracks[1]),
        }
    ]
    assert _album(album_id)["path"] == str(album_dir)
    effects.invalidation.assert_called_once_with(album_id)


@requires_pg
def test_track_tag_edit_of_an_unindexed_file_skips_the_reindex(pg_db, library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    tracks = _write_album(album_dir, TRACK_UIDS[:1])

    with _handler_side_effects() as effects:
        result = _run_track(
            library,
            {
                "filepath": f"{ARTIST_UID}/{ALBUM_UID}/{TRACK_UIDS[0]}.flac",
                "tags": {"title": "Loose"},
            },
        )

    assert result == {"status": "ok", "file": f"{TRACK_UIDS[0]}.flac", "album_id": None}
    assert _tags(tracks[0])["title"] == ["Loose"]
    effects.invalidation.assert_not_called()


def test_failed_track_reindex_fails_the_task_after_writing_tags(library):
    album_dir = library / ARTIST_UID / ALBUM_UID
    tracks = _write_album(album_dir, TRACK_UIDS[:1])

    with (
        _handler_side_effects() as effects,
        patch(
            "crate.worker_handlers.management._resync_track_album_after_tag_update",
            side_effect=RuntimeError("index unavailable"),
        ),
    ):
        result = _run_track(
            library,
            {
                "filepath": f"{ARTIST_UID}/{ALBUM_UID}/{TRACK_UIDS[0]}.flac",
                "tags": {"title": "Written"},
            },
        )

    assert _tags(tracks[0])["title"] == ["Written"]
    assert "could not be refreshed: index unavailable" in result["error"]
    effects.invalidation.assert_not_called()


def test_track_path_outside_the_library_is_refused(tmp_path, library):
    tracks = _write_album(tmp_path / "outside", ("01",))

    with _handler_side_effects():
        result = _run_track(
            library, {"filepath": "../outside/01.flac", "tags": {"title": "X"}}
        )

    assert "outside the allowed roots" in result["error"]
    assert _tags(tracks[0])["title"] == ["Track 1"]


def _write_disc_album(album_dir: Path) -> dict[str, Path]:
    tracks: dict[str, Path] = {}
    for number, disc in enumerate(("CD1", "Disc 2"), start=1):
        (path,) = _write_album(album_dir / disc, ("01",))
        audio = mutagen.File(path, easy=True)
        audio["discnumber"] = str(number)
        audio["title"] = f"Disc {number} Track 1"
        audio.save()
        tracks[f"{disc}/01.flac"] = path
    (hidden,) = _write_album(album_dir / ".staging", ("01",))
    tracks["hidden"] = hidden
    return tracks


def test_album_tags_reach_per_disc_subfolders(library):
    album_dir = library / ARTIST / ALBUM
    tracks = _write_disc_album(album_dir)

    with (
        _handler_side_effects(),
        patch(
            "crate.worker_handlers.management._resync_album_after_tag_update",
            return_value={"album_id": 5},
        ),
    ):
        result = _run(
            library,
            {
                "album_path": f"{ARTIST}/{ALBUM}",
                "artist_folder": ARTIST,
                "album_folder": ALBUM,
                "album_fields": {"album": "Born Villain"},
                "track_tags": {
                    # Shared by both discs: ambiguous, so it matches neither.
                    "01.flac": {"title": "Ambiguous"},
                    "Disc 2/01.flac": {"title": "Disc Two Opener"},
                },
            },
        )

    assert result == {
        "updated": 2,
        "errors": [
            {"file": "01.flac", "error": "File name is shared by several discs"}
        ],
        "album_id": 5,
    }
    assert _tags(tracks["CD1/01.flac"])["album"] == ["Born Villain"]
    assert _tags(tracks["CD1/01.flac"])["title"] == ["Disc 1 Track 1"]
    assert _tags(tracks["Disc 2/01.flac"])["album"] == ["Born Villain"]
    assert _tags(tracks["Disc 2/01.flac"])["title"] == ["Disc Two Opener"]
    assert _tags(tracks["hidden"])["album"] == [ALBUM]


def test_track_edit_keyed_by_a_unique_file_name_still_applies(library):
    album_dir = library / ARTIST / ALBUM
    (first,) = _write_album(album_dir / "CD1", ("01",))
    (second,) = _write_album(album_dir / "CD2", ("02",))

    with (
        _handler_side_effects(),
        patch(
            "crate.worker_handlers.management._resync_album_after_tag_update",
            return_value={"album_id": 5},
        ),
    ):
        result = _run(
            library,
            {
                "album_path": f"{ARTIST}/{ALBUM}",
                "artist_folder": ARTIST,
                "album_folder": ALBUM,
                "album_fields": {},
                "track_tags": {"02.flac": {"title": "Second Disc"}},
            },
        )

    assert result["updated"] == 2
    assert _tags(first)["title"] == ["Track 1"]
    assert _tags(second)["title"] == ["Second Disc"]


@requires_pg
def test_per_disc_album_rename_is_reindexed(pg_db, library):
    album_dir = library / ARTIST / ALBUM
    tracks = _write_disc_album(album_dir)
    album_id = _index_album(library, album_dir)

    with _handler_side_effects():
        result = _run(
            library,
            {
                "album_path": f"{ARTIST}/{ALBUM}",
                "album_id": album_id,
                "artist_folder": ARTIST,
                "album_folder": ALBUM,
                "album_fields": {"album": "Born Villain"},
            },
        )

    assert result["updated"] == 2
    assert _album(album_id)["name"] == "Born Villain"
    indexed = _rows(
        "SELECT path, album FROM library_tracks WHERE album_id = :album_id "
        "ORDER BY path",
        album_id=album_id,
    )
    assert indexed == [
        {"path": str(tracks["CD1/01.flac"]), "album": "Born Villain"},
        {"path": str(tracks["Disc 2/01.flac"]), "album": "Born Villain"},
    ]


def test_legacy_task_params_prefer_the_stored_path_over_a_leftover_folder(library):
    """After a storage migration, a stale Artist/Album folder must not be tagged."""
    leftover = library / ARTIST / ALBUM
    (stale,) = _write_album(leftover, ("01",))
    album_dir = library / ARTIST_UID / ALBUM_UID
    (managed,) = _write_album(album_dir, TRACK_UIDS[:1])

    with (
        _handler_side_effects(),
        patch(
            "crate.worker_handlers.management.get_library_album",
            return_value={"id": 7, "path": str(album_dir)},
        ),
        patch(
            "crate.worker_handlers.management._resync_album_after_tag_update",
            return_value={"album_id": 7},
        ) as resync,
    ):
        result = _run(
            library,
            {
                "artist_folder": ARTIST,
                "album_folder": ALBUM,
                "album_fields": {"album": "Born Villain"},
            },
        )

    assert result["updated"] == 1
    assert _tags(managed)["album"] == ["Born Villain"]
    assert _tags(stale)["album"] == [ALBUM]
    assert resync.call_args.args[0] == album_dir


def test_album_folder_symlinked_out_of_the_library_is_refused(tmp_path, library):
    outside = tmp_path / "other-disk" / "Album"
    (track,) = _write_album(outside, ("01",))
    (library / "Linked").symlink_to(outside.parent, target_is_directory=True)

    with _handler_side_effects() as effects:
        result = _run(
            library, {"album_path": "Linked/Album", "album_fields": {"album": "X"}}
        )

    assert "outside the allowed roots" in result["error"]
    assert _tags(track)["album"] == [ALBUM]
    effects.invalidation.assert_not_called()
