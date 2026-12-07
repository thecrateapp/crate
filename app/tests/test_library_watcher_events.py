"""The library watcher must not subscribe to events it never uses.

Production kept the ``crate-worker`` parent at ~100 % CPU for hours. Watchdog's
default inotify mask includes ``IN_OPEN`` and ``IN_CLOSE_NOWRITE``. Opening a
directory to scan it emits both, so the reconciliation that follows an
``Inotify queue overflowed`` warning (a walk over ~50k directories under
``/music``) produced more than 100k events, which overflowed the 16k queue
again, which triggered another reconciliation: a loop that never ended.

The handler only reacts to created and moved files, so the watch asks the
kernel for exactly that.
"""

import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="inotify is Linux-only"
)


def _start_watcher(tmp_path: Path, monkeypatch):
    from crate import library_watcher

    seen: list[str] = []
    changes: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        library_watcher._EventHandler,
        "on_any_event",
        lambda self, event: seen.append(type(event).__name__),
    )
    watcher = library_watcher.LibraryWatcher(
        {"library_path": str(tmp_path)}, sync=None
    )
    monkeypatch.setattr(
        watcher,
        "_on_change",
        lambda path, is_new_file=False: changes.append((path, is_new_file)),
    )
    watcher.start()
    return watcher, seen, changes


def _wait_for(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def test_watch_mask_is_limited_to_creations_and_moves(tmp_path, monkeypatch):
    from watchdog.observers.inotify_c import InotifyConstants

    watcher, _seen, _changes = _start_watcher(tmp_path, monkeypatch)
    try:
        assert _wait_for(lambda: bool(watcher._observer.emitters))
        mask = next(iter(watcher._observer.emitters)).get_event_mask_from_filter()
    finally:
        watcher.stop()

    assert mask & InotifyConstants.IN_CREATE
    assert mask & InotifyConstants.IN_MOVED_TO
    for unused in (
        InotifyConstants.IN_OPEN,
        InotifyConstants.IN_CLOSE_NOWRITE,
        InotifyConstants.IN_CLOSE_WRITE,
        InotifyConstants.IN_MODIFY,
        InotifyConstants.IN_ATTRIB,
        InotifyConstants.IN_DELETE,
    ):
        assert not mask & unused


def test_reading_the_library_emits_no_events(tmp_path, monkeypatch):
    album = tmp_path / "Artist" / "Album"
    album.mkdir(parents=True)
    tracks = []
    for number in range(20):
        track = album / f"{number:02d}.flac"
        track.write_bytes(b"audio")
        tracks.append(track)

    watcher, seen, _changes = _start_watcher(tmp_path, monkeypatch)
    try:
        assert _wait_for(lambda: bool(watcher._observer.emitters))
        time.sleep(0.3)
        seen.clear()

        # What a playback, an analysis pass or a reconciliation walk does.
        for _ in range(5):
            for track in tracks:
                track.read_bytes()
            list(album.iterdir())
            list(tmp_path.iterdir())
        time.sleep(0.5)
    finally:
        watcher.stop()

    assert seen == []


def test_new_files_are_still_reported(tmp_path, monkeypatch):
    (tmp_path / "Artist" / "Album").mkdir(parents=True)

    watcher, _seen, changes = _start_watcher(tmp_path, monkeypatch)
    try:
        assert _wait_for(lambda: bool(watcher._observer.emitters))
        time.sleep(0.3)
        track = tmp_path / "Artist" / "Album" / "01.flac"
        track.write_bytes(b"audio")

        assert _wait_for(lambda: (str(track), True) in changes)
    finally:
        watcher.stop()


def test_files_moved_into_the_library_are_still_reported(tmp_path, monkeypatch):
    library = tmp_path / "library"
    staging = tmp_path / "staging"
    (library / "Artist" / "Album").mkdir(parents=True)
    staging.mkdir()
    incoming = staging / "01.flac"
    incoming.write_bytes(b"audio")

    watcher, _seen, changes = _start_watcher(library, monkeypatch)
    try:
        assert _wait_for(lambda: bool(watcher._observer.emitters))
        time.sleep(0.3)
        destination = library / "Artist" / "Album" / "01.flac"
        incoming.rename(destination)

        assert _wait_for(lambda: (str(destination), True) in changes)
    finally:
        watcher.stop()


def test_directories_created_after_start_are_watched(tmp_path, monkeypatch):
    watcher, _seen, changes = _start_watcher(tmp_path, monkeypatch)
    try:
        assert _wait_for(lambda: bool(watcher._observer.emitters))
        time.sleep(0.3)
        album = tmp_path / "New Artist" / "New Album"
        album.mkdir(parents=True)
        time.sleep(0.3)
        track = album / "01.flac"
        track.write_bytes(b"audio")

        assert _wait_for(lambda: (str(track), True) in changes)
    finally:
        watcher.stop()
