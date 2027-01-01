"""Live slskd progress of discography items (batch summary and item detail)."""

import pytest

from crate import soulseek
from crate import soulseek_discography_progress as progress

FOLDER = "@@peer-b\\Music\\Album"


def _path(name: str, folder: str = FOLDER) -> str:
    return f"{folder}\\{name}"


def _status(**overrides) -> dict:
    return {
        "phase": "trying",
        "attempt": 2,
        "attempts": 4,
        "username": "peer-b",
        "previous_reason": "stalled",
        "last_resort": False,
        "folder": FOLDER,
        "quality": "FLAC 16/44",
        "files": [
            {"filename": _path("01.flac"), "size": 1000},
            {"filename": _path("02.flac"), "size": 2000},
            {"filename": _path("03.flac"), "size": 3000},
            {"filename": _path("04.flac"), "size": 4000},
            {"filename": _path("cover.jpg"), "size": 500},
        ],
        "abandoned": [{"attempt": 1, "username": "peer-a", "reason": "stalled"}],
        **overrides,
    }


def _item(item_id: int = 1, status: str = "downloading", **result) -> dict:
    return {
        "id": item_id,
        "status": status,
        "candidates": [],
        "result": {"download_status": _status(**result)},
    }


def _row(path: str, state: str, nbytes: int = 0, user: str = "peer-b", **extra):
    return {
        "username": user,
        "fullPath": path,
        "size": extra.pop("size", 0),
        "bytesTransferred": nbytes,
        "state": state,
        "averageSpeed": extra.pop("speed", 0),
        **extra,
    }


ROWS = [
    _row(_path("01.flac"), "Completed, Succeeded", 1000, size=1000),
    _row(_path("02.flac"), "InProgress", 500, size=2000, speed=40_000),
    # slskd reports handshake bytes on queued files: they are not progress.
    _row(_path("03.flac"), "Queued, Remotely", 28, size=3000),
    _row(_path("04.flac"), "Completed, Errored", 900, size=4000),
    # Same path from another peer, and another album of the same peer.
    _row(_path("cover.jpg"), "Completed, Succeeded", 500, user="peer-z", size=500),
    _row("@@peer-b\\Other\\01.flac", "InProgress", 100, size=900, speed=9_000),
]


@pytest.fixture
def slskd(monkeypatch):
    calls: list[float] = []
    state = {"rows": ROWS}

    def fetch(*, timeout):
        calls.append(timeout)
        return state["rows"]

    monkeypatch.setattr(soulseek, "fetch_downloads", fetch)
    state["calls"] = calls
    return state


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("Completed, Succeeded", "completed"),
        ("Completed, Errored", "failed"),
        ("Completed, Cancelled", "failed"),
        ("Completed, TimedOut", "failed"),
        ("Completed, Rejected", "failed"),
        ("InProgress", "downloading"),
        ("Initializing", "downloading"),
        ("Queued, Remotely", "queued"),
        ("Requested", "queued"),
        ("", "pending"),
    ],
)
def test_transfer_state_follows_the_worker_rules(state, expected):
    assert progress.transfer_state(state) == expected


def test_transfers_match_by_username_and_normalised_path():
    transfers = progress.current_transfers(_item(), ROWS)

    assert [(t["filename"], t["state"]) for t in transfers] == [
        ("01.flac", "completed"),
        ("02.flac", "downloading"),
        ("03.flac", "queued"),
        ("04.flac", "failed"),
        # peer-z has the same path: it is not this peer's transfer.
        ("cover.jpg", "pending"),
    ]
    running = transfers[1]
    assert running["bytes_transferred"] == 500
    assert running["percent"] == 25.0
    assert running["speed"] == 40_000
    assert [t["bytes_transferred"] for t in transfers] == [1000, 500, 0, 0, 0]


def test_path_matching_ignores_separators_and_case():
    rows = [_row("@@PEER-B/music/album/01.FLAC", "InProgress", 10, size=1000)]

    transfers = progress.current_transfers(_item(), rows)

    assert transfers[0]["state"] == "downloading"


def test_summary_math():
    transfers = progress.current_transfers(_item(), ROWS)

    assert progress.summarize(transfers, _status()) == {
        "files_done": 1,
        "files_failed": 1,
        "files_total": 5,
        "bytes_done": 1500,
        "bytes_total": 10_500,
        "speed": 40_000,
        "attempt": 2,
        "attempts": 4,
    }


def test_sizes_missing_from_the_status_come_from_slskd():
    item = _item(files=[{"filename": _path("02.flac"), "size": 0}])

    transfers = progress.current_transfers(item, ROWS)

    assert transfers[0]["size"] == 2000


def test_status_without_files_uses_the_saved_candidate_of_the_peer():
    item = _item(files=None)
    item["candidates"] = [
        {"username": "peer-a", "folder": "x", "files": [{"filename": "x\\1.flac"}]},
        {
            "username": "peer-b",
            "folder": FOLDER,
            "files": [{"filename": _path("01.flac"), "size": 1000}],
        },
    ]

    transfers = progress.current_transfers(item, ROWS)

    assert [t["filename"] for t in transfers] == ["01.flac"]


def test_unknown_files_fall_back_to_the_peer_rows_under_its_folder():
    transfers = progress.current_transfers(_item(files=None), ROWS)

    # The peer's other album (@@peer-b\\Other) is not this item's transfer.
    assert [t["path"] for t in transfers] == [
        _path("01.flac"),
        _path("02.flac"),
        _path("03.flac"),
        _path("04.flac"),
    ]


def test_unknown_files_and_folder_fall_back_to_every_row_of_the_peer():
    transfers = progress.current_transfers(_item(files=None, folder=""), ROWS)

    assert len(transfers) == 5
    assert "@@peer-b\\Other\\01.flac" in {t["path"] for t in transfers}


def test_batch_progress_reads_slskd_once_for_all_live_items(slskd):
    batch = {
        "id": "b1",
        "items": [
            _item(1),
            _item(2),
            {"id": 3, "status": "completed", "result": {"moved": 10}},
            _item(4, status="queued"),
            _item(5, phase="searching"),
        ],
    }

    sent = progress.with_progress(batch)

    assert slskd["calls"] == [progress.SLSKD_TIMEOUT_SECONDS]
    assert sent["slskd_available"] is True
    assert sent["items"][0]["progress"]["files_done"] == 1
    assert sent["items"][1]["progress"]["bytes_total"] == 10_500
    assert [item["progress"] for item in sent["items"][2:]] == [None, None, None]
    # The stored batch is not modified.
    assert "progress" not in batch["items"][0]


def test_batch_without_live_items_never_calls_slskd(slskd):
    batch = {"id": "b1", "items": [_item(1, status="completed"), _item(2, "queued")]}

    sent = progress.with_progress(batch)

    assert slskd["calls"] == []
    assert sent["slskd_available"] is None
    assert [item["progress"] for item in sent["items"]] == [None, None]


def test_slskd_down_leaves_progress_null(slskd):
    slskd["rows"] = None

    sent = progress.with_progress({"id": "b1", "items": [_item(1)]})

    assert sent["slskd_available"] is False
    assert sent["items"][0]["progress"] is None


def test_item_transfers_of_a_live_item(slskd):
    payload = progress.item_transfers(_item(7))

    assert slskd["calls"] == [progress.SLSKD_TIMEOUT_SECONDS]
    assert payload["item_id"] == 7
    assert payload["live"] is True
    assert payload["slskd_available"] is True
    assert payload["username"] == "peer-b"
    assert payload["quality"] == "FLAC 16/44"
    assert (payload["attempt"], payload["attempts"]) == (2, 4)
    assert payload["abandoned"] == [
        {"attempt": 1, "username": "peer-a", "reason": "stalled"}
    ]
    assert [f["state"] for f in payload["files"]] == [
        "completed",
        "downloading",
        "queued",
        "failed",
        "pending",
    ]
    assert payload["progress"]["files_total"] == 5


def test_item_transfers_of_an_item_that_is_not_live(slskd):
    item = _item(7, phase="searching", username=None)

    payload = progress.item_transfers(item)

    assert slskd["calls"] == []
    assert payload["live"] is False
    assert payload["slskd_available"] is None
    assert payload["files"] == []
    assert payload["abandoned"][0]["reason"] == "stalled"


def test_item_transfers_when_slskd_is_down(slskd):
    slskd["rows"] = None

    payload = progress.item_transfers(_item(7))

    assert payload["slskd_available"] is False
    assert payload["files"] == []
    assert payload["progress"] is None


def test_fetch_downloads_tells_slskd_down_from_no_downloads(monkeypatch):
    answers = {"data": None}
    seen: list[float] = []

    def fake_get(endpoint, params=None, *, timeout=10):
        seen.append(timeout)
        return answers["data"]

    monkeypatch.setattr(soulseek, "_get", fake_get)

    assert soulseek.fetch_downloads(timeout=3) is None
    answers["data"] = []
    assert soulseek.fetch_downloads(timeout=3) == []
    answers["data"] = [
        {
            "username": "peer-b",
            "directories": [
                {
                    "directory": "Music\\Album",
                    "files": [
                        {"filename": "Music\\Album\\01.flac", "state": "InProgress"}
                    ],
                }
            ],
        }
    ]
    rows = soulseek.fetch_downloads(timeout=3)
    assert rows is not None
    assert [(r["username"], r["fullPath"]) for r in rows] == [
        ("peer-b", "Music\\Album\\01.flac")
    ]
    assert seen == [3, 3, 3]
    # get_downloads keeps its contract: an empty list when slskd is down.
    answers["data"] = None
    assert soulseek.get_downloads() == []


def test_item_transfers_of_a_finished_item_keep_its_peer_history(slskd):
    history = [
        {"attempt": 1, "username": "peer-a", "reason": "stalled"},
        {"attempt": 2, "username": "peer-b", "reason": "mostly_failed"},
    ]
    item = {
        "id": 7,
        "status": "failed",
        "candidates": [],
        "result": {"set_aside": "/dl/_discography_failed/b1/7", "abandoned": history},
    }

    payload = progress.item_transfers(item)

    assert slskd["calls"] == []
    assert payload["live"] is False
    assert payload["item_status"] == "failed"
    assert payload["abandoned"] == history


def test_unexpected_slskd_payload_degrades_instead_of_raising(monkeypatch):
    def broken(*, timeout):
        raise TypeError("'NoneType' object is not iterable")

    monkeypatch.setattr(soulseek, "fetch_downloads", broken)

    sent = progress.with_progress({"id": "b1", "items": [_item(1), _item(2)]})
    payload = progress.item_transfers(_item(7))

    assert sent["slskd_available"] is False
    assert [item["progress"] for item in sent["items"]] == [None, None]
    assert payload["slskd_available"] is False
    assert payload["files"] == []
    assert payload["progress"] is None


def test_progress_timeout_stays_below_the_worker_reads():
    # A busy slskd still answers the worker's 10 s reads.
    assert 5 < progress.SLSKD_TIMEOUT_SECONDS < 10
