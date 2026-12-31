"""Batch mode of ``soulseek_download`` (discography items)."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from crate.worker_handlers import soulseek_discography_download as mod


def _file(name: str, user: str = "u1", folder: str = "Album") -> dict:
    return {"filename": f"@@{user}\\{folder}\\{name}", "size": 100}


def _download(name: str, state: str, user: str = "u1", folder: str = "Album") -> dict:
    return {
        "id": f"{user}-{folder}-{name}",
        "username": user,
        "directory": f"@@{user}\\{folder}",
        "filename": name,
        "fullPath": f"@@{user}\\{folder}\\{name}",
        "size": 100,
        "state": state,
    }


DONE = "Completed, Succeeded"
ERR = "Completed, Errored"
QUEUED = "Queued, Remotely"


def _candidate(
    user: str, names: list[str], expected: int | None = None, folder: str = "Album"
) -> dict:
    return {
        "username": user,
        "folder": f"{user}\\{folder}",
        "files": [_file(n, user, folder) for n in names],
        "file_count": len(names),
        "expected_track_count": len(names) if expected is None else expected,
    }


def _params(candidates: list[dict], **extra) -> dict:
    first = candidates[0]
    return {
        "artist": "Artist",
        "album": "Album",
        "entity_type": "album",
        "discography_batch_id": "b1",
        "discography_item_id": 7,
        "candidates": candidates,
        "username": first["username"],
        "files": [f["filename"] for f in first["files"]],
        "file_count": first["file_count"],
        **extra,
    }


class Env:
    def __init__(self, tmp_path):
        self.config = {
            "library_path": str(tmp_path / "lib"),
            "downloads_path": str(tmp_path / "dl"),
        }
        (tmp_path / "dl").mkdir()
        self.downloads_root = tmp_path / "dl"
        self.download_calls: list[tuple[str, list[dict]]] = []
        self.enqueue_ok: dict[str, bool] = {}
        self.listing = lambda: []
        self.cancelled = False
        self.finished: list[dict] = []
        self.moves: list[tuple] = []
        self.alt_calls: list[tuple] = []
        self.quarantined: list[int] = []
        self.unquarantined: list[int] = []
        self.completed_events: list[dict] = []
        self.synced: list[tuple] = []
        self.now = 0.0
        self.moved_count: int | None = None  # None: every file is moved
        self.on_download = None
        self.materialize = True
        self.no_files_for: set[str] = set()
        self.cancelled_transfers: list[dict] = []
        self.finalized: list[dict] = []


@pytest.fixture
def env(monkeypatch, tmp_path):
    e = Env(tmp_path)

    def download_files(username, files):
        e.download_calls.append((username, files))
        if e.on_download:
            e.on_download()
        if e.enqueue_ok.get(username, True):
            return {"enqueued": list(files), "failed": []}
        return {"enqueued": [], "failed": list(files)}

    def get_downloads():
        rows = e.listing()
        if e.materialize:
            # A completed transfer leaves its file in the downloads dir.
            for row in rows:
                if row.get("state") == DONE and row["username"] not in e.no_files_for:
                    directory = row["directory"].replace("\\", "/")
                    target = e.downloads_root / directory / row["filename"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"x")
        return rows

    fake = SimpleNamespace(
        download_files=download_files,
        get_downloads=get_downloads,
        cancel_downloads=lambda rows: e.cancelled_transfers.extend(rows) or len(rows),
    )
    monkeypatch.setattr(mod, "soulseek", fake)
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(mod, "_now", lambda: e.now)
    monkeypatch.setattr(mod, "is_cancelled", lambda _t: e.cancelled)
    monkeypatch.setattr(mod, "emit_task_event", lambda *a, **k: None)
    monkeypatch.setattr(mod, "emit_progress", lambda *a, **k: None)
    monkeypatch.setattr(mod, "_emit_acquisition_domain_event", lambda *a, **k: None)
    monkeypatch.setattr(
        mod, "get_library_album_by_id", lambda _id: {"path": "/music/old"}
    )
    monkeypatch.setattr(
        mod, "quarantine_album", lambda aid, _t: e.quarantined.append(aid) or True
    )
    monkeypatch.setattr(
        mod, "unquarantine_album", lambda aid: e.unquarantined.append(aid) or True
    )
    monkeypatch.setattr(
        mod,
        "finish_discography_item",
        lambda item_id, **kw: e.finished.append({"item_id": item_id, **kw}),
    )

    def move(config, artist, album, completed, **kw):
        e.moves.append((config, artist, album, completed, kw))
        lib_dir = tmp_path / "lib" / "Album"
        lib_dir.mkdir(parents=True, exist_ok=True)
        installed_audio, installed_other = [], []
        wanted = completed if e.moved_count is None else completed[: e.moved_count]
        for row in wanted:
            directory = row["directory"].replace("\\", "/")
            src = e.downloads_root / directory / row["filename"]
            dest = lib_dir / f"{directory.replace('/', '_')}_{row['filename']}"
            if src.exists():
                src.replace(dest)
            else:
                dest.write_bytes(b"x")
            audio = dest.suffix.lower() in {".flac", ".mp3"}
            (installed_audio if audio else installed_other).append(str(dest))
        return {
            "artist": artist,
            "album": album,
            "path": str(lib_dir),
            "moved": len(installed_audio) + len(installed_other),
            "installed_audio": installed_audio,
            "installed_other": installed_other,
        }

    monkeypatch.setattr(mod, "_move_soulseek_completed_files", move)
    monkeypatch.setattr(
        mod,
        "_emit_acquisition_completed_for_albums",
        lambda **kw: e.completed_events.append(kw),
    )
    monkeypatch.setattr(
        mod,
        "_search_alternate_peers",
        lambda *a, **k: e.alt_calls.append(a) or [],
    )
    monkeypatch.setattr(
        mod, "_finalize_upgrade_quarantine", lambda **kw: e.finalized.append(kw)
    )

    class FakeSync:
        def __init__(self, config):
            pass

        def sync_album(self, path, artist):
            e.synced.append((str(path), artist))

    monkeypatch.setattr("crate.library_sync.LibrarySync", FakeSync)
    return e


def test_batch_mode_starts_its_own_transfers(env):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]

    mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert env.download_calls == [
        ("u1", [{"filename": f["filename"], "size": 100} for f in cand["files"]])
    ]


def test_rejected_candidate_moves_to_next(env):
    env.enqueue_ok["u1"] = False
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])
    env.listing = lambda: [
        _download("01.flac", DONE, "u2"),
        _download("02.flac", DONE, "u2"),
    ]

    result = mod.handle_discography_soulseek_download(
        "t1", _params([c1, c2]), env.config
    )

    assert [c[0] for c in env.download_calls] == ["u1", "u2"]
    assert result["moved"] == 2
    assert env.finished[0]["status"] == "completed"


def test_queued_too_long_moves_to_next_candidate(env):
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])
    env.listing = lambda: [
        _download("01.flac", QUEUED, "u1"),
        _download("02.flac", QUEUED, "u1"),
        _download("01.flac", DONE, "u2"),
        _download("02.flac", DONE, "u2"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert [c[0] for c in env.download_calls] == ["u1", "u2"]
    assert env.finished[0]["status"] == "completed"


def test_mostly_failed_moves_to_next_candidate(env):
    c1 = _candidate("u1", ["01.flac", "02.flac", "03.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac", "03.flac"])
    env.listing = lambda: [
        _download("01.flac", DONE, "u1"),
        _download("02.flac", ERR, "u1"),
        _download("03.flac", ERR, "u1"),
        *[_download(f"0{i}.flac", DONE, "u2") for i in (1, 2, 3)],
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.alt_calls == []
    assert [c[0] for c in env.download_calls] == ["u1", "u2"]


def test_vanished_transfers_count_as_failed_candidate(env):
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    env.listing = lambda: [
        _download("01.flac", DONE, "u2", "AlbumB"),
        _download("02.flac", DONE, "u2", "AlbumB"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert [c[0] for c in env.download_calls] == ["u1", "u2"]
    assert env.finished[0]["status"] == "completed"


def test_vanished_transfers_with_files_on_disk_count_as_completed(env):
    album_dir = env.downloads_root / "u1" / "Album"
    album_dir.mkdir(parents=True)
    (album_dir / "01.flac").write_bytes(b"a")
    (album_dir / "02.flac").write_bytes(b"b")
    env.listing = lambda: []
    cand = _candidate("u1", ["01.flac", "02.flac"])

    mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert len(env.moves) == 1
    assert len(env.moves[0][3]) == 2
    assert env.finished[0]["status"] == "completed"


def test_partial_failure_uses_alternate_peers_before_next_candidate(env, monkeypatch):
    cand = _candidate("u1", ["01.flac", "02.flac", "03.flac"])
    other = _candidate("u2", ["01.flac", "02.flac", "03.flac"])
    state = {
        "rows": [
            _download("01.flac", DONE),
            _download("02.flac", DONE),
            _download("03.flac", ERR),
        ]
    }
    env.listing = lambda: state["rows"]

    def alt(*args):
        env.alt_calls.append(args)
        # An unrelated peer also has a completed "03.flac": it must not count.
        state["rows"] = [
            _download("01.flac", DONE),
            _download("02.flac", DONE),
            _download("03.flac", ERR),
            _download("03.flac", DONE, "u9"),
        ]
        return [{"username": "u9", "filename": "@@u9\\Album\\03.flac"}]

    monkeypatch.setattr(mod, "_search_alternate_peers", alt)
    result = mod.handle_discography_soulseek_download(
        "t1", _params([cand, other]), env.config
    )

    assert len(env.alt_calls) == 1
    assert env.alt_calls[0][2] == "u1"
    assert [c[0] for c in env.download_calls] == ["u1"]
    assert result["completed"] == 3
    assert env.finished[0]["status"] == "completed"


def test_incomplete_after_all_candidates_is_set_aside_not_imported(env):
    album_dir = env.downloads_root / "Album"
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])
    env.listing = lambda: [
        _download("01.flac", DONE, "u1"),
        _download("02.flac", ERR, "u1"),
        _download("01.flac", ERR, "u2"),
        _download("02.flac", ERR, "u2"),
    ]

    result = mod.handle_discography_soulseek_download(
        "t1", _params([c1, c2]), env.config
    )

    assert env.moves == []
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert (target / "01.flac").is_file()
    assert not (album_dir / "01.flac").exists()
    assert env.finished[0]["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2"
    assert env.finished[0]["result"] == {"set_aside": str(target)}
    assert result["status"] == "failed"
    assert result["error"] == "incomplete"
    # An incomplete album is an expected outcome: the actor skips Sentry.
    assert result["expected"] is True


def test_incomplete_upgrade_restores_quarantined_album(env):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [
        _download("01.flac", ERR),
        _download("02.flac", ERR),
    ]

    mod.handle_discography_soulseek_download(
        "t1", _params([cand], upgrade_album_id=5), env.config
    )

    assert env.quarantined == [5]
    assert env.unquarantined == [5]
    assert env.moves == []


def test_complete_download_imports_and_marks_item_completed(env):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert len(env.moves) == 1
    assert env.moves[0][1:3] == ("Artist", "Album")
    assert env.moves[0][4] == {"replace_existing_audio": False}
    assert env.synced
    assert env.completed_events[0]["moved_albums"][0]["moved"] == 2
    assert env.finished == [
        {
            "item_id": 7,
            "status": "completed",
            "result": {"moved": 2, "username": "u1", "folder": "u1\\Album"},
        }
    ]
    assert result == {
        "artist": "Artist",
        "album": "Album",
        "source": "soulseek",
        "moved": 2,
        "completed": 2,
    }


def test_complete_upgrade_finalizes_quarantine(env):
    finalized = env.finalized
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: [_download("01.flac", DONE)]

    mod.handle_discography_soulseek_download(
        "t1", _params([cand], upgrade_album_id=5), env.config
    )

    assert env.moves[0][4] == {"replace_existing_audio": True}
    assert finalized[0]["upgrade_album_id"] == 5
    assert finalized[0]["original_album_path"] == "/music/old"


def test_stops_trying_candidates_after_task_deadline(env):
    env.enqueue_ok["u1"] = False
    env.on_download = lambda: setattr(env, "now", mod.TASK_DEADLINE_SECONDS + 1)
    c1 = _candidate("u1", ["01.flac"])
    c2 = _candidate("u2", ["01.flac"])

    result = mod.handle_discography_soulseek_download(
        "t1", _params([c1, c2]), env.config
    )

    assert [c[0] for c in env.download_calls] == ["u1"]
    assert result["status"] == "failed"
    assert env.finished[0]["status"] == "failed"


def test_cancelled_batch_download_marks_item_failed(env):
    env.cancelled = True
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: [_download("01.flac", QUEUED)]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result == {"status": "cancelled"}
    assert env.finished[0]["status"] == "failed"
    assert env.moves == []


def test_set_aside_incomplete_download_keeps_colliding_names(tmp_path):
    root = tmp_path / "dl"
    (root / "u1" / "CD1").mkdir(parents=True)
    (root / "u1" / "CD2").mkdir(parents=True)
    (root / "u1" / "CD1" / "01.flac").write_bytes(b"1")
    (root / "u1" / "CD2" / "01.flac").write_bytes(b"2")
    completed = [
        {"fullPath": "u1\\CD1\\01.flac", "directory": "u1\\CD1", "filename": "01.flac"},
        {"fullPath": "u1\\CD2\\01.flac", "directory": "u1\\CD2", "filename": "01.flac"},
    ]

    path = mod.set_aside_incomplete_download(
        {"downloads_path": str(root)}, completed, batch_id="b1", item_id=7
    )

    target = root / "_discography_failed" / "b1" / "7"
    assert path == str(target)
    assert len(list(target.iterdir())) == 2


# --- every exit finishes the item -------------------------------------------


def _assert_closed_as_failed(env, *, upgrade: bool = True):
    assert len(env.finished) == 1
    assert env.finished[0]["status"] == "failed"
    assert env.finished[0]["error"]
    if upgrade:
        assert env.unquarantined == [5]


def test_exception_in_candidate_loop_fails_item_and_propagates(env):
    cand = _candidate("u1", ["01.flac"])

    def boom():
        raise RuntimeError("slskd exploded")

    env.listing = boom

    with pytest.raises(RuntimeError, match="slskd exploded"):
        mod.handle_discography_soulseek_download(
            "t1", _params([cand], upgrade_album_id=5), env.config
        )

    _assert_closed_as_failed(env)
    assert "RuntimeError" in env.finished[0]["error"]


def test_exception_during_move_fails_item_and_propagates(env, monkeypatch):
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: [_download("01.flac", DONE)]

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(mod, "_move_soulseek_completed_files", boom)

    with pytest.raises(OSError, match="disk full"):
        mod.handle_discography_soulseek_download(
            "t1", _params([cand], upgrade_album_id=5), env.config
        )

    _assert_closed_as_failed(env)


def test_set_aside_failure_fails_item_and_propagates(env, monkeypatch):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", ERR), _download("02.flac", ERR)]

    def boom(*a, **k):
        raise OSError("read-only filesystem")

    monkeypatch.setattr(mod, "set_aside_incomplete_download", boom)

    with pytest.raises(OSError, match="read-only"):
        mod.handle_discography_soulseek_download(
            "t1", _params([cand], upgrade_album_id=5), env.config
        )

    _assert_closed_as_failed(env)


def test_base_exception_such_as_time_limit_fails_item(env):
    cand = _candidate("u1", ["01.flac"])

    class TimeLimit(BaseException):
        pass

    def boom():
        raise TimeLimit()

    env.listing = boom

    with pytest.raises(TimeLimit):
        mod.handle_discography_soulseek_download(
            "t1", _params([cand], upgrade_album_id=5), env.config
        )

    _assert_closed_as_failed(env)


def test_failing_item_update_does_not_mask_original_exception(env, monkeypatch):
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: (_ for _ in ()).throw(RuntimeError("original"))

    def broken_finish(*a, **k):
        raise ConnectionError("db down")

    monkeypatch.setattr(mod, "finish_discography_item", broken_finish)

    with pytest.raises(RuntimeError, match="original"):
        mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)


# --- only count what was really imported ------------------------------------


def _assert_set_aside_and_failed(env, expected_names):
    assert env.finalized == []
    assert env.finished[0]["status"] == "failed"
    assert env.finished[0]["error"].startswith("incomplete")
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert sorted(p.name for p in target.iterdir()) == expected_names
    assert env.unquarantined == [5]


def test_complete_transfer_where_move_finds_no_files_is_set_aside(env):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]
    env.moved_count = 0

    result = mod.handle_discography_soulseek_download(
        "t1", _params([cand], upgrade_album_id=5), env.config
    )

    assert result["status"] == "failed"
    assert env.finished[0]["error"] == ("incomplete upgrade: 0/2")
    _assert_set_aside_and_failed(env, ["01.flac", "02.flac"])


def test_complete_transfer_where_move_finds_fewer_files_is_set_aside(env):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]
    env.moved_count = 1

    result = mod.handle_discography_soulseek_download(
        "t1", _params([cand], upgrade_album_id=5), env.config
    )

    assert result["status"] == "failed"
    assert result["partial"] is True
    assert env.finished[0]["error"] == ("incomplete upgrade: 1/2")
    # the installed track is rolled back out of the library, the other one never left
    _assert_set_aside_and_failed(env, ["02.flac", "@@u1_Album_01.flac"])


def test_complete_transfer_with_files_missing_on_disk_is_not_imported(env):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.materialize = False
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]

    mod.handle_discography_soulseek_download(
        "t1", _params([cand], upgrade_album_id=5), env.config
    )

    assert env.moves == []
    assert env.finished[0]["error"] == "incomplete: 0/2"
    assert env.unquarantined == [5]


# --- transient slskd errors --------------------------------------------------


def test_single_empty_poll_is_not_vanished(env):
    c1 = _candidate("u1", ["01.flac"])
    c2 = _candidate("u2", ["01.flac"], folder="Other")
    polls = iter([[], [_download("01.flac", DONE)]])
    env.listing = lambda: next(polls)

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert [c[0] for c in env.download_calls] == ["u1"]
    assert env.finished[0]["status"] == "completed"


def test_poll_reports_vanished_only_after_three_empty_polls(env):
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        return []

    env.listing = listing

    outcome = mod.poll_candidate_transfer(
        "t1",
        username="u1",
        files=[_file("01.flac")],
        max_wait_seconds=1200,
        queued_timeout_seconds=600,
        download_root=env.downloads_root,
    )

    assert outcome.reason == "vanished"
    assert polls["n"] == mod.VANISHED_POLLS == 3


# --- abandoned transfers and contamination ----------------------------------


def test_abandoned_queued_candidate_has_its_transfers_cancelled(env):
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    env.listing = lambda: [
        _download("01.flac", QUEUED, "u1", "AlbumA"),
        _download("02.flac", QUEUED, "u1", "AlbumA"),
        _download("01.flac", DONE, "u2", "AlbumB"),
        _download("02.flac", DONE, "u2", "AlbumB"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert sorted(r["id"] for r in env.cancelled_transfers) == [
        "u1-AlbumA-01.flac",
        "u1-AlbumA-02.flac",
    ]


def test_alternate_completion_from_a_stranger_is_not_counted(env, monkeypatch):
    cand = _candidate("u1", ["01.flac", "02.flac", "03.flac"])
    env.listing = lambda: [
        _download("01.flac", DONE),
        _download("02.flac", DONE),
        _download("03.flac", ERR),
        # Not enqueued by this task: same basename, different user.
        _download("03.flac", DONE, "stranger"),
    ]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 2/3"


def test_multidisc_files_with_same_basename_are_both_counted(env, monkeypatch):
    names = ["CD1\\01.flac", "CD2\\01.flac", "CD2\\02.flac"]
    cand = {
        "username": "u1",
        "folder": "u1\\Album",
        "files": [{"filename": f"@@u1\\Album\\{n}", "size": 1} for n in names],
        "file_count": 3,
        "expected_track_count": 3,
    }

    def row(name, state, user="u1"):
        return {
            "id": f"{user}-{name}",
            "username": user,
            "directory": f"@@{user}\\Album\\{name.split(chr(92))[0]}",
            "filename": name.split("\\")[-1],
            "fullPath": f"@@{user}\\Album\\{name}",
            "size": 1,
            "state": state,
        }

    env.listing = lambda: [
        row(names[0], DONE),
        row(names[1], DONE),
        row(names[2], ERR),
        row(names[2], DONE, "u9"),
    ]
    monkeypatch.setattr(
        mod,
        "_search_alternate_peers",
        lambda *a, **k: [{"username": "u9", "filename": "@@u9\\Album\\CD2\\02.flac"}],
    )

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["completed"] == 3
    assert env.finished[0]["status"] == "completed"


# --- rollback of partial imports ---------------------------------------------


def test_installs_short_of_required_audio_are_rolled_back(env):
    # 10 audio files plus cover, cue and log: 3 audio installs fail but the
    # install count still reaches 10 because of the non-audio files.
    other = ["00 cover.jpg", "00 album.cue", "00 rip.log"]
    audio = [f"{i:02d}.flac" for i in range(1, 11)]
    cand = _candidate("u1", other + audio, expected=10)
    env.listing = lambda: [_download(n, DONE) for n in other + audio]
    env.moved_count = 10  # cover, cue, log + 7 audio

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert result["moved"] == 10
    assert env.finished[0]["error"] == "incomplete: 7/10"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert len(list(target.iterdir())) == 13  # 10 installed + 3 never installed
    assert list((env.downloads_root.parent / "lib").rglob("*.*")) == []
    assert env.synced == []
    assert env.finalized == []
    assert env.completed_events == []


def test_same_basename_file_of_another_album_is_never_moved_aside(env, tmp_path):
    other_dl = env.downloads_root / "OtherAlbum"
    other_dl.mkdir()
    (other_dl / "01 Intro.flac").write_bytes(b"other")
    other_lib = tmp_path / "lib" / "Other Album"
    other_lib.mkdir(parents=True)
    (other_lib / "01 Intro.flac").write_bytes(b"other")
    cand = _candidate("u1", ["01 Intro.flac", "02.flac"])
    env.listing = lambda: [_download("01 Intro.flac", ERR), _download("02.flac", DONE)]

    mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert (other_dl / "01 Intro.flac").read_bytes() == b"other"
    assert (other_lib / "01 Intro.flac").read_bytes() == b"other"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert [p.name for p in target.iterdir()] == ["02.flac"]


def test_pre_move_gate_failure_tries_next_candidate(env):
    env.no_files_for = {"u1"}  # slskd says Completed but nothing is on disk
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    env.listing = lambda: [
        _download("01.flac", DONE, "u1", "AlbumA"),
        _download("02.flac", DONE, "u1", "AlbumA"),
        _download("01.flac", DONE, "u2", "AlbumB"),
        _download("02.flac", DONE, "u2", "AlbumB"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert [c[0] for c in env.download_calls] == ["u1", "u2"]
    assert len(env.moves) == 1
    assert {d["username"] for d in env.moves[0][3]} == {"u2"}
    assert env.finished[0]["status"] == "completed"


def test_poll_keeps_last_non_empty_active_list_for_timeout(env):
    polls = iter([[_download("01.flac", QUEUED)], [], []])
    env.listing = lambda: next(polls)

    outcome = mod.poll_candidate_transfer(
        "t1",
        username="u1",
        files=[_file("01.flac")],
        max_wait_seconds=10,
        queued_timeout_seconds=600,
        download_root=env.downloads_root,
    )

    assert outcome.reason == "timeout"
    assert [d["id"] for d in outcome.active] == ["u1-Album-01.flac"]


def test_exception_exit_cancels_the_current_candidate_transfers(env, monkeypatch):
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", QUEUED), _download("02.flac", QUEUED)]

    def boom(*a, **k):
        raise RuntimeError("progress failed")

    monkeypatch.setattr(mod, "emit_progress", boom)

    with pytest.raises(RuntimeError):
        mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert sorted(r["id"] for r in env.cancelled_transfers) == [
        "u1-Album-01.flac",
        "u1-Album-02.flac",
    ]
    assert env.finished[0]["status"] == "failed"


# --- displaced library tracks are restored by the rollback --------------------


def _real_move_with_failing_second_install(env, monkeypatch, *, lose_trash=False):
    """Real move helper against a tmp library; installing 02.flac fails."""
    from crate.worker_handlers import acquisition

    real_install = acquisition.install_managed_track

    def install(found, placement, library_root):
        if found.name == "02.flac":
            raise OSError("disk error")
        displaced = real_install(found, placement, library_root=library_root)
        if lose_trash:
            for _original, trashed in displaced:
                trashed.unlink()
        return displaced

    monkeypatch.setattr(acquisition, "install_managed_track", install)
    monkeypatch.setattr(acquisition, "read_tags", lambda path: {})
    monkeypatch.setattr(
        acquisition,
        "resolve_import_album_target",
        lambda lib, artist, album: (None, Path(lib) / artist / album, False),
    )
    monkeypatch.setattr(
        mod,
        "_move_soulseek_completed_files",
        acquisition._move_soulseek_completed_files,
    )


def _setup_existing_track(env):
    library_album = Path(env.config["library_path"]) / "Artist" / "Album"
    library_album.mkdir(parents=True)
    existing = library_album / "01.flac"
    existing.write_bytes(b"ORIGINAL")
    return existing


def test_rollback_restores_library_track_replaced_by_the_import(env, monkeypatch):
    existing = _setup_existing_track(env)
    _real_move_with_failing_second_install(env, monkeypatch)
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2"
    assert existing.read_bytes() == b"ORIGINAL"  # back at its path
    assert result["error"] == "incomplete"
    assert result["expected"] is True
    assert "restore_failures" not in result
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    names = sorted(p.name for p in target.iterdir())
    assert names == ["01.flac", "02.flac"]  # the new files, set aside
    assert (target / "01.flac").read_bytes() != b"ORIGINAL"
    assert env.synced == []


def test_rollback_reports_when_a_replaced_track_cannot_be_restored(env, monkeypatch):
    existing = _setup_existing_track(env)
    _real_move_with_failing_second_install(env, monkeypatch, lose_trash=True)
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert env.finished[0]["error"] == (
        "incomplete: 1/2; replaced files could not be restored"
    )
    assert not existing.exists()
    # Losing the replaced files is not expected: it must still reach Sentry, and
    # the result error is the reason Sentry records.
    assert result["expected"] is False
    assert result["error"] == (
        "incomplete: 1/2; 1 of 1 replaced files could not be restored"
    )
    assert result["restore_failures"] == 1


def test_upgrade_rollback_restores_replaced_files_without_the_warning(env, monkeypatch):
    existing = _setup_existing_track(env)
    _real_move_with_failing_second_install(env, monkeypatch)
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]

    mod.handle_discography_soulseek_download(
        "t1", _params([cand], upgrade_album_id=5), env.config
    )

    assert env.finished[0]["error"] == "incomplete upgrade: 1/2"
    assert existing.read_bytes() == b"ORIGINAL"
    assert env.unquarantined == [5]


def test_exception_after_alternate_search_cancels_alternate_transfers(env, monkeypatch):
    cand = _candidate("u1", ["01.flac", "02.flac", "03.flac"])
    calls = {"n": 0}

    def listing():
        calls["n"] += 1
        if calls["n"] == 1:
            return [
                _download("01.flac", DONE),
                _download("02.flac", DONE),
                _download("03.flac", ERR),
            ]
        if calls["n"] == 2:
            raise RuntimeError("slskd hiccup")
        return [_download("03.flac", QUEUED, "u9")]

    env.listing = listing
    monkeypatch.setattr(
        mod,
        "_search_alternate_peers",
        lambda *a, **k: [{"username": "u9", "filename": "@@u9\\Album\\03.flac"}],
    )

    with pytest.raises(RuntimeError, match="hiccup"):
        mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert [r["id"] for r in env.cancelled_transfers] == ["u9-Album-03.flac"]
    assert env.finished[0]["status"] == "failed"


# --- colliding installs and restore order -------------------------------------


def test_reverse_restore_keeps_original_after_two_installs_to_one_dest(tmp_path):
    from crate.storage_import import ManagedTrackPlacement, install_managed_track

    lib = tmp_path / "lib"
    album = lib / "Artist" / "Album"
    album.mkdir(parents=True)
    dest = album / "01.flac"
    dest.write_bytes(b"ORIGINAL")
    (tmp_path / "CD1").mkdir()
    (tmp_path / "CD2").mkdir()
    cd1 = tmp_path / "CD1" / "01.flac"
    cd2 = tmp_path / "CD2" / "01.flac"
    cd1.write_bytes(b"NEW1")
    cd2.write_bytes(b"NEW2")
    replaced = []
    for src in (cd1, cd2):
        for original, trashed in install_managed_track(
            src, ManagedTrackPlacement(dest), library_root=lib
        ):
            replaced.append(
                {
                    "dest": str(dest),
                    "original": str(original),
                    "trashed": str(trashed),
                    "installed_by_import": src is cd2,
                }
            )
    assert len(replaced) == 2
    aside = tmp_path / "aside"
    aside.mkdir()
    dest.replace(aside / "01.flac")  # rollback moves the new file aside first

    assert mod.restore_replaced_files(replaced, str(aside)) == 0

    assert dest.read_bytes() == b"ORIGINAL"
    kept = sorted(p.read_bytes() for p in aside.iterdir())
    assert kept == [b"NEW1", b"NEW2"]  # the overwritten new file is set aside


def _real_move_unmanaged(env, monkeypatch, fail_name: str | None = None):
    from crate.worker_handlers import acquisition

    real_install = acquisition.install_managed_track

    def install(found, placement, library_root):
        if found.name == fail_name:
            raise OSError("disk error")
        return real_install(found, placement, library_root=library_root)

    monkeypatch.setattr(acquisition, "install_managed_track", install)
    monkeypatch.setattr(acquisition, "read_tags", lambda path: {})
    monkeypatch.setattr(
        acquisition,
        "resolve_import_album_target",
        lambda lib, artist, album: (None, Path(lib) / artist / album, False),
    )
    monkeypatch.setattr(
        mod,
        "_move_soulseek_completed_files",
        acquisition._move_soulseek_completed_files,
    )


def test_multidisc_basename_collision_is_never_counted_twice(env, monkeypatch):
    existing = _setup_existing_track(env)
    _real_move_unmanaged(env, monkeypatch)
    names = ["CD1\\01.flac", "CD2\\01.flac"]
    cand = {
        "username": "u1",
        "folder": "u1\\Album",
        "files": [{"filename": f"@@u1\\Album\\{n}", "size": 1} for n in names],
        "file_count": 2,
        "expected_track_count": 2,
    }

    def row(name):
        disc, base = name.split("\\")
        return {
            "id": f"u1-{name}",
            "username": "u1",
            "directory": f"@@u1\\Album\\{disc}",
            "filename": base,
            "fullPath": f"@@u1\\Album\\{name}",
            "size": 1,
            "state": DONE,
        }

    env.listing = lambda: [row(n) for n in names]
    completed = [row(n) for n in names]
    mod.soulseek.get_downloads()  # materialise files to check the pre-move gate
    assert mod._count_on_disk_audio(env.downloads_root, completed) == 2

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert env.finished[0]["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2 (duplicate destinations)"
    assert env.synced == []
    assert env.completed_events == []
    assert existing.read_bytes() == b"ORIGINAL"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert len([p for p in target.iterdir() if p.suffix == ".flac"]) == 2


def test_rollback_restores_a_replaced_copy_with_another_name(env, monkeypatch):
    from crate.storage_import import ManagedTrackPlacement
    from crate.worker_handlers import acquisition

    library_album = Path(env.config["library_path"]) / "Artist" / "Album"
    library_album.mkdir(parents=True)
    old_copy = library_album / "01.mp3"
    old_copy.write_bytes(b"ORIGINAL")
    _real_move_unmanaged(env, monkeypatch, fail_name="02.flac")
    monkeypatch.setattr(
        acquisition,
        "resolve_import_album_target",
        lambda lib, artist, album: (None, Path(lib) / artist / album, True),
    )
    monkeypatch.setattr(
        acquisition,
        "resolve_managed_track_destination",
        lambda found, target_dir, **kw: ManagedTrackPlacement(
            dest=target_dir / found.name,
            replaces=target_dir / "01.mp3" if found.name == "01.flac" else None,
        ),
    )
    cand = _candidate("u1", ["01.flac", "02.flac"])
    env.listing = lambda: [_download("01.flac", DONE), _download("02.flac", DONE)]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2"
    assert old_copy.read_bytes() == b"ORIGINAL"
    assert not (library_album / "01.flac").exists()
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert (target / "01.flac").is_file()


def _multidisc_collision(env):
    names = ["CD1\\01.flac", "CD2\\01.flac"]
    cand = {
        "username": "u1",
        "folder": "u1\\Album",
        "files": [{"filename": f"@@u1\\Album\\{n}", "size": 1} for n in names],
        "file_count": 2,
        "expected_track_count": 2,
    }

    def row(name):
        disc, base = name.split("\\")
        return {
            "id": f"u1-{name}",
            "username": "u1",
            "directory": f"@@u1\\Album\\{disc}",
            "filename": base,
            "fullPath": f"@@u1\\Album\\{name}",
            "size": 1,
            "state": DONE,
        }

    env.listing = lambda: [row(n) for n in names]
    return cand


def test_collision_without_a_prior_original_leaves_nothing_in_the_library(
    env, monkeypatch
):
    _real_move_unmanaged(env, monkeypatch)
    cand = _multidisc_collision(env)
    album_dir = Path(env.config["library_path"]) / "Artist" / "Album"

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2 (duplicate destinations)"
    assert not (album_dir / "01.flac").exists()
    assert not album_dir.exists()  # emptied and removed
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert len([p for p in target.iterdir() if p.suffix == ".flac"]) == 2


def test_replaces_pointing_at_a_batch_file_keeps_nothing_in_the_library(
    env, monkeypatch
):
    from crate.storage_import import ManagedTrackPlacement
    from crate.worker_handlers import acquisition

    _real_move_unmanaged(env, monkeypatch, fail_name="03.flac")
    monkeypatch.setattr(
        acquisition,
        "resolve_import_album_target",
        lambda lib, artist, album: (None, Path(lib) / artist / album, True),
    )
    # 02.flac replaces the 01.flac this same import installed just before.
    monkeypatch.setattr(
        acquisition,
        "resolve_managed_track_destination",
        lambda found, target_dir, **kw: ManagedTrackPlacement(
            dest=target_dir / found.name,
            replaces=target_dir / "01.flac" if found.name == "02.flac" else None,
        ),
    )
    cand = _candidate("u1", ["01.flac", "02.flac", "03.flac"])
    env.listing = lambda: [
        _download("01.flac", DONE),
        _download("02.flac", DONE),
        _download("03.flac", DONE),
    ]
    album_dir = Path(env.config["library_path"]) / "Artist" / "Album"

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result["status"] == "failed"
    assert not album_dir.exists()
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    names = sorted(p.name for p in target.iterdir())
    assert names == ["01.flac", "02.flac", "03.flac"]
