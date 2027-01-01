"""Batch mode of ``soulseek_download`` (discography items)."""

import math
import shutil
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
        self.statuses: list[dict] = []
        self.searches: list[str] = []
        self.search_rows: list[dict] = []
        self.slot_waits: list[float] = []
        # A peer's completed files appear on disk only once this task started
        # transfers from it (candidates via download_files; alternate peers are
        # added by the tests that fake the alternate search).
        self.started_users: set[str] = set()
        # Candidates of the item: slskd lists their transfers only once the
        # task enqueued them.
        self.candidate_users: set[str] = set()


@pytest.fixture
def env(monkeypatch, tmp_path):
    e = Env(tmp_path)

    def download_files(username, files):
        e.download_calls.append((username, files))
        e.started_users.add(username)
        if e.on_download:
            e.on_download()
        if e.enqueue_ok.get(username, True):
            return {"enqueued": list(files), "failed": []}
        return {"enqueued": [], "failed": list(files)}

    def get_downloads():
        # ``cancel_downloads`` sends ``remove=true``: removed rows are gone.
        removed = {r["id"] for r in e.cancelled_transfers}
        rows = [
            row
            for row in e.listing()
            if row.get("id") not in removed
            and (
                row["username"] in e.started_users
                or row["username"] not in e.candidate_users
            )
        ]
        if e.materialize:
            # A completed transfer leaves its file in the downloads dir.
            for row in rows:
                user = row["username"]
                if user not in e.started_users:
                    continue
                if row.get("state") == DONE and user not in e.no_files_for:
                    directory = row["directory"].replace("\\", "/")
                    target = e.downloads_root / directory / row["filename"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"x")
        return rows

    fake = SimpleNamespace(
        download_files=download_files,
        get_downloads=get_downloads,
        cancel_downloads=lambda rows: e.cancelled_transfers.extend(rows) or len(rows),
        start_search=lambda q: e.searches.append(q) or None,
        get_search_status=lambda _sid: {"isComplete": True},
        get_search_results=lambda _sid, _q: list(e.search_rows),
    )
    monkeypatch.setattr(mod, "soulseek", fake)
    real_from_params = mod._candidates_from_params
    real_fresh = mod._fresh_candidates

    def from_params(params):
        found = real_from_params(params)
        e.candidate_users.update(c["username"] for c in found)
        return found

    def fresh(*args, **kwargs):
        found = real_fresh(*args, **kwargs)
        e.candidate_users.update(c["username"] for c in found)
        return found

    monkeypatch.setattr(mod, "_candidates_from_params", from_params)
    monkeypatch.setattr(mod, "_fresh_candidates", fresh)
    # Fake clock: sleeping advances it, and tests may move it themselves.
    monkeypatch.setattr(mod.time, "sleep", lambda s: setattr(e, "now", e.now + s))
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
    monkeypatch.setattr(
        mod,
        "update_discography_item",
        lambda item_id, **kw: (
            e.statuses.append(kw["result"]["download_status"]) or True
        ),
    )
    monkeypatch.setattr(
        mod,
        "reserve_provider_slot",
        lambda provider, interval: e.slot_waits.append(interval) or 0.0,
    )
    monkeypatch.setattr(mod, "get_setting", lambda _k, default=None: default)
    monkeypatch.setattr(mod, "get_int_setting", lambda _k, default=0: default)
    monkeypatch.setattr(mod, "get_album_quality_map", lambda *a, **k: {})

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

    def transfer_writes_files():
        # Written by the transfer (after the attempt started), then slskd
        # forgets it: files already there before would not count.
        album_dir.mkdir(parents=True)
        # Full size (the candidate files are 100 bytes).
        (album_dir / "01.flac").write_bytes(b"a" * 100)
        (album_dir / "02.flac").write_bytes(b"b" * 100)

    env.on_download = transfer_writes_files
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
        env.started_users.add("u9")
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
    assert env.finished[0]["result"] == {
        "set_aside": str(target),
        # The peer history survives the final result.
        "abandoned": [
            {"attempt": 1, "username": "u1", "reason": "partial"},
            {"attempt": 2, "username": "u2", "reason": "mostly_failed"},
        ],
    }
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

    def alt(*_a, **_k):
        env.started_users.add("u9")
        return [{"username": "u9", "filename": "@@u9\\Album\\CD2\\02.flac"}]

    monkeypatch.setattr(mod, "_search_alternate_peers", alt)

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
    env.started_users.add("u1")
    mod.soulseek.get_downloads()  # materialise files to check the pre-move gate
    assert mod._count_on_disk_audio(env.downloads_root, completed) == 2
    # Start from a clean disk: files there before the attempt are not its own.
    shutil.rmtree(env.downloads_root / "@@u1")
    env.started_users.clear()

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


# --- stall recovery, cleanup and last resort --------------------------------

RUNNING = "InProgress"
HANDSHAKE = 28_000  # slskd reports a few KB on files that are only queued


def _row(name, state, user="u1", folder="Album", nbytes=0):
    return {**_download(name, state, user, folder), "bytesTransferred": nbytes}


def _polled(env, frames):
    """Serve ``frames(poll_number)`` and count the polls."""
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        return frames(polls["n"])

    env.listing = listing
    return polls


def _poll(files, **kw):
    kw.setdefault("max_wait_seconds", mod.TASK_DEADLINE_SECONDS)
    return mod.poll_candidate_transfer("t1", username="u1", files=files, **kw)


def test_stall_constants_match_the_approved_values():
    assert mod.CANDIDATE_STALL_SECONDS == 180
    assert mod.CANDIDATE_QUEUED_TIMEOUT_SECONDS == 300
    assert mod.TASK_DEADLINE_SECONDS == 6000
    assert not hasattr(mod, "CANDIDATE_MAX_WAIT_SECONDS")
    from crate.worker_handlers.soulseek_discography import SEARCH_PROVIDER

    assert mod.SEARCH_PROVIDER == SEARCH_PROVIDER


def test_candidate_is_stalled_after_180_seconds_without_byte_growth(env):
    # Bytes grow until poll 4 (20 s), then stay flat.
    polls = _polled(
        env,
        lambda n: [
            _row("01.flac", RUNNING, nbytes=HANDSHAKE + 1000 * min(n, 4)),
            _row("02.flac", QUEUED, nbytes=HANDSHAKE),
        ],
    )

    outcome = _poll([_file("01.flac"), _file("02.flac")])

    assert outcome.reason == "stalled"
    # Last growth at 20 s; left at 20 + 180 = 200 s, not one poll earlier.
    assert polls["n"] * 5 == 200
    assert [d["id"] for d in outcome.active] == ["u1-Album-01.flac", "u1-Album-02.flac"]


def test_completed_file_counts_as_progress_for_the_stall_timer(env):
    # 01 completes at 100 s; 02 stays queued afterwards.
    polls = _polled(
        env,
        lambda n: [
            _row("01.flac", DONE if n >= 20 else QUEUED, nbytes=HANDSHAKE),
            _row("02.flac", QUEUED, nbytes=HANDSHAKE),
        ],
    )

    outcome = _poll([_file("01.flac"), _file("02.flac")])

    assert outcome.reason == "stalled"
    assert polls["n"] * 5 == 100 + 180


def test_rejected_required_file_abandons_the_candidate_immediately(env):
    # The prod case: 14 queued, 1 running without bytes, 1 rejected.
    names = [f"{i:02d}.flac" for i in range(1, 17)]
    rows = (
        [_row(n, QUEUED, nbytes=HANDSHAKE) for n in names[:14]]
        + [_row(names[14], RUNNING, nbytes=HANDSHAKE)]
        + [_row(names[15], "Completed, Rejected")]
    )
    polls = _polled(env, lambda _n: rows)

    outcome = _poll([_file(n) for n in names], required=16)

    assert outcome.reason == "impossible"
    assert polls["n"] == 1
    assert [d["fullPath"] for d in outcome.failed] == ["@@u1\\Album\\16.flac"]
    assert len(outcome.active) == 15


@pytest.mark.parametrize(
    "state", ["Completed, Errored", "Completed, Cancelled", "Completed, TimedOut"]
)
def test_terminal_non_success_states_make_a_candidate_impossible(env, state):
    polls = _polled(
        env,
        lambda _n: [_row("01.flac", state), _row("02.flac", QUEUED, nbytes=HANDSHAKE)],
    )

    outcome = _poll([_file("01.flac"), _file("02.flac")], required=2)

    assert outcome.reason == "impossible"
    assert polls["n"] == 1


def test_failed_file_beyond_the_required_count_does_not_end_the_candidate(env):
    # 3 audio files, 2 required: losing one still leaves a complete album.
    polls = _polled(
        env,
        lambda n: [
            _row("01.flac", "Completed, Rejected"),
            _row("02.flac", DONE if n >= 3 else RUNNING, nbytes=HANDSHAKE + n),
            _row("03.flac", DONE if n >= 3 else RUNNING, nbytes=HANDSHAKE + n),
        ],
    )

    outcome = _poll([_file(n) for n in ("01.flac", "02.flac", "03.flac")], required=2)

    assert outcome.reason == "partial"
    assert polls["n"] == 3


def test_file_vanished_from_slskd_makes_a_candidate_impossible(env):
    def frames(n):
        rows = [_row("01.flac", QUEUED, nbytes=HANDSHAKE)]
        if n == 1:
            rows.append(_row("02.flac", QUEUED, nbytes=HANDSHAKE))
        return rows

    polls = _polled(env, frames)

    outcome = _poll([_file("01.flac"), _file("02.flac")], required=2)

    assert outcome.reason == "impossible"
    assert polls["n"] == 1 + mod.VANISHED_POLLS


def test_queued_timeout_with_a_mixed_queued_and_in_progress_set(env):
    # One file is "InProgress" but never moves past the handshake bytes.
    polls = _polled(
        env,
        lambda _n: [
            _row("01.flac", RUNNING, nbytes=HANDSHAKE),
            _row("02.flac", QUEUED, nbytes=HANDSHAKE),
        ],
    )

    outcome = _poll([_file("01.flac"), _file("02.flac")])

    assert outcome.reason == "queued_timeout"
    assert polls["n"] * 5 == 300


def test_no_cut_while_bytes_grow_past_the_old_20_minute_cap(env):
    done_at = 2400 // 5  # 40 minutes

    polls = _polled(
        env,
        lambda n: [
            _row("01.flac", DONE if n >= done_at else RUNNING, nbytes=HANDSHAKE + n),
        ],
    )

    outcome = _poll([_file("01.flac")])

    assert outcome.reason == "complete"
    assert polls["n"] == done_at


def test_task_deadline_still_bounds_a_progressing_candidate(env):
    _polled(env, lambda n: [_row("01.flac", RUNNING, nbytes=HANDSHAKE + n)])

    outcome = _poll([_file("01.flac")], max_wait_seconds=60)

    assert outcome.reason == "timeout"


def test_stalled_candidate_switches_to_the_next_one(env):
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        grow = HANDSHAKE + 1000 * min(polls["n"], 2)
        return [
            _row("01.flac", RUNNING, "u1", "AlbumA", grow),
            _row("02.flac", QUEUED, "u1", "AlbumA", HANDSHAKE),
            _row("01.flac", DONE, "u2", "AlbumB"),
            _row("02.flac", DONE, "u2", "AlbumB"),
        ]

    env.listing = listing

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert [c[0] for c in env.download_calls] == ["u1", "u2"]
    assert env.finished[0]["status"] == "completed"
    assert sorted(r["id"] for r in env.cancelled_transfers) == [
        "u1-AlbumA-01.flac",
        "u1-AlbumA-02.flac",
    ]
    assert env.statuses[1]["previous_reason"] == "stalled"


def test_impossible_candidate_switches_without_waiting(env):
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    env.listing = lambda: [
        _row("01.flac", "Completed, Rejected", "u1", "AlbumA"),
        _row("02.flac", QUEUED, "u1", "AlbumA", HANDSHAKE),
        _row("01.flac", DONE, "u2", "AlbumB"),
        _row("02.flac", DONE, "u2", "AlbumB"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert [c[0] for c in env.download_calls] == ["u1", "u2"]
    assert env.finished[0]["status"] == "completed"
    assert {r["id"] for r in env.cancelled_transfers} == {
        "u1-AlbumA-01.flac",
        "u1-AlbumA-02.flac",
    }
    assert env.statuses[1]["previous_reason"] == "impossible"


def _write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_cleanup_deletes_only_the_abandoned_candidates_files(env):
    root = env.downloads_root
    # On disk before the task: same folder and file names, owned by others.
    foreign_same_folder = _write(root / "older" / "AlbumA" / "02.flac", b"other")
    foreign_same_name = _write(root / "Other" / "01.flac", b"other")
    set_aside = _write(root / "_discography_failed" / "b0" / "1" / "AlbumA" / "01.flac")
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    partial = root / "incomplete" / "AlbumA" / "02.flac"

    def on_download():
        if env.download_calls[-1][0] == "u1":
            _write(partial, b"half")

    env.on_download = on_download
    env.listing = lambda: [
        _row("01.flac", DONE, "u1", "AlbumA"),
        _row("02.flac", RUNNING, "u1", "AlbumA", HANDSHAKE),  # then stalls
        _row("01.flac", DONE, "u2", "AlbumB"),
        _row("02.flac", DONE, "u2", "AlbumB"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "completed"
    assert not (root / "@@u1" / "AlbumA" / "01.flac").exists()
    assert not partial.exists()
    assert foreign_same_folder.read_bytes() == b"other"
    assert foreign_same_name.read_bytes() == b"other"
    assert set_aside.exists()
    # slskd: every transfer of the abandoned candidate, finished ones too.
    assert sorted(r["id"] for r in env.cancelled_transfers) == [
        "u1-AlbumA-01.flac",
        "u1-AlbumA-02.flac",
    ]


def test_best_attempt_is_set_aside_and_worse_attempts_are_deleted(env):
    root = env.downloads_root
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    partial = root / "incomplete" / "AlbumB" / "01.flac"

    def on_download():
        if env.download_calls[-1][0] == "u2":
            _write(partial, b"half")

    env.on_download = on_download
    env.listing = lambda: [
        _row("01.flac", DONE, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
        _row("01.flac", RUNNING, "u2", "AlbumB", HANDSHAKE),  # then stalls
        _row("02.flac", QUEUED, "u2", "AlbumB", HANDSHAKE),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["error"] == "incomplete: 1/2"
    target = root / "_discography_failed" / "b1" / "7"
    assert [p.name for p in target.iterdir()] == ["01.flac"]
    assert not partial.exists()


def test_superseded_best_attempt_files_are_deleted(env):
    root = env.downloads_root
    c1 = _candidate("u1", ["01.flac", "02.flac", "03.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac", "03.flac"], folder="AlbumB")
    env.listing = lambda: [
        _row("01.flac", DONE, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
        _row("03.flac", ERR, "u1", "AlbumA"),
        _row("01.flac", DONE, "u2", "AlbumB"),
        _row("02.flac", DONE, "u2", "AlbumB"),
        _row("03.flac", ERR, "u2", "AlbumB"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert not (root / "@@u1" / "AlbumA" / "01.flac").exists()
    target = root / "_discography_failed" / "b1" / "7"
    assert sorted(p.name for p in target.iterdir()) == ["01.flac", "02.flac"]
    assert env.finished[0]["error"] == "incomplete: 2/3"


def test_cleanup_failures_never_raise(env, monkeypatch):
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    env.listing = lambda: [
        _row("01.flac", QUEUED, "u1", "AlbumA", HANDSHAKE),
        _row("02.flac", QUEUED, "u1", "AlbumA", HANDSHAKE),
        _row("01.flac", DONE, "u2", "AlbumB"),
        _row("02.flac", DONE, "u2", "AlbumB"),
    ]

    def broken_cancel(_rows):
        raise ConnectionError("slskd down")

    def broken_delete(*_a, **_k):
        raise OSError("read-only")

    monkeypatch.setattr(mod.soulseek, "cancel_downloads", broken_cancel)
    monkeypatch.setattr(Path, "unlink", broken_delete)

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "completed"


def test_cancel_cleans_up_the_current_candidate(env):
    polls = {"n": 0}
    cand = _candidate("u1", ["01.flac", "02.flac"])

    def listing():
        polls["n"] += 1
        if polls["n"] >= 2:
            env.cancelled = True
        return [_row("01.flac", DONE), _row("02.flac", QUEUED, nbytes=HANDSHAKE)]

    env.listing = listing

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert result == {"status": "cancelled"}
    assert not (env.downloads_root / "@@u1" / "Album" / "01.flac").exists()
    assert {r["id"] for r in env.cancelled_transfers} == {
        "u1-Album-01.flac",
        "u1-Album-02.flac",
    }


# --- last resort ---------------------------------------------------------------

FRESH_FOLDER = "Music\\Artist\\Artist - Album"


def _search_row(user: str, names: list[str], folder: str = FRESH_FOLDER) -> dict:
    return {
        "username": user,
        "speed": 100,
        "freeSlot": True,
        "album": "Album",
        "artist": "Artist",
        "folder": f"@@{user}\\{folder}",
        "files": [
            {"filename": f"@@{user}\\{folder}\\{n}", "size": 10, "extension": "flac"}
            for n in names
        ],
        "quality": "FLAC 16/44kHz",
        "totalSize": 10 * len(names),
    }


def _enable_search(env):
    def start_search(query):
        env.searches.append(query)
        return f"s{len(env.searches)}"

    mod.soulseek.start_search = start_search


def test_last_resort_search_tries_new_peers_once_and_skips_tried_ones(env):
    _enable_search(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    env.search_rows = [
        _search_row("u1", ["01.flac", "02.flac"]),  # already tried
        _search_row("u3", ["01.flac", "02.flac"]),
    ]
    env.listing = lambda: [
        _row("01.flac", ERR, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
        _row("01.flac", DONE, "u3", FRESH_FOLDER),
        _row("02.flac", DONE, "u3", FRESH_FOLDER),
    ]

    result = mod.handle_discography_soulseek_download(
        "t1", _params([c1], edition_track_counts=[2]), env.config
    )

    assert env.searches == ["artist album"]
    assert len(env.slot_waits) == 1  # paced by the shared search slot
    assert [c[0] for c in env.download_calls] == ["u1", "u3"]
    assert result["moved"] == 2
    assert env.finished[0]["status"] == "completed"
    abandoned = [{"attempt": 1, "username": "u1", "reason": "mostly_failed"}]
    assert env.statuses[-2] == {
        "phase": "searching",
        "attempts": 1,
        "previous_reason": "mostly_failed",
        "abandoned": abandoned,
    }
    last = env.statuses[-1]
    assert {key: last[key] for key in ("files", "folder")} == {
        "files": [
            {"filename": f"@@u3\\{FRESH_FOLDER}\\{name}", "size": 10}
            for name in ("01.flac", "02.flac")
        ],
        "folder": f"@@u3\\{FRESH_FOLDER}",
    }
    assert {
        key: value for key, value in last.items() if key not in ("files", "folder")
    } == {
        "phase": "trying",
        "attempt": 2,
        "attempts": 2,
        "username": "u3",
        "previous_reason": "mostly_failed",
        "last_resort": True,
        "quality": "FLAC 16/44kHz",
        "abandoned": abandoned,
    }


def test_last_resort_runs_once_even_when_its_candidates_fail(env):
    _enable_search(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    env.search_rows = [_search_row("u3", ["01.flac", "02.flac"])]
    env.listing = lambda: [
        _row("01.flac", ERR, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
        _row("01.flac", ERR, "u3", FRESH_FOLDER),
        _row("02.flac", ERR, "u3", FRESH_FOLDER),
    ]

    result = mod.handle_discography_soulseek_download("t1", _params([c1]), env.config)

    assert len(env.searches) == 1
    assert [c[0] for c in env.download_calls] == ["u1", "u3"]
    assert result["status"] == "failed"


def test_last_resort_with_only_tried_peers_downloads_nothing_more(env):
    _enable_search(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    env.search_rows = [_search_row("u1", ["01.flac", "02.flac"])]
    env.listing = lambda: [
        _row("01.flac", ERR, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1]), env.config)

    assert len(env.searches) == 1
    assert [c[0] for c in env.download_calls] == ["u1"]
    assert env.finished[0]["status"] == "failed"


def test_last_resort_skips_folders_that_cannot_complete(env):
    _enable_search(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    env.search_rows = [_search_row("u3", ["01.flac"])]  # 1 of 2 tracks
    env.listing = lambda: [
        _row("01.flac", ERR, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
    ]

    mod.handle_discography_soulseek_download(
        "t1", _params([c1], edition_track_counts=[2]), env.config
    )

    assert [c[0] for c in env.download_calls] == ["u1"]


def test_last_resort_is_skipped_near_the_task_deadline(env):
    _enable_search(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    env.search_rows = [_search_row("u3", ["01.flac", "02.flac"])]
    env.listing = lambda: [
        _row("01.flac", ERR, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
    ]
    env.on_download = lambda: setattr(env, "now", mod.TASK_DEADLINE_SECONDS - 10)

    mod.handle_discography_soulseek_download("t1", _params([c1]), env.config)

    assert env.searches == []


def test_last_resort_upgrade_requires_better_quality(env, monkeypatch):
    _enable_search(env)
    monkeypatch.setattr(
        mod,
        "get_album_quality_map",
        lambda ids, **k: {ids[0]: {"format": "flac", "bit_depth": 16}},
    )
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    env.search_rows = [_search_row("u3", ["01.flac", "02.flac"])]  # FLAC 16 too
    env.listing = lambda: [
        _row("01.flac", ERR, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
    ]

    mod.handle_discography_soulseek_download(
        "t1", _params([c1], upgrade_album_id=5), env.config
    )

    assert len(env.searches) == 1
    assert [c[0] for c in env.download_calls] == ["u1"]


def test_last_resort_search_failure_fails_the_item_normally(env):
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")

    def boom(_query):
        raise ConnectionError("slskd down")

    mod.soulseek.start_search = boom
    env.listing = lambda: [
        _row("01.flac", ERR, "u1", "AlbumA"),
        _row("02.flac", ERR, "u1", "AlbumA"),
    ]

    result = mod.handle_discography_soulseek_download("t1", _params([c1]), env.config)

    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 0/2"


# --- per-item status -----------------------------------------------------------


def test_each_attempt_reports_its_status_on_the_item(env):
    c1 = _candidate("u1", ["01.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac"], folder="AlbumB")
    env.enqueue_ok["u1"] = False
    env.listing = lambda: [_row("01.flac", DONE, "u2", "AlbumB")]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.statuses == [
        {
            "phase": "trying",
            "attempt": 1,
            "attempts": 2,
            "username": "u1",
            "previous_reason": None,
            "last_resort": False,
            "folder": "u1\\AlbumA",
            "quality": "",
            "files": mod._candidate_files(c1),
            "abandoned": [],
        },
        {
            "phase": "trying",
            "attempt": 2,
            "attempts": 2,
            "username": "u2",
            "previous_reason": "rejected",
            "last_resort": False,
            "folder": "u2\\AlbumB",
            "quality": "",
            "files": mod._candidate_files(c2),
            "abandoned": [{"attempt": 1, "username": "u1", "reason": "rejected"}],
        },
    ]


def test_status_keeps_every_abandoned_peer_with_its_reason(env):
    c1 = _candidate("u1", ["01.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac"], folder="AlbumB")
    c2["quality"] = "FLAC 24/96"
    c3 = _candidate("u3", ["01.flac"], folder="AlbumC")
    env.enqueue_ok["u1"] = False
    env.listing = lambda: [
        _row("01.flac", ERR, "u2", "AlbumB"),
        _row("01.flac", DONE, "u3", "AlbumC"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2, c3]), env.config)

    assert env.statuses[1]["quality"] == "FLAC 24/96"
    assert env.statuses[-1]["username"] == "u3"
    assert env.statuses[-1]["abandoned"] == [
        {"attempt": 1, "username": "u1", "reason": "rejected"},
        {"attempt": 2, "username": "u2", "reason": "mostly_failed"},
    ]


def test_completed_album_keeps_the_peers_abandoned_before_it(env):
    c1 = _candidate("u1", ["01.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac"], folder="AlbumB")
    env.enqueue_ok["u1"] = False
    env.listing = lambda: [_row("01.flac", DONE, "u2", "AlbumB")]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    finished = env.finished[0]
    assert finished["status"] == "completed"
    assert finished["result"]["username"] == "u2"
    assert finished["result"]["abandoned"] == [
        {"attempt": 1, "username": "u1", "reason": "rejected"}
    ]


def test_album_without_abandoned_peers_keeps_its_plain_result(env):
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: [_row("01.flac", DONE)]

    mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert "abandoned" not in env.finished[0]["result"]


def test_cancelled_album_keeps_its_peer_history(env):
    c1 = _candidate("u1", ["01.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    env.enqueue_ok["u1"] = False
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        if polls["n"] >= 2:
            env.cancelled = True
        return [_row("01.flac", QUEUED, "u2", "AlbumB")]

    env.listing = listing

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["error"] == "cancelled"
    assert env.finished[0]["result"] == {
        "abandoned": [{"attempt": 1, "username": "u1", "reason": "rejected"}]
    }


def test_aborted_album_keeps_its_peer_history(env):
    c1 = _candidate("u1", ["01.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac"], folder="AlbumB")
    env.enqueue_ok["u1"] = False
    env.listing = lambda: (_ for _ in ()).throw(RuntimeError("slskd exploded"))

    with pytest.raises(RuntimeError):
        mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "failed"
    assert env.finished[0]["result"] == {
        "abandoned": [{"attempt": 1, "username": "u1", "reason": "rejected"}]
    }


def test_status_update_failure_does_not_stop_the_download(env, monkeypatch):
    def broken(*_a, **_k):
        raise ConnectionError("db down")

    monkeypatch.setattr(mod, "update_discography_item", broken)
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: [_row("01.flac", DONE)]

    mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert env.finished[0]["status"] == "completed"


def test_wall_clock_deadline_ends_a_progressing_candidate(env):
    # Each slskd call takes longer than the poll interval: the real clock
    # reaches the deadline well before the poll counter does.
    cand = _candidate("u1", ["01.flac", "02.flac"])
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        env.now += 30
        return [
            _row("01.flac", DONE),
            _row("02.flac", RUNNING, nbytes=HANDSHAKE + polls["n"]),
        ]

    env.listing = listing

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    # 35 s per poll (5 s sleep + 30 s slskd call) until the deadline, plus the
    # cleanup's listings.
    polls_to_deadline = math.ceil(mod.TASK_DEADLINE_SECONDS / 35)
    assert polls_to_deadline < polls["n"] <= polls_to_deadline + 3
    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2"
    assert {r["id"] for r in env.cancelled_transfers} == {
        "u1-Album-01.flac",
        "u1-Album-02.flac",
    }


def test_folder_short_of_required_tracks_still_downloads_in_full(env):
    # cannot_complete: 2 audio files, 3 required. Nothing failed, so it is not
    # "impossible"; it downloads and is set aside as incomplete.
    cand = _candidate("u1", ["01.flac", "02.flac"], expected=3)
    polls = _polled(
        env,
        lambda n: [
            _row("01.flac", DONE if n >= 3 else RUNNING, nbytes=HANDSHAKE + n),
            _row("02.flac", DONE if n >= 3 else RUNNING, nbytes=HANDSHAKE + n),
        ],
    )

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert polls["n"] >= 3  # polled until both files finished
    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 2/3"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert sorted(p.name for p in target.iterdir()) == ["01.flac", "02.flac"]


def test_stall_window_uses_the_real_clock_not_the_poll_count(env):
    # Each slskd call takes 55 s: 3 polls (3 x 60 s) already exceed 180 s.
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        env.now += 55
        return [_row("01.flac", RUNNING, nbytes=HANDSHAKE + min(polls["n"], 2))]

    env.listing = listing

    outcome = _poll([_file("01.flac")])

    assert outcome.reason == "stalled"
    # Last growth on poll 2 (120 s); left once 180 s passed: poll 5 (300 s).
    assert polls["n"] == 5


def test_queued_window_uses_the_real_clock_not_the_poll_count(env):
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        env.now += 95
        return [_row("01.flac", QUEUED, nbytes=HANDSHAKE)]

    env.listing = listing

    outcome = _poll([_file("01.flac")])

    assert outcome.reason == "queued_timeout"
    assert polls["n"] == 3  # 3 x 100 s = 300 s


def test_alternate_peer_cleanup_spares_files_present_before_the_alternates(
    env, monkeypatch
):
    root = env.downloads_root
    # Matches the alternate's folder/file, present before the task started.
    before_task = _write(root / "old" / "AlbumZ" / "02.flac", b"other")
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    state = {"alt": False}
    alt_partial = root / "incomplete" / "AlbumZ" / "02.flac"
    # Appears after the candidate started but before the alternate search:
    # someone else's download, not the alternate's.
    appeared = root / "other" / "AlbumZ" / "02.flac"

    def on_download():
        if env.download_calls[-1][0] == "u1":
            _write(appeared, b"other")

    def alt(*args):
        env.alt_calls.append(args)
        state["alt"] = True
        _write(alt_partial, b"half")  # the alternate's own leftover
        return [{"username": "u9", "filename": "@@u9\\AlbumZ\\02.flac"}]

    def listing():
        rows = [
            _row("01.flac", DONE),
            _row("02.flac", ERR),
            _row("01.flac", DONE, "u2", "AlbumB"),
            _row("02.flac", DONE, "u2", "AlbumB"),
        ]
        if state["alt"]:
            # It transferred part of the file before failing.
            rows.append(_row("02.flac", ERR, "u9", "AlbumZ", nbytes=50))
        return rows

    env.on_download = on_download
    env.listing = listing
    monkeypatch.setattr(mod, "_search_alternate_peers", alt)

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "completed"
    assert not alt_partial.exists()
    assert not (root / "@@u1" / "Album" / "01.flac").exists()
    assert before_task.read_bytes() == b"other"
    assert appeared.read_bytes() == b"other"
    assert "u9-AlbumZ-02.flac" in {r["id"] for r in env.cancelled_transfers}


def test_failed_disk_snapshot_deletes_nothing(env, monkeypatch):
    monkeypatch.setattr(mod, "_disk_snapshot", lambda _root: None)
    c1 = _candidate("u1", ["01.flac", "02.flac"], folder="AlbumA")
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    env.listing = lambda: [
        _row("01.flac", DONE, "u1", "AlbumA"),
        _row("02.flac", QUEUED, "u1", "AlbumA", HANDSHAKE),
        _row("01.flac", DONE, "u2", "AlbumB"),
        _row("02.flac", DONE, "u2", "AlbumB"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "completed"
    assert (env.downloads_root / "@@u1" / "AlbumA" / "01.flac").exists()


# --- peers with same-named folders ---------------------------------------------
# slskd saves every peer's file to ``<downloads>/<remote folder>/<file>``, so two
# peers sharing a folder name map to the same local paths.


def _shared_folder_env(env):
    env.materialize = False
    return env.downloads_root / "Album"


def test_earlier_peer_file_is_never_counted_or_imported_for_a_later_one(env):
    album = _shared_folder_env(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])

    def on_download():
        user = env.download_calls[-1][0]
        if user == "u1":
            _write(album / "01.flac", b"u1")
        else:
            # slskd reports both done but only 02 was written for u2.
            _write(album / "02.flac", b"u2")

    env.on_download = on_download
    env.listing = lambda: [
        _row("01.flac", DONE, "u1"),
        _row("02.flac", ERR, "u1"),
        _row("01.flac", DONE, "u2"),
        _row("02.flac", DONE, "u2"),
    ]

    result = mod.handle_discography_soulseek_download(
        "t1", _params([c1, c2]), env.config
    )

    assert env.moves == []  # u1's 01.flac never completed u2's album
    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert [(p.name, p.read_bytes()) for p in target.iterdir()] == [("02.flac", b"u2")]
    assert not (env.downloads_root / "_discography_failed" / ".stash").exists()


def test_earlier_best_files_survive_a_later_peer_writing_the_same_paths(env):
    album = _shared_folder_env(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])
    seen_free = []

    def on_download():
        user = env.download_calls[-1][0]
        if user == "u1":
            _write(album / "01.flac", b"u1")
        else:
            # The earlier file was moved out of the way before u2 started, so
            # slskd neither renames nor overwrites anything.
            seen_free.append(not (album / "01.flac").exists())
            _write(album / "01.flac", b"u2")

    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        return [
            _row("01.flac", DONE, "u1"),
            _row("02.flac", ERR, "u1"),
            _row("01.flac", DONE, "u2"),
            _row("02.flac", QUEUED, "u2", nbytes=HANDSHAKE),  # stalls
        ]

    env.on_download = on_download
    env.listing = listing

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert seen_free == [True]
    assert env.statuses[1]["username"] == "u2"
    assert env.finished[0]["error"] == "incomplete: 1/2"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    # u1 stays the best attempt: its own file is restored and set aside; u2's
    # copy at the same path is deleted.
    assert [(p.name, p.read_bytes()) for p in target.iterdir()] == [("01.flac", b"u1")]
    assert not (album / "01.flac").exists()
    assert not (env.downloads_root / "_discography_failed" / ".stash").exists()


def test_later_peer_that_succeeds_imports_only_its_own_files(env):
    album = _shared_folder_env(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])

    def on_download():
        user = env.download_calls[-1][0]
        if user == "u1":
            _write(album / "01.flac", b"u1")
        else:
            _write(album / "01.flac", b"u2")
            _write(album / "02.flac", b"u2")

    env.on_download = on_download
    env.listing = lambda: [
        _row("01.flac", DONE, "u1"),
        _row("02.flac", ERR, "u1"),
        _row("01.flac", DONE, "u2"),
        _row("02.flac", DONE, "u2"),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "completed"
    imported = env.moves[0][3]
    assert {Path(r["localPath"]).read_bytes() for r in imported} == {b"u2"}
    assert not (env.downloads_root / "_discography_failed" / ".stash").exists()


def test_import_takes_the_resolved_local_path_not_a_same_named_file(env, monkeypatch):
    _real_move_unmanaged(env, monkeypatch)
    from crate.worker_handlers import acquisition

    root = env.downloads_root
    # The bare-name locator of the manual path would prefer the shorter path.
    _write(root / "Album" / "01.flac", b"earlier peer")
    own = _write(root / "incoming" / "Album" / "01.flac", b"own")
    row = {**_download("01.flac", DONE, "u2"), "localPath": str(own)}

    moved = acquisition._move_soulseek_completed_files(
        env.config, "Artist", "Album", [row]
    )

    (installed,) = moved["installed_audio"]
    assert Path(installed).read_bytes() == b"own"
    assert (root / "Album" / "01.flac").read_bytes() == b"earlier peer"


def test_import_skips_a_resolved_local_path_that_is_gone(env, monkeypatch):
    _real_move_unmanaged(env, monkeypatch)
    from crate.worker_handlers import acquisition

    _write(env.downloads_root / "Album" / "01.flac", b"earlier peer")
    row = {
        **_download("01.flac", DONE, "u2"),
        "localPath": str(env.downloads_root / "missing" / "01.flac"),
    }

    moved = acquisition._move_soulseek_completed_files(
        env.config, "Artist", "Album", [row]
    )

    assert moved["installed_audio"] == []


def test_file_on_disk_before_the_attempt_is_never_its_own(env):
    album = _shared_folder_env(env)
    # Left by an earlier task or another download at the same local path.
    leftover = _write(album / "01.flac", b"leftover")
    cand = _candidate("u1", ["01.flac", "02.flac"])
    # slskd reports both done; only 02 was written (01 renamed or lost).
    env.on_download = lambda: _write(album / "02.flac", b"u1")
    env.listing = lambda: [_row("01.flac", DONE), _row("02.flac", DONE)]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert env.moves == []
    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2"
    assert leftover.read_bytes() == b"leftover"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert [p.name for p in target.iterdir()] == ["02.flac"]


# --- unexpected exits ------------------------------------------------------------


def test_exception_exit_cleans_up_the_attempt_and_the_best_files(env, monkeypatch):
    album = _shared_folder_env(env)
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"], folder="AlbumB")
    partial = env.downloads_root / "incomplete" / "AlbumB" / "01.flac"

    def on_download():
        if env.download_calls[-1][0] == "u1":
            _write(album / "01.flac", b"u1")
        else:
            _write(partial, b"half")

    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        if env.download_calls[-1][0] == "u2":
            polls["u2"] = polls.get("u2", 0) + 1
            if polls["u2"] == 1:  # u2 starts transferring...
                return [_row("01.flac", RUNNING, "u2", "AlbumB", nbytes=10)]
            if polls["u2"] == 2:  # ...then slskd fails
                raise RuntimeError("slskd exploded")
            return []  # slskd answers again during the abort cleanup
        return [_row("01.flac", DONE, "u1"), _row("02.flac", ERR, "u1")]

    env.on_download = on_download
    env.listing = listing

    with pytest.raises(RuntimeError, match="slskd exploded"):
        mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "failed"
    assert not (album / "01.flac").exists()  # the best attempt's file
    assert not partial.exists()  # the attempt in progress
    assert not (env.downloads_root / "_discography_failed" / ".stash").exists()


def test_exception_exit_keeps_files_on_disk_before_the_task(env):
    before = _write(env.downloads_root / "Album" / "01.flac", b"other")
    cand = _candidate("u1", ["01.flac"])

    def boom():
        raise RuntimeError("slskd exploded")

    env.listing = boom

    with pytest.raises(RuntimeError):
        mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert before.read_bytes() == b"other"


def test_failing_abort_cleanup_does_not_mask_the_original_exception(env, monkeypatch):
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: (_ for _ in ()).throw(RuntimeError("original"))

    def broken(*_a, **_k):
        raise OSError("disk gone")

    monkeypatch.setattr(mod, "_delete_attempt_files", broken)

    with pytest.raises(RuntimeError, match="original"):
        mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)


def test_exception_during_import_does_not_delete_the_downloads(env, monkeypatch):
    cand = _candidate("u1", ["01.flac"])
    env.listing = lambda: [_download("01.flac", DONE)]

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(mod, "_move_soulseek_completed_files", boom)

    with pytest.raises(OSError, match="disk full"):
        mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    # The import phase owns the files: abort leaves them for a retry.
    assert (env.downloads_root / "@@u1" / "Album" / "01.flac").exists()


# --- canonical MusicBrainz tags ----------------------------------------------------

# Captured at import time: the ``env`` fixture replaces it with a fake.
from crate.library_sync import LibrarySync as _RealLibrarySync  # noqa: E402

PEER_ALBUM = "Born Villain (96khz 24bit Vinyl)"
RG_MBID = "9ee4d8d0-3a0e-4f4e-9f0e-1b1d2c3a4b5c"
ARTIST_MBID = "8e494408-8620-4c6a-82c2-c2ca4a1e4f12"


def _flac(path: Path, **tags) -> Path:
    from mutagen.flac import FLAC

    path.parent.mkdir(parents=True, exist_ok=True)
    stream = (
        (4096).to_bytes(2, "big") * 2
        + bytes(6)
        + ((44100 << 44) | (1 << 41) | (15 << 36) | 44100).to_bytes(8, "big")
        + bytes(16)
    )
    path.write_bytes(b"fLaC" + bytes([128]) + len(stream).to_bytes(3, "big") + stream)
    audio = FLAC(path)
    for name, value in tags.items():
        audio[name] = [value]
    audio.save()
    return path


def _tags(path: Path) -> dict:
    from mutagen.flac import FLAC

    return {key: values[0] for key, values in FLAC(path).tags.items()}


def test_canonical_tags_replace_album_identity_and_keep_track_tags(tmp_path):
    path = _flac(
        tmp_path / "01.flac",
        album=PEER_ALBUM,
        albumartist="marilyn manson",
        artist="Marilyn Manson feat. Someone",
        title="Hey, Cruel World...",
        tracknumber="1",
    )
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(b"jpeg")

    written = mod.write_canonical_album_tags(
        [path, cover],
        album="Born Villain",
        albumartist="Marilyn Manson",
        release_group_mbid=RG_MBID,
        artist_mbid=ARTIST_MBID,
    )

    assert written == 1
    assert cover.read_bytes() == b"jpeg"
    tags = _tags(path)
    assert tags["album"] == "Born Villain"
    assert tags["albumartist"] == "Marilyn Manson"
    assert tags["musicbrainz_releasegroupid"] == RG_MBID
    assert tags["musicbrainz_albumartistid"] == ARTIST_MBID
    # Track-level tags are untouched.
    assert tags["title"] == "Hey, Cruel World..."
    assert tags["tracknumber"] == "1"
    assert tags["artist"] == "Marilyn Manson feat. Someone"
    # Read back the way the library scan reads them.
    from crate.audio import read_tags

    assert read_tags(path)["album"] == "Born Villain"


def test_canonical_tags_skip_empty_ids_and_never_raise(tmp_path):
    path = _flac(tmp_path / "01.flac", album=PEER_ALBUM)
    broken = tmp_path / "02.flac"
    broken.write_bytes(b"not audio")

    written = mod.write_canonical_album_tags(
        [path, broken, tmp_path / "missing.flac"],
        album="Born Villain",
        albumartist="Marilyn Manson",
    )

    assert written == 1
    tags = _tags(path)
    assert tags["album"] == "Born Villain"
    assert "musicbrainz_releasegroupid" not in tags
    assert "musicbrainz_albumartistid" not in tags


def _peer_album_download(env, monkeypatch):
    """A complete two-track album whose files carry the peer's own album tag."""
    _real_move_unmanaged(env, monkeypatch)
    env.materialize = False
    folder = env.downloads_root / "Born Villain (96khz 24bit Vinyl)"
    names = ["01.flac", "02.flac"]

    def on_download():
        for index, name in enumerate(names, start=1):
            _flac(
                folder / name,
                album=PEER_ALBUM,
                albumartist="marilyn manson",
                artist="Marilyn Manson",
                title=f"Track {index}",
                tracknumber=str(index),
            )

    env.on_download = on_download
    cand = _candidate("u1", names, folder="Born Villain (96khz 24bit Vinyl)")
    env.listing = lambda: [
        _row(n, DONE, folder="Born Villain (96khz 24bit Vinyl)") for n in names
    ]
    params = _params(
        [cand],
        artist="Marilyn Manson",
        album="Born Villain",
        release_group_mbid=RG_MBID,
        artist_mbid=ARTIST_MBID,
    )
    return params


def test_batch_import_writes_canonical_musicbrainz_tags(env, monkeypatch):
    params = _peer_album_download(env, monkeypatch)

    result = mod.handle_discography_soulseek_download("t1", params, env.config)

    assert env.finished[0]["status"] == "completed"
    album_dir = Path(env.config["library_path"]) / "Marilyn Manson" / "Born Villain"
    installed = sorted(album_dir.glob("*.flac"))
    assert len(installed) == 2
    for index, path in enumerate(installed, start=1):
        tags = _tags(path)
        assert tags["album"] == "Born Villain"
        assert tags["albumartist"] == "Marilyn Manson"
        assert tags["musicbrainz_releasegroupid"] == RG_MBID
        assert tags["musicbrainz_albumartistid"] == ARTIST_MBID
        assert tags["title"] == f"Track {index}"
        assert tags["tracknumber"] == str(index)
    # The import took its artist from the canonical albumartist tag.
    assert result["artist"] == "Marilyn Manson"
    assert env.synced == [(str(album_dir), "Marilyn Manson")]


def test_batch_import_library_album_is_named_after_the_musicbrainz_title(
    env, monkeypatch
):
    from crate import library_sync

    params = _peer_album_download(env, monkeypatch)
    upserts: list[dict] = []

    def upsert(*, artist_payload, album_payload, track_payloads, **_kw):
        upserts.append(album_payload)
        return (
            artist_payload["name"],
            1,
            "album-uid",
            {t["path"] for t in track_payloads},
        )

    # The real scanner, with its database edges faked.
    monkeypatch.setattr(library_sync, "LibrarySync", _RealLibrarySync)
    monkeypatch.setattr(library_sync, "get_library_artist", lambda *a, **k: None)
    monkeypatch.setattr(library_sync, "upsert_scanned_album", upsert)
    monkeypatch.setattr(library_sync, "get_album_id_by_path", lambda *_a, **_k: None)
    monkeypatch.setattr(library_sync, "get_tracks_by_album_id", lambda *_a, **_k: {})
    monkeypatch.setattr(library_sync, "delete_track_by_path", lambda *_a, **_k: None)
    monkeypatch.setattr(
        library_sync, "queue_artwork_materialization", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        _RealLibrarySync,
        "_refresh_artist_summary_unlocked",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "crate.native_scan.maybe_prepare_native_album_payload", lambda *a, **k: None
    )

    mod.handle_discography_soulseek_download("t1", params, env.config)

    assert env.finished[0]["status"] == "completed"
    (album_payload,) = upserts
    assert album_payload["name"] == "Born Villain"
    assert album_payload["tag_album"] == "Born Villain"


def test_manual_import_keeps_the_peer_tags(env, monkeypatch):
    # The shared import (manual downloads) never rewrites tags: only batch mode
    # writes the canonical ones, before calling it.
    _real_move_unmanaged(env, monkeypatch)
    from crate.worker_handlers import acquisition

    source = _flac(
        env.downloads_root / "Born Villain (96khz 24bit Vinyl)" / "01.flac",
        album=PEER_ALBUM,
        albumartist="marilyn manson",
        title="Track 1",
    )
    row = _download("01.flac", DONE, folder="Born Villain (96khz 24bit Vinyl)")

    moved = acquisition._move_soulseek_completed_files(
        env.config, "Marilyn Manson", "Born Villain", [row]
    )

    assert not source.exists()
    (installed,) = moved["installed_audio"]
    assert _tags(Path(installed))["album"] == PEER_ALBUM
    assert "musicbrainz_releasegroupid" not in _tags(Path(installed))


# --- concurrent downloads sharing a folder/file name ------------------------------

INTRO = "01 - Intro.flac"


def _concurrent_env(env):
    env.materialize = False
    c1 = _candidate("u1", [INTRO], folder="CD1")
    c2 = _candidate("u2", [INTRO], folder="AlbumB")
    return c1, c2, env.downloads_root / "CD1" / INTRO


def _u2_completes(env):
    _write(env.downloads_root / "AlbumB" / INTRO, b"u2")
    return [_row(INTRO, DONE, "u2", "AlbumB")]


def test_concurrent_download_listed_by_slskd_keeps_its_file(env):
    c1, c2, foreign = _concurrent_env(env)
    polls = {"n": 0}

    # Another task's transfer, listed by slskd for the whole run.
    other = _row(INTRO, RUNNING, "other", "Rips\\CD1", 10)

    def listing():
        polls["n"] += 1
        if env.download_calls[-1][0] == "u2":
            return [*_u2_completes(env), other]
        if polls["n"] == 2:
            _write(foreign, b"other task")  # its file lands at CD1/
        # u1 starts, then stalls.
        return [
            _row(INTRO, RUNNING, "u1", "CD1", HANDSHAKE + min(polls["n"], 2)),
            other,
        ]

    env.listing = listing

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "completed"
    assert foreign.read_bytes() == b"other task"


def test_file_of_a_transfer_that_never_started_is_never_deleted(env):
    # The other task's transfer is no longer listed (e.g. slskd cleared it),
    # but u1 only ever sat in the queue: it owns no file.
    c1, c2, foreign = _concurrent_env(env)
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        if env.download_calls[-1][0] == "u2":
            return _u2_completes(env)
        if polls["n"] == 2:
            _write(foreign, b"other task")
        return [_row(INTRO, QUEUED, "u1", "CD1", HANDSHAKE)]

    env.listing = listing

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert env.finished[0]["status"] == "completed"
    assert foreign.read_bytes() == b"other task"


def test_file_larger_than_the_transfer_is_never_deleted(env):
    c1, c2, foreign = _concurrent_env(env)
    polls = {"n": 0}

    def listing():
        polls["n"] += 1
        if env.download_calls[-1][0] == "u2":
            return _u2_completes(env)
        if polls["n"] == 2:
            _write(foreign, b"o" * 500)  # u1's file is 100 bytes
        return [_row(INTRO, RUNNING, "u1", "CD1", HANDSHAKE + min(polls["n"], 2))]

    env.listing = listing

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert foreign.read_bytes() == b"o" * 500


def test_nothing_is_deleted_when_slskd_cannot_be_listed(env, monkeypatch):
    c1, c2, _foreign = _concurrent_env(env)
    own = env.downloads_root / "CD1" / INTRO

    def on_download():
        if env.download_calls[-1][0] == "u1":
            _write(own, b"u1 partial")

    env.on_download = on_download
    env.listing = lambda: (
        _u2_completes(env)
        if env.download_calls[-1][0] == "u2"
        else [_row(INTRO, RUNNING, "u1", "CD1", HANDSHAKE)]
    )
    real = mod._foreign_claims
    monkeypatch.setattr(
        mod,
        "_foreign_claims",
        lambda attempt: (
            None if attempt.candidate["username"] == "u1" else real(attempt)
        ),
    )

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert own.read_bytes() == b"u1 partial"


# --- slskd partial files ------------------------------------------------------------


def test_vanished_transfers_never_import_partials_from_incomplete(env):
    root = env.downloads_root
    cand = _candidate("u1", ["01.flac", "02.flac"])

    def on_download():
        _write(root / "incomplete" / "Album" / "01.flac", b"half")
        _write(root / "incomplete" / "Album" / "02.flac", b"half")

    env.on_download = on_download
    env.listing = lambda: []  # slskd unreachable or restarting

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert env.moves == []
    assert result["status"] == "failed"
    assert env.finished[0]["status"] == "failed"
    # slskd never showed the transfers moving data, so nothing is attributed to
    # them: the partials stay for slskd (its retention or a resumed transfer).
    assert (root / "incomplete" / "Album" / "01.flac").exists()


def test_vanished_transfers_never_import_truncated_files(env):
    root = env.downloads_root
    cand = _candidate("u1", ["01.flac", "02.flac"])

    def on_download():
        _write(root / "u1" / "Album" / "01.flac", b"a" * 100)
        _write(root / "u1" / "Album" / "02.flac", b"b" * 40)  # truncated

    env.on_download = on_download
    env.listing = lambda: []

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert env.moves == []
    assert result["status"] == "failed"
    assert env.finished[0]["error"] == "incomplete: 1/2"


def test_completed_transfer_never_resolves_to_its_partial_copy(env):
    env.materialize = False
    root = env.downloads_root
    cand = _candidate("u1", ["01.flac"])
    # Only the partial copy is on disk, although slskd reports success.
    env.on_download = lambda: _write(root / "incomplete" / "Album" / "01.flac", b"h")
    env.listing = lambda: [_row("01.flac", DONE)]

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert env.moves == []
    assert result["status"] == "failed"


PEER_RELEASE = "11111111-2222-3333-4444-555555555555"
PEER_RELEASE_TRACK = "66666666-7777-8888-9999-000000000000"
RECORDING = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
PEER_ARTIST = "12345678-1234-1234-1234-123456789012"


def test_canonical_tags_drop_peer_release_ids_and_keep_recording_ids(tmp_path):
    path = _flac(
        tmp_path / "01.flac",
        album=PEER_ALBUM,
        musicbrainz_albumid=PEER_RELEASE,
        musicbrainz_releasetrackid=PEER_RELEASE_TRACK,
        musicbrainz_trackid=RECORDING,
        musicbrainz_artistid=PEER_ARTIST,
    )

    mod.write_canonical_album_tags(
        [path],
        album="Born Villain",
        albumartist="Marilyn Manson",
        release_group_mbid=RG_MBID,
        artist_mbid=ARTIST_MBID,
    )

    tags = _tags(path)
    assert "musicbrainz_albumid" not in tags
    assert "musicbrainz_releasetrackid" not in tags
    assert tags["musicbrainz_trackid"] == RECORDING
    assert tags["musicbrainz_artistid"] == PEER_ARTIST
    assert tags["musicbrainz_releasegroupid"] == RG_MBID


def test_canonical_tags_without_peer_release_ids_still_write_everything(tmp_path):
    # Deleting absent ids must not skip the rest of the file.
    path = _flac(tmp_path / "01.flac", album=PEER_ALBUM)

    written = mod.write_canonical_album_tags(
        [path],
        album="Born Villain",
        albumartist="Marilyn Manson",
        release_group_mbid=RG_MBID,
    )

    assert written == 1
    assert _tags(path)["album"] == "Born Villain"


def test_canonical_tags_on_mp3_use_the_picard_frames(tmp_path, monkeypatch):
    import mutagen
    from mutagen.easyid3 import EasyID3
    from mutagen.id3 import ID3

    path = tmp_path / "01.mp3"
    path.write_bytes(b"")
    peer = EasyID3()
    peer["album"] = PEER_ALBUM
    peer["musicbrainz_albumid"] = PEER_RELEASE
    peer["musicbrainz_releasetrackid"] = PEER_RELEASE_TRACK
    peer["musicbrainz_trackid"] = RECORDING
    peer.save(path)
    # mutagen.File cannot open an MP3 without audio frames: hand it the ID3
    # tag through the same easy interface it returns for a real MP3.
    monkeypatch.setattr(mutagen, "File", lambda target, easy=False: EasyID3(target))

    written = mod.write_canonical_album_tags(
        [path],
        album="Born Villain",
        albumartist="Marilyn Manson",
        release_group_mbid=RG_MBID,
        artist_mbid=ARTIST_MBID,
    )

    assert written == 1
    frames = ID3(path)
    assert str(frames["TALB"]) == "Born Villain"
    assert str(frames["TPE2"]) == "Marilyn Manson"
    assert str(frames["TXXX:MusicBrainz Release Group Id"]) == RG_MBID
    assert str(frames["TXXX:MusicBrainz Album Artist Id"]) == ARTIST_MBID
    assert "TXXX:MusicBrainz Album Id" not in frames
    assert "TXXX:MusicBrainz Release Track Id" not in frames
    assert frames["UFID:http://musicbrainz.org"].data.decode() == RECORDING


def test_mp4_release_ids_are_registered_as_picard_freeform_atoms():
    from mutagen.easymp4 import EasyMP4Tags

    mod.write_canonical_album_tags([], album="x", albumartist="y")

    for key in ("musicbrainz_releasegroupid", "musicbrainz_releasetrackid"):
        assert key in EasyMP4Tags.Get


# --- review follow-ups ------------------------------------------------------------


def test_handshake_bytes_on_a_queued_file_are_not_progress(env):
    # 0 bytes at first sight, then the ~28 KB slskd reports once queued remotely.
    polls = _polled(
        env,
        lambda n: [_row("01.flac", QUEUED, nbytes=0 if n == 1 else HANDSHAKE)],
    )

    outcome = _poll([_file("01.flac")])

    assert outcome.reason == "queued_timeout"
    assert polls["n"] * 5 == 300


def test_used_attempt_leftover_transfers_are_cancelled(env):
    # Three files, two required: the album is complete while 03 is stuck.
    cand = _candidate("u1", ["01.flac", "02.flac", "03.flac"], expected=2)
    env.listing = lambda: [
        _row("01.flac", DONE),
        _row("02.flac", DONE),
        _row("03.flac", RUNNING, nbytes=HANDSHAKE),
    ]

    mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert env.finished[0]["status"] == "completed"
    assert [r["id"] for r in env.cancelled_transfers] == ["u1-Album-03.flac"]


def test_cannot_complete_folder_is_not_left_on_its_first_failure(env):
    # 2 audio files, 3 required: it downloads in full and is set aside.
    cand = _candidate("u1", ["01.flac", "02.flac"], expected=3)
    polls = _polled(
        env,
        lambda n: [
            _row("01.flac", ERR),
            _row("02.flac", DONE if n >= 3 else RUNNING, nbytes=HANDSHAKE + n),
        ],
    )

    result = mod.handle_discography_soulseek_download("t1", _params([cand]), env.config)

    assert polls["n"] >= 3  # waited for 02 instead of giving up on poll 1
    assert result["status"] == "failed"
    target = env.downloads_root / "_discography_failed" / "b1" / "7"
    assert [p.name for p in target.iterdir()] == ["02.flac"]


def test_stash_cleanup_leaves_other_items_stash_directories(env):
    album = _shared_folder_env(env)
    other_item = env.downloads_root / "_discography_failed" / ".stash" / "b1" / "99"
    other_item.mkdir(parents=True)
    c1 = _candidate("u1", ["01.flac", "02.flac"])
    c2 = _candidate("u2", ["01.flac", "02.flac"])

    def on_download():
        user = env.download_calls[-1][0]
        _write(album / "01.flac", user.encode())

    env.on_download = on_download
    env.listing = lambda: [
        _row("01.flac", DONE, "u1"),
        _row("02.flac", ERR, "u1"),
        _row("01.flac", DONE, "u2"),
        _row("02.flac", QUEUED, "u2", nbytes=HANDSHAKE),
    ]

    mod.handle_discography_soulseek_download("t1", _params([c1, c2]), env.config)

    assert other_item.is_dir()
    assert not (other_item.parent / "7").exists()


def test_restore_never_forgets_a_stashed_file_whose_path_is_taken(tmp_path):
    root = tmp_path / "dl"
    original = _write(root / "Album" / "01.flac", b"someone else")
    stashed = _write(root / "_discography_failed" / ".stash" / "b1" / "7" / "x_01.flac")
    attempt = mod._Attempt({"username": "u1"})
    attempt.stashed = [(original, stashed)]

    mod._restore_stash(root, attempt)

    assert attempt.stashed == [(original, stashed)]
    assert stashed.exists()
    assert original.read_bytes() == b"someone else"
