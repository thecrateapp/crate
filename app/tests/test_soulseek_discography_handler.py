"""soulseek_discography drives a batch: one search per run, then dispatches downloads."""

import json
from datetime import datetime, timedelta, timezone

import musicbrainzngs
import pytest

from crate.musicbrainz_client import MusicBrainzUnavailable
from crate.worker_handlers import RUN_AGAIN_AFTER_KEY
from crate.worker_handlers.soulseek_discography import (
    SOULSEEK_DISCOGRAPHY_TASK_HANDLERS,
    _handle_soulseek_discography,
)

MODULE = "crate.worker_handlers.soulseek_discography"


def _item(item_id=1, **overrides):
    item = {
        "id": item_id,
        "batch_id": "batch-1",
        "position": item_id,
        "release_group_mbid": f"rg-{item_id}",
        "title": "Things We Lost in the Fire",
        "status": "pending",
        "upgrade": False,
        "local_album_id": None,
        "edition_track_counts": [9],
        "search_id": None,
        "search_started_at": None,
        "search_query_index": 0,
        "candidates": None,
        "selected_candidate": None,
    }
    item.update(overrides)
    return item


def _candidate(username, **overrides):
    candidate = {
        "username": username,
        "folder": "@@x\\Low\\Things We Lost in the Fire",
        "files": [{"filename": "01.flac", "size": 1}],
        "audio_count": 9,
        "expected_track_count": 9,
        "quality": "FLAC 16/44",
        "quality_rank": 2,
        "track_match": "exact",
        "name_match": "exact",
        "free_slot": True,
        "speed": 100,
    }
    candidate.update(overrides)
    return candidate


class World:
    """In-memory batch and recorded calls behind the handler's collaborators."""

    def __init__(self):
        self.batch = {
            "id": "batch-1",
            "artist_name": "Low",
            "status": "searching",
            "next_search_at": None,
            "items": [_item()],
        }
        self.calls: list[tuple] = []
        self.slot_wait = 0.0
        self.sem_max = 2
        self.manual_active = 0
        self.search_status = {"isComplete": True}
        self.search_rows: list[dict] = []
        self.search_id_to_return: str | None = "s-1"
        self.counts_error: Exception | None = None
        self.cancelled = False
        self.slskd_status = {"connected": True, "loggedIn": True}

    def item(self, item_id=1):
        return next(i for i in self.batch["items"] if i["id"] == item_id)


@pytest.fixture
def world(monkeypatch):
    w = World()

    def record(name):
        def _call(*args, **kwargs):
            w.calls.append((name, args, kwargs))

        return _call

    def update_item(item_id, **fields):
        w.calls.append(("update_item", (item_id,), fields))
        w.item(item_id).update(fields)

    def set_state(batch_id, *, status=None, next_search_at="keep", error=None):
        w.calls.append(
            (
                "set_state",
                (batch_id,),
                {"status": status, "next_search_at": next_search_at},
            )
        )
        if status is not None:
            w.batch["status"] = status
        if next_search_at != "keep":
            w.batch["next_search_at"] = next_search_at

    def next_item(batch_id):
        for item in w.batch["items"]:
            if item["status"] in ("searching", "pending"):
                return dict(item)
        return None

    def reserve(provider, interval):
        w.calls.append(("reserve", (provider, interval), {}))
        return w.slot_wait

    def start_search(query):
        w.calls.append(("start_search", (query,), {}))
        return w.search_id_to_return

    def counts(mbid):
        if w.counts_error:
            raise w.counts_error
        return [9]

    monkeypatch.setattr(f"{MODULE}.get_discography_batch", lambda _id: w.batch)
    monkeypatch.setattr(f"{MODULE}.get_next_search_item", next_item)
    monkeypatch.setattr(f"{MODULE}.update_discography_item", update_item)
    monkeypatch.setattr(f"{MODULE}.set_discography_batch_state", set_state)
    monkeypatch.setattr(f"{MODULE}.is_cancelled", lambda _task_id: w.cancelled)
    monkeypatch.setattr(f"{MODULE}.emit_progress", lambda *_a, **_kw: None)
    monkeypatch.setattr(f"{MODULE}.reserve_provider_slot", reserve)
    monkeypatch.setattr(
        f"{MODULE}.get_setting",
        lambda key, default="": {
            "soulseek_discography_search_interval": "10",
            "soulseek_quality": "flac",
        }.get(key, default),
    )
    monkeypatch.setattr(
        f"{MODULE}.get_int_setting",
        lambda key, default: {"soulseek_discography_search_interval": 10}.get(
            key, default
        ),
    )
    monkeypatch.setattr(f"{MODULE}.soulseek.start_search", start_search)
    monkeypatch.setattr(f"{MODULE}.soulseek.get_status", lambda: w.slskd_status)
    monkeypatch.setattr(
        f"{MODULE}.soulseek.get_search_status", lambda _id: w.search_status
    )
    monkeypatch.setattr(
        f"{MODULE}.soulseek.get_search_results",
        lambda search_id, quality: (
            w.calls.append(("get_results", (search_id, quality), {})) or w.search_rows
        ),
    )
    monkeypatch.setattr(
        f"{MODULE}.reconcile_discography_downloads", record("reconcile")
    )

    def cancel_batch(batch_id, task_id):
        w.calls.append(("cancel_batch", (batch_id, task_id), {}))
        w.batch["status"] = "cancelled"
        return True

    monkeypatch.setattr(f"{MODULE}.cancel_discography_batch_by_driver", cancel_batch)
    monkeypatch.setattr(
        f"{MODULE}.count_active_manual_download_tasks",
        lambda types: w.manual_active,
    )
    monkeypatch.setattr(f"{MODULE}.get_album_quality_map", lambda ids, **kw: {})
    monkeypatch.setattr("crate.musicbrainz_ext.get_release_group_track_counts", counts)
    monkeypatch.setattr("crate.actors.DOWNLOAD_SEM_MAX", 2)
    monkeypatch.setattr(
        "crate.actors.DOWNLOAD_TASK_TYPES", frozenset({"soulseek_download"})
    )
    monkeypatch.setattr("time.sleep", _forbidden_sleep)
    return w


def _forbidden_sleep(_seconds):
    raise AssertionError("the handler must never sleep")


def _names(world):
    return [c[0] for c in world.calls]


def _fields(world, name):
    return [c[2] for c in world.calls if c[0] == name]


def test_search_phase_reserves_slot_and_starts_first_query(world):
    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert ("reserve", ("soulseek_search", 10.0), {}) in world.calls
    assert ("start_search", ("low things we lost in the fire",), {}) in world.calls
    assert result[RUN_AGAIN_AFTER_KEY] == 5
    item = world.item()
    assert item["status"] == "searching"
    assert item["search_id"] == "s-1"
    assert item["search_started_at"] is not None


def test_search_phase_waits_for_global_slot_without_sleeping(world):
    world.slot_wait = 7.5

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result[RUN_AGAIN_AFTER_KEY] == 7.5
    assert "start_search" not in _names(world)
    assert world.batch["next_search_at"] is not None
    assert world.item()["status"] == "pending"


def test_search_phase_waits_out_a_booked_slot_in_the_future(world):
    world.batch["next_search_at"] = datetime.now(timezone.utc) + timedelta(seconds=30)

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert 25 < result[RUN_AGAIN_AFTER_KEY] <= 30
    assert "reserve" not in _names(world)
    assert "start_search" not in _names(world)


def test_search_phase_searches_without_reserving_when_slot_was_booked(world):
    world.batch["next_search_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert "reserve" not in _names(world)
    assert "start_search" in _names(world)
    assert world.batch["next_search_at"] is None
    assert result[RUN_AGAIN_AFTER_KEY] == 5


@pytest.mark.parametrize(
    ("interval", "overdue", "rebooks"),
    [
        (10, 30, False),  # a late requeue within the 60 s floor keeps its slot
        (10, 61, True),
        (90, 80, False),  # above the floor the interval itself is the grace
        (90, 91, True),
    ],
)
def test_search_phase_stale_grace_is_the_interval_with_a_60_second_floor(
    world, monkeypatch, interval, overdue, rebooks
):
    monkeypatch.setattr(f"{MODULE}.get_int_setting", lambda key, default: interval)
    world.batch["next_search_at"] = datetime.now(timezone.utc) - timedelta(
        seconds=overdue
    )

    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert ("reserve" in _names(world)) is rebooks
    assert "start_search" in _names(world)


def test_search_phase_reserves_again_when_the_booked_slot_is_stale(world):
    # A crash or a late resume left a slot booked long ago: other batches may
    # have searched since, so the global pause must be honoured again.
    world.batch["next_search_at"] = datetime.now(timezone.utc) - timedelta(hours=1)
    world.slot_wait = 7.5

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert ("reserve", ("soulseek_search", 10.0), {}) in world.calls
    assert "start_search" not in _names(world)
    assert result[RUN_AGAIN_AFTER_KEY] == 7.5
    assert world.batch["next_search_at"] > datetime.now(timezone.utc)


def test_search_phase_searches_after_reserving_a_free_slot_for_a_stale_booking(world):
    world.batch["next_search_at"] = datetime.now(timezone.utc) - timedelta(hours=1)

    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert _names(world).index("reserve") < _names(world).index("start_search")
    assert world.batch["next_search_at"] is None


def test_search_phase_marks_item_not_found_when_soulseek_is_unavailable(world):
    world.search_id_to_return = None

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    item = world.item()
    assert item["status"] == "not_found"
    assert item["error"] == "soulseek unavailable"
    assert RUN_AGAIN_AFTER_KEY in result


def test_search_phase_polls_until_complete_or_timeout(world):
    started = datetime.now(timezone.utc) - timedelta(seconds=10)
    world.batch["items"] = [
        _item(status="searching", search_id="s-1", search_started_at=started)
    ]
    world.search_status = {"isComplete": False}

    waiting = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})
    assert waiting[RUN_AGAIN_AFTER_KEY] == 5
    assert "get_results" not in _names(world)

    world.search_status = {"isComplete": True}
    world.search_rows = [
        {
            "username": "alice",
            "folder": "@@x\\Low\\Things We Lost in the Fire",
            "album": "Things We Lost in the Fire",
            "quality": "FLAC 16/44",
            "freeSlot": True,
            "speed": 10,
            "files": [{"filename": f"{n:02d}.flac", "size": 1} for n in range(1, 10)],
        }
    ]
    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})
    assert ("get_results", ("s-1", "flac"), {}) in world.calls
    assert world.item()["status"] == "found"
    assert world.item()["candidates"][0]["username"] == "alice"


def test_search_phase_stops_polling_after_timeout(world):
    started = datetime.now(timezone.utc) - timedelta(seconds=60)
    world.batch["items"] = [
        _item(
            status="searching",
            search_id="s-1",
            search_started_at=started,
            search_query_index=1,
        )
    ]
    world.search_status = {"isComplete": False}

    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert ("get_results", ("s-1", "flac"), {}) in world.calls
    assert world.item()["status"] == "not_found"


def test_search_phase_falls_back_to_title_only_query(world):
    started = datetime.now(timezone.utc) - timedelta(seconds=10)
    world.batch["items"] = [
        _item(status="searching", search_id="s-1", search_started_at=started)
    ]

    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    item = world.item()
    assert item["search_query_index"] == 1
    assert item["search_id"] is None
    assert item["status"] == "searching"

    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})
    assert ("start_search", ("things we lost in the fire",), {}) in world.calls


def test_search_phase_fetches_missing_edition_track_counts(world):
    world.batch["items"] = [_item(edition_track_counts=None)]

    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert world.item()["edition_track_counts"] == [9]


def test_search_phase_waits_when_musicbrainz_unavailable(world):
    world.batch["items"] = [_item(edition_track_counts=None)]
    world.counts_error = MusicBrainzUnavailable("cooldown")

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result[RUN_AGAIN_AFTER_KEY] == 300
    assert world.item()["status"] == "pending"
    assert "update_item" not in _names(world)
    assert "start_search" not in _names(world)


def test_search_phase_finishes_in_review_with_spread_peers(world):
    shared = [_candidate("alice"), _candidate("bob")]
    world.batch["items"] = [
        _item(1, status="found", candidates=shared),
        _item(2, status="found", candidates=shared),
        _item(3, status="not_found", candidates=[]),
        _item(4, status="doubtful", candidates=[_candidate("carol")]),
    ]

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "review", "found": 2, "doubtful": 1, "not_found": 1}
    assert world.batch["status"] == "review"
    assert world.item(1)["selected_candidate"] == 0
    assert world.item(2)["selected_candidate"] == 1  # alice is already in use
    assert world.item(3)["selected_candidate"] is None
    assert world.item(4)["selected_candidate"] == 0


def test_download_phase_reconciles_before_dispatch(world, monkeypatch):
    world.batch["status"] = "downloading"
    world.batch["items"] = [_item(status="downloading", download_task_id="d-1")]
    monkeypatch.setattr(
        f"{MODULE}.claim_and_enqueue_discography_download",
        lambda batch_id, *, quota, build_task_params: world.calls.append(
            ("claim", (batch_id,), {"quota": quota, "build": build_task_params})
        ),
    )

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert _names(world)[:2] == ["reconcile", "claim"]
    claim = _fields(world, "claim")[0]
    assert claim["quota"] == 1
    from crate.acquisition_tasks import build_soulseek_discography_download_params

    assert claim["build"] is build_soulseek_discography_download_params
    assert result[RUN_AGAIN_AFTER_KEY] == 15


def test_download_phase_waits_while_manual_download_is_pending(world, monkeypatch):
    monkeypatch.setattr("crate.actors.DOWNLOAD_SEM_MAX", 1)
    world.manual_active = 1
    world.batch["status"] = "downloading"
    world.batch["items"] = [_item(status="queued")]
    monkeypatch.setattr(
        f"{MODULE}.claim_and_enqueue_discography_download",
        lambda batch_id, *, quota, build_task_params: world.calls.append(
            ("claim", (batch_id,), {"quota": quota})
        ),
    )

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert _fields(world, "claim") == [{"quota": 0}]
    assert result[RUN_AGAIN_AFTER_KEY] == 15


def test_download_phase_finishes_when_all_items_terminal(world, monkeypatch):
    world.batch["status"] = "downloading"
    world.batch["items"] = [
        _item(1, status="completed"),
        _item(2, status="failed"),
        _item(3, status="not_found"),
    ]
    monkeypatch.setattr(
        f"{MODULE}.claim_and_enqueue_discography_download",
        lambda *_a, **_kw: None,
    )

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "done", "completed": 1, "failed": 1}
    assert world.batch["status"] == "done"


@pytest.mark.parametrize("phase", ["searching", "downloading"])
def test_cancelled_task_marks_batch_cancelled(world, phase):
    world.batch["status"] = phase
    world.cancelled = True

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "cancelled"}
    assert world.batch["status"] == "cancelled"
    # Items are released the way the cancel endpoint does, in one call.
    assert _names(world) == ["cancel_batch"]


def test_second_run_after_review_is_skipped(world):
    world.batch["status"] = "review"

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "skipped"}
    assert world.calls == []


def test_handler_is_registered():
    assert SOULSEEK_DISCOGRAPHY_TASK_HANDLERS == {
        "soulseek_discography": _handle_soulseek_discography
    }


def test_search_phase_stops_without_further_writes_when_batch_is_cancelled(
    world, monkeypatch
):
    world.batch["items"] = [_item(status="found", candidates=[_candidate("a")])]
    world.batch["items"][0]["status"] = "found"
    monkeypatch.setattr(f"{MODULE}.get_next_search_item", lambda _id: None)
    writes = []

    def refuse(batch_id, **fields):
        writes.append(fields)
        return False

    monkeypatch.setattr(f"{MODULE}.set_discography_batch_state", refuse)

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "cancelled"}
    assert writes == [{"status": "review"}]
    assert RUN_AGAIN_AFTER_KEY not in result


def test_item_write_refused_by_cancelled_batch_ends_the_run(world, monkeypatch):
    monkeypatch.setattr(
        f"{MODULE}.update_discography_item", lambda item_id, **fields: False
    )

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "cancelled"}
    assert RUN_AGAIN_AFTER_KEY not in result


def test_download_phase_does_not_overwrite_cancelled_with_done(world, monkeypatch):
    world.batch["status"] = "downloading"
    monkeypatch.setattr(f"{MODULE}.reconcile_discography_downloads", lambda _id: 0)
    monkeypatch.setattr(
        f"{MODULE}.claim_and_enqueue_discography_download", lambda *a, **k: None
    )
    monkeypatch.setattr(f"{MODULE}.count_active_manual_download_tasks", lambda _t: 0)
    monkeypatch.setattr(f"{MODULE}.set_discography_batch_state", lambda *a, **k: False)

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "cancelled"}


def test_search_phase_finishes_done_when_no_item_has_candidates(world):
    world.batch["items"] = [
        _item(1, status="not_found", candidates=[]),
        _item(2, status="not_found", candidates=[]),
    ]

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result == {"status": "done", "found": 0, "doubtful": 0, "not_found": 2}
    assert world.batch["status"] == "done"
    assert RUN_AGAIN_AFTER_KEY not in result


def test_stale_driver_that_does_not_own_the_batch_is_skipped(world):
    world.batch["task_id"] = "t-owner"

    result = _handle_soulseek_discography("t-stale", {"batch_id": "batch-1"}, {})

    assert result == {"status": "skipped"}
    assert world.calls == []


def test_cancelled_stale_driver_never_cancels_the_batch(world):
    world.batch["task_id"] = "t-owner"
    world.cancelled = True

    result = _handle_soulseek_discography("t-stale", {"batch_id": "batch-1"}, {})

    assert result == {"status": "skipped"}
    assert world.batch["status"] == "searching"
    assert world.calls == []


def test_owning_driver_runs_normally(world):
    world.batch["task_id"] = "t1"

    _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert "start_search" in _names(world)


def test_search_phase_waits_when_musicbrainz_network_fails(world):
    world.batch["items"] = [_item(edition_track_counts=None)]
    world.counts_error = musicbrainzngs.NetworkError("connection reset")

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert result[RUN_AGAIN_AFTER_KEY] == 300
    assert json.loads(result["progress"])["item"] == "Waiting for MusicBrainz"
    assert world.item()["status"] == "pending"
    assert world.item()["edition_track_counts"] is None
    assert "update_item" not in _names(world)
    assert "start_search" not in _names(world)


def test_search_phase_searches_without_counts_when_release_group_is_gone(world):
    world.batch["items"] = [_item(edition_track_counts=None)]
    world.counts_error = musicbrainzngs.ResponseError("404 Not Found")

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert world.item()["edition_track_counts"] == []
    assert "start_search" in _names(world)
    assert world.item()["status"] == "searching"
    assert result[RUN_AGAIN_AFTER_KEY] == 5


@pytest.mark.parametrize(
    "slskd_status",
    [
        {"connected": False, "loggedIn": False},
        # Connected to the server but not logged in: searches cannot run either.
        {"connected": True, "loggedIn": False},
    ],
)
def test_search_phase_waits_for_soulseek_when_slskd_is_disconnected(
    world, slskd_status
):
    world.search_id_to_return = None
    world.slskd_status = slskd_status

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    item = world.item()
    assert item["status"] == "pending"
    assert item.get("error") is None
    assert "update_item" not in _names(world)
    assert result[RUN_AGAIN_AFTER_KEY] == 300
    assert json.loads(result["progress"])["item"] == "Waiting for Soulseek"


def test_download_phase_progress_counts_finished_downloads(world, monkeypatch):
    world.batch["status"] = "downloading"
    world.batch["items"] = [
        _item(1, status="completed"),
        _item(2, status="failed"),
        _item(3, status="downloading", download_task_id="d-3"),
        _item(4, status="queued"),
        _item(5, status="skipped"),  # never selected: not part of the downloads
        _item(6, status="not_found"),
    ]
    monkeypatch.setattr(
        f"{MODULE}.claim_and_enqueue_discography_download", lambda *_a, **_kw: None
    )

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    progress = json.loads(result["progress"])
    assert progress["phase"] == "downloading"
    assert (progress["done"], progress["total"]) == (2, 4)


def test_search_phase_progress_counts_resolved_items(world):
    world.batch["items"] = [
        _item(1, status="found"),
        _item(2, status="not_found"),
        _item(3, status="pending"),
        _item(4, status="pending"),
    ]

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    progress = json.loads(result["progress"])
    assert progress["phase"] == "searching"
    assert (progress["done"], progress["total"]) == (2, 4)


def test_search_phase_progress_counts_the_item_resolved_in_this_run(world, monkeypatch):
    world.batch["items"] = [
        _item(1, status="found"),
        _item(
            2,
            status="searching",
            search_id="s-1",
            search_started_at=None,
            search_query_index=1,
        ),
        _item(3, status="pending"),
    ]
    # The batch read at the start of the run does not see this run's item write.
    monkeypatch.setattr(
        f"{MODULE}.update_discography_item",
        lambda item_id, **fields: world.calls.append(
            ("update_item", (item_id,), fields)
        ),
    )

    result = _handle_soulseek_discography("t1", {"batch_id": "batch-1"}, {})

    assert _fields(world, "update_item")[-1]["status"] == "not_found"

    progress = json.loads(result["progress"])
    assert (progress["done"], progress["total"]) == (2, 3)
