"""Batch mode of ``soulseek_download`` (discography items)."""

from types import SimpleNamespace

import pytest

from crate.worker_handlers import soulseek_discography_download as mod


def _file(name: str, user: str = "u1") -> dict:
    return {"filename": f"@@{user}\\Album\\{name}", "size": 100}


def _download(name: str, state: str, user: str = "u1") -> dict:
    return {
        "username": user,
        "directory": "Album",
        "filename": name,
        "fullPath": f"@@{user}\\Album\\{name}",
        "size": 100,
        "state": state,
    }


DONE = "Completed, Succeeded"
ERR = "Completed, Errored"
QUEUED = "Queued, Remotely"


def _candidate(user: str, names: list[str], expected: int | None = None) -> dict:
    return {
        "username": user,
        "folder": f"{user}\\Album",
        "files": [_file(n, user) for n in names],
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
        self.moved_count = 2
        self.on_download = None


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

    fake = SimpleNamespace(
        download_files=download_files, get_downloads=lambda: e.listing()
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
        (tmp_path / "lib" / "Album").mkdir(parents=True, exist_ok=True)
        return {
            "artist": artist,
            "album": album,
            "path": str(tmp_path / "lib" / "Album"),
            "moved": e.moved_count,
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
        lambda *a, **k: e.alt_calls.append(a),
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
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])
    env.listing = lambda: [
        _download("01.flac", DONE, "u2"),
        _download("02.flac", DONE, "u2"),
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
        state["rows"] = [
            _download(n, DONE, "u9") for n in ("01.flac", "02.flac", "03.flac")
        ]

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
    album_dir = env.downloads_root / "u1" / "Album"
    album_dir.mkdir(parents=True)
    (album_dir / "01.flac").write_bytes(b"a")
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


def test_complete_upgrade_finalizes_quarantine(env, monkeypatch):
    finalized = []
    monkeypatch.setattr(
        mod, "_finalize_upgrade_quarantine", lambda **kw: finalized.append(kw)
    )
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
