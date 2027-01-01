"""Admin API for Soulseek discography batches."""

from contextlib import contextmanager

import pytest

from crate.musicbrainz_client import MusicBrainzUnavailable

ARTIST_MBID = "11111111-1111-1111-1111-111111111111"
BATCH_ID = "22222222-2222-2222-2222-222222222222"
REPO = "crate.db.repositories.soulseek_discography"
API = "crate.api.acquisition_discography"


def _group(index: int, **overrides) -> dict:
    return {
        "release_group_mbid": f"rg-{index}",
        "title": f"MB Title {index}",
        "primary_type": "Album",
        "secondary_types": [],
        "first_release_date": f"199{index % 10}-01-01",
        "year": f"199{index % 10}",
        "in_library": False,
        "local_album_id": None,
        "local_quality": None,
        "default_selected": True,
        **overrides,
    }


def _view(groups: list[dict]) -> dict:
    return {
        "artist_mbid": ARTIST_MBID,
        "artist_name": "Artist",
        "local_artist_name": None,
        "release_groups": groups,
    }


def _batch(status: str = "review", **overrides) -> dict:
    return {
        "id": BATCH_ID,
        "artist_name": "Artist",
        "artist_mbid": ARTIST_MBID,
        "library_artist_id": None,
        "status": status,
        "task_id": "task-1",
        "created_by": 1,
        "next_search_at": None,
        "last_dispatched_at": None,
        "error": None,
        "created_at": None,
        "updated_at": None,
        "items": [],
        **overrides,
    }


class _Session:
    """Stand-in transaction: records commit/rollback and is handed to every write."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False


@pytest.fixture
def fake_tx(monkeypatch):
    session = _Session()

    @contextmanager
    def _scope():
        try:
            yield session
        except BaseException:
            session.rolled_back = True
            raise
        else:
            session.committed = True

    monkeypatch.setattr(f"{REPO}.transaction_scope", _scope)
    return session


@pytest.fixture
def create_body():
    return {
        "artist_mbid": ARTIST_MBID,
        "artist_name": "Artist",
        "library_artist_id": 7,
        "items": [
            {"release_group_mbid": "rg-1", "upgrade": False},
            {"release_group_mbid": "rg-2", "upgrade": True},
        ],
    }


def test_search_musicbrainz_artists_returns_candidates(test_app, monkeypatch):
    seen = {}

    def _search(name, *, limit=10):
        seen.update(name=name, limit=limit)
        return [
            {
                "mbid": ARTIST_MBID,
                "name": "Artist",
                "disambiguation": "",
                "country": "ES",
                "begin": "1990",
                "end": "",
                "score": 100,
            }
        ]

    monkeypatch.setattr(f"{API}.search_artists", _search)
    resp = test_app.get("/api/acquisition/musicbrainz/artists?q=Artist&limit=5")

    assert resp.status_code == 200
    assert resp.json()["items"][0]["mbid"] == ARTIST_MBID
    assert seen == {"name": "Artist", "limit": 5}
    assert test_app.get("/api/acquisition/musicbrainz/artists?q=a").status_code == 422
    assert (
        test_app.get("/api/acquisition/musicbrainz/artists?q=ab&limit=26").status_code
        == 422
    )


def test_search_musicbrainz_artists_returns_503_when_unavailable(test_app, monkeypatch):
    def _boom(name, *, limit=10):
        raise MusicBrainzUnavailable("down")

    monkeypatch.setattr(f"{API}.search_artists", _boom)
    resp = test_app.get("/api/acquisition/musicbrainz/artists?q=Artist")

    assert resp.status_code == 503
    assert resp.json()["detail"] == "MusicBrainz is not responding"


def test_search_musicbrainz_artists_returns_503_on_network_error(test_app, monkeypatch):
    import musicbrainzngs

    def _boom(name, *, limit=10):
        raise musicbrainzngs.NetworkError("timeout")

    monkeypatch.setattr(f"{API}.search_artists", _boom)
    resp = test_app.get("/api/acquisition/musicbrainz/artists?q=Artist")

    assert resp.status_code == 503


def test_artist_mbid_route_invalidates_library_and_artist_caches():
    from crate.api.cache_events import _match_invalidation_scopes

    assert _match_invalidation_scopes(
        "/api/acquisition/discography/artists/42/mbid"
    ) == [
        "library",
        "artist:42",
    ]
    assert _match_invalidation_scopes("/api/acquisition/discography/abc") == []


def test_discography_returns_503_when_musicbrainz_unavailable(test_app, monkeypatch):
    def _boom(mbid, *, artist_name):
        raise MusicBrainzUnavailable("down")

    monkeypatch.setattr(f"{API}.build_discography_view", _boom)
    resp = test_app.get(
        f"/api/acquisition/musicbrainz/artists/{ARTIST_MBID}/discography"
    )

    assert resp.status_code == 503
    assert resp.json()["detail"] == "MusicBrainz is not responding"


def test_discography_returns_503_on_musicbrainz_network_error(test_app, monkeypatch):
    import musicbrainzngs

    def _network_down(mbid, **kwargs):
        raise musicbrainzngs.NetworkError("connection reset")

    monkeypatch.setattr(
        "crate.soulseek_discography_view.get_artist_releases", _network_down
    )
    monkeypatch.setattr(
        "crate.soulseek_discography_view.is_musicbrainz_unavailable", lambda: False
    )
    resp = test_app.get(
        f"/api/acquisition/musicbrainz/artists/{ARTIST_MBID}/discography"
    )

    assert resp.status_code == 503
    assert resp.json()["detail"] == "MusicBrainz is not responding"


def test_discography_returns_view_and_never_caches_an_empty_one(test_app, monkeypatch):
    monkeypatch.setattr(f"{API}.get_int_setting", lambda key, default: default)
    views = iter([_view([_group(1)]), _view([])])
    monkeypatch.setattr(
        f"{API}.build_discography_view", lambda mbid, *, artist_name: next(views)
    )
    url = f"/api/acquisition/musicbrainz/artists/{ARTIST_MBID}/discography?artist_name=Artist"

    full = test_app.get(url)
    empty = test_app.get(url)

    assert full.status_code == 200
    assert full.json()["release_groups"][0]["title"] == "MB Title 1"
    assert "no-store" not in full.headers.get("cache-control", "")
    assert empty.status_code == 200
    assert empty.json()["release_groups"] == []
    assert empty.headers["cache-control"] == "no-store"


def test_discography_view_reports_the_configured_batch_limit(test_app, monkeypatch):
    seen = []

    def _setting(key, default):
        seen.append((key, default))
        return 12

    monkeypatch.setattr(f"{API}.get_int_setting", _setting)
    monkeypatch.setattr(
        f"{API}.build_discography_view",
        lambda mbid, *, artist_name: _view([_group(1)]),
    )

    resp = test_app.get(
        f"/api/acquisition/musicbrainz/artists/{ARTIST_MBID}/discography"
    )

    assert resp.status_code == 200
    assert resp.json()["max_albums"] == 12
    assert seen == [("soulseek_discography_max_albums", 50)]


def test_set_artist_mbid_never_overwrites(test_app, monkeypatch):
    monkeypatch.setattr(
        f"{API}.get_library_artist_by_id",
        lambda artist_id: {"id": artist_id, "mbid": "existing-mbid"},
    )
    monkeypatch.setattr(
        f"{API}.set_artist_mbid_if_missing", lambda artist_id, mbid: False
    )
    resp = test_app.put(
        "/api/acquisition/discography/artists/5/mbid", json={"mbid": ARTIST_MBID}
    )

    assert resp.status_code == 200
    assert resp.json() == {"saved": False, "mbid": "existing-mbid"}


def test_set_artist_mbid_returns_404_for_unknown_artist(test_app, monkeypatch):
    monkeypatch.setattr(f"{API}.get_library_artist_by_id", lambda artist_id: None)
    resp = test_app.put(
        "/api/acquisition/discography/artists/5/mbid", json={"mbid": ARTIST_MBID}
    )
    assert resp.status_code == 404


@pytest.fixture
def create_stubs(monkeypatch, fake_tx):
    """Patch the batch/task writes and record every call with its session."""
    calls: dict[str, list] = {"batch": [], "task": [], "attach": []}

    def _create_batch(**kwargs):
        calls["batch"].append(kwargs)
        return BATCH_ID

    def _create_task(task_type, params=None, dedup_key="", **kwargs):
        calls["task"].append(
            {"type": task_type, "params": params, "dedup_key": dedup_key, **kwargs}
        )
        return "task-new"

    def _attach(batch_id, task_id, *, session=None):
        calls["attach"].append(
            {"batch_id": batch_id, "task_id": task_id, "session": session}
        )

    monkeypatch.setattr(f"{REPO}.create_discography_batch", _create_batch)
    monkeypatch.setattr(f"{REPO}.create_task_dedup", _create_task)
    monkeypatch.setattr(f"{REPO}.attach_discography_batch_task", _attach)
    monkeypatch.setattr(f"{API}.get_int_setting", lambda key, default: default)
    monkeypatch.setattr(
        f"{API}.build_discography_view",
        lambda mbid, *, artist_name: _view(
            [_group(1), _group(2, in_library=True, local_album_id=9)]
        ),
    )
    return calls


def test_create_batch_enqueues_discography_task(test_app, create_stubs, create_body):
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 200
    assert resp.json() == {"batch_id": BATCH_ID, "task_id": "task-new"}
    (task,) = create_stubs["task"]
    assert task["type"] == "soulseek_discography"
    assert task["params"] == {"batch_id": BATCH_ID}
    assert task["dedup_key"] == f"soulseek_discography:{BATCH_ID}"
    assert create_stubs["attach"][0]["task_id"] == "task-new"


def test_create_batch_attaches_task_in_same_transaction(
    test_app, create_stubs, create_body, fake_tx
):
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 200
    assert create_stubs["batch"][0]["session"] is fake_tx
    assert create_stubs["task"][0]["session"] is fake_tx
    assert create_stubs["attach"][0]["session"] is fake_tx
    assert fake_tx.committed and not fake_tx.rolled_back


def test_create_batch_rolls_back_when_the_task_cannot_be_created(
    test_app, create_stubs, create_body, fake_tx, monkeypatch
):
    def _boom(*args, **kwargs):
        raise RuntimeError("queue down")

    monkeypatch.setattr(f"{REPO}.create_task_dedup", _boom)
    client_error = None
    try:
        test_app.post("/api/acquisition/discography", json=create_body)
    except RuntimeError as exc:
        client_error = exc

    assert client_error is not None
    assert fake_tx.rolled_back and not fake_tx.committed
    assert create_stubs["attach"] == []


def test_create_batch_rejects_more_albums_than_setting(
    test_app, create_stubs, create_body, monkeypatch
):
    monkeypatch.setattr(f"{API}.get_int_setting", lambda key, default: default)
    create_body["items"] = [
        {"release_group_mbid": f"rg-{n}", "upgrade": False} for n in range(51)
    ]
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 422
    assert create_stubs["batch"] == []


def test_create_batch_rejects_zero_albums(test_app, create_stubs, create_body):
    create_body["items"] = []
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 422
    assert create_stubs["batch"] == []


def test_create_batch_rejects_albums_missing_from_musicbrainz(
    test_app, create_stubs, create_body
):
    create_body["items"] = [{"release_group_mbid": "rg-404", "upgrade": False}]
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 422
    assert create_stubs["batch"] == []


def test_create_batch_returns_503_when_musicbrainz_unavailable(
    test_app, create_stubs, create_body, monkeypatch
):
    def _boom(mbid, *, artist_name):
        raise MusicBrainzUnavailable("down")

    monkeypatch.setattr(f"{API}.build_discography_view", _boom)
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 503
    assert create_stubs["batch"] == []


def test_create_batch_returns_409_for_active_batch_of_same_artist(
    test_app, create_stubs, create_body, monkeypatch
):
    from crate.db.repositories.soulseek_discography import ActiveDiscographyBatchExists

    def _exists(**kwargs):
        raise ActiveDiscographyBatchExists("existing-batch")

    monkeypatch.setattr(f"{REPO}.create_discography_batch", _exists)
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 409
    assert resp.json()["batch_id"] == "existing-batch"
    assert create_stubs["task"] == []


def test_create_batch_rejects_owned_album_without_upgrade(
    test_app, create_stubs, create_body
):
    create_body["items"] = [
        {"release_group_mbid": "rg-1", "upgrade": False},
        {"release_group_mbid": "rg-2", "upgrade": False},
    ]
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "Albums already in the library can only be added with Search better quality."
    )
    assert create_stubs["batch"] == []
    assert create_stubs["task"] == []


def test_create_batch_ignores_client_titles(test_app, create_stubs, create_body):
    create_body["items"][0]["title"] = "Client supplied title"
    resp = test_app.post("/api/acquisition/discography", json=create_body)

    assert resp.status_code == 200
    items = create_stubs["batch"][0]["items"]
    assert [item["title"] for item in items] == ["MB Title 1", "MB Title 2"]
    assert items[1]["local_album_id"] == 9
    assert items[1]["upgrade"] is True
    assert create_stubs["batch"][0]["library_artist_id"] == 7
    assert create_stubs["batch"][0]["created_by"] == 1


def test_list_and_get_batches(test_app, monkeypatch):
    monkeypatch.setattr(
        f"{API}.list_discography_batches",
        lambda *, limit=20: [{**_batch(), "counts": {"found": 2}}],
    )
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch() if batch_id == BATCH_ID else None,
    )

    listed = test_app.get("/api/acquisition/discography?limit=5")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["counts"] == {"found": 2}
    assert test_app.get("/api/acquisition/discography?limit=101").status_code == 422
    assert test_app.get(f"/api/acquisition/discography/{BATCH_ID}").status_code == 200
    assert (
        test_app.get(
            "/api/acquisition/discography/33333333-3333-3333-3333-333333333333"
        ).status_code
        == 404
    )
    assert test_app.get("/api/acquisition/discography/not-a-uuid").status_code == 404


def test_get_batch_omits_candidate_files(test_app, monkeypatch):
    candidate = {
        "username": "peer-a",
        "folder": "Music\\Artist\\Album",
        "files": [{"filename": "01.flac", "size": 1}],
        "audio_count": 1,
        "expected_track_count": 1,
        "quality": "FLAC 16/44",
        "quality_rank": 2,
        "track_match": "exact",
        "name_match": "exact",
        "free_slot": True,
        "speed": 10,
    }
    item = {
        "id": 1,
        "batch_id": BATCH_ID,
        "position": 0,
        "release_group_mbid": "rg-1",
        "title": "Album",
        "status": "found",
        "candidates": [candidate],
    }
    stored = _batch(items=[item])
    monkeypatch.setattr(f"{API}.get_discography_batch", lambda batch_id: stored)

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}")

    assert resp.status_code == 200
    (sent,) = resp.json()["items"][0]["candidates"]
    assert "files" not in sent
    assert sent == {
        **{key: value for key, value in candidate.items() if key != "files"},
        "cannot_complete": False,
    }
    # The stored candidate keeps its files: the download worker needs them.
    assert stored["items"][0]["candidates"][0]["files"] == candidate["files"]


def test_get_batch_exposes_the_download_status_of_an_item(test_app, monkeypatch):
    status = {
        "phase": "trying",
        "attempt": 2,
        "attempts": 4,
        "username": "peer-b",
        "previous_reason": "stalled",
        "last_resort": False,
    }
    item = {
        "id": 1,
        "batch_id": BATCH_ID,
        "position": 0,
        "release_group_mbid": "rg-1",
        "title": "Album",
        "status": "downloading",
        "candidates": [],
        "result": {"download_status": status},
    }
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("downloading", items=[item]),
    )
    monkeypatch.setattr("crate.soulseek.fetch_downloads", lambda **_kw: [])

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}")

    assert resp.status_code == 200
    assert resp.json()["items"][0]["result"] == {"download_status": status}


_PEER_FILES = [
    {"filename": "@@peer-b\\Album\\01.flac", "size": 1000},
    {"filename": "@@peer-b\\Album\\02.flac", "size": 3000},
]


def _live_item(item_id: int = 1, **overrides) -> dict:
    return {
        "id": item_id,
        "batch_id": BATCH_ID,
        "position": item_id,
        "release_group_mbid": f"rg-{item_id}",
        "title": f"Album {item_id}",
        "status": "downloading",
        "candidates": [],
        "result": {
            "download_status": {
                "phase": "trying",
                "attempt": 2,
                "attempts": 3,
                "username": "peer-b",
                "previous_reason": "stalled",
                "last_resort": False,
                "folder": "@@peer-b\\Album",
                "quality": "FLAC 16/44",
                "files": _PEER_FILES,
                "abandoned": [
                    {"attempt": 1, "username": "peer-a", "reason": "stalled"}
                ],
            }
        },
        **overrides,
    }


_SLSKD_ROWS = [
    {
        "username": "peer-b",
        "fullPath": "@@peer-b\\Album\\01.flac",
        "size": 1000,
        "bytesTransferred": 1000,
        "state": "Completed, Succeeded",
        "averageSpeed": 0,
    },
    {
        "username": "peer-b",
        "fullPath": "@@peer-b\\Album\\02.flac",
        "size": 3000,
        "bytesTransferred": 1500,
        "state": "InProgress",
        "averageSpeed": 64_000,
    },
]


@pytest.fixture
def slskd_calls(monkeypatch):
    calls: list[float] = []
    rows = {"value": _SLSKD_ROWS}

    def fetch(*, timeout):
        calls.append(timeout)
        return rows["value"]

    monkeypatch.setattr("crate.soulseek.fetch_downloads", fetch)
    return {"calls": calls, "rows": rows}


def test_get_batch_adds_live_progress_from_one_slskd_call(
    test_app, monkeypatch, slskd_calls
):
    done = {**_live_item(3), "status": "completed", "result": {"moved": 2}}
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch(
            "downloading", items=[_live_item(1), _live_item(2), done]
        ),
    )

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}")

    assert resp.status_code == 200
    body = resp.json()
    assert len(slskd_calls["calls"]) == 1
    assert body["slskd_available"] is True
    assert body["items"][0]["progress"] == {
        "files_done": 1,
        "files_failed": 0,
        "files_total": 2,
        "bytes_done": 2500,
        "bytes_total": 4000,
        "speed": 64_000,
        "attempt": 2,
        "attempts": 3,
    }
    assert body["items"][2]["progress"] is None
    # The peer's file list stays out of the polled payload.
    status = body["items"][0]["result"]["download_status"]
    assert "files" not in status
    assert status["abandoned"] == [
        {"attempt": 1, "username": "peer-a", "reason": "stalled"}
    ]


def test_get_batch_without_live_items_does_not_call_slskd(
    test_app, monkeypatch, slskd_calls
):
    monkeypatch.setattr(
        f"{API}.get_discography_batch", lambda batch_id: _batch("review")
    )

    body = test_app.get(f"/api/acquisition/discography/{BATCH_ID}").json()

    assert slskd_calls["calls"] == []
    assert body["slskd_available"] is None


def test_get_batch_degrades_when_slskd_is_down(test_app, monkeypatch, slskd_calls):
    slskd_calls["rows"]["value"] = None
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("downloading", items=[_live_item(1)]),
    )

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}")

    assert resp.status_code == 200
    assert resp.json()["slskd_available"] is False
    assert resp.json()["items"][0]["progress"] is None
    assert resp.json()["items"][0]["status"] == "downloading"


def test_slskd_payload_with_null_files_does_not_break_the_batch_get(
    test_app, monkeypatch
):
    null_files = [
        {
            "username": "peer-b",
            "directories": [{"directory": "@@peer-b\\Album", "files": None}],
        }
    ]
    monkeypatch.setattr(
        "crate.soulseek._get", lambda endpoint, params=None, **_kw: null_files
    )
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("downloading", items=[_live_item(1)]),
    )

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}")
    detail = test_app.get(f"/api/acquisition/discography/{BATCH_ID}/items/1/transfers")

    assert resp.status_code == 200
    assert resp.json()["slskd_available"] is False
    assert resp.json()["items"][0]["progress"] is None
    assert resp.json()["items"][0]["status"] == "downloading"
    assert detail.status_code == 200
    assert detail.json()["slskd_available"] is False


def test_item_transfers_lists_the_files_of_the_current_peer(
    test_app, monkeypatch, slskd_calls
):
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("downloading", items=[_live_item(1), _live_item(2)]),
    )

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}/items/2/transfers")

    assert resp.status_code == 200
    body = resp.json()
    assert len(slskd_calls["calls"]) == 1
    assert body["item_id"] == 2
    assert body["live"] is True
    assert body["slskd_available"] is True
    assert body["username"] == "peer-b"
    assert body["quality"] == "FLAC 16/44"
    assert [(f["filename"], f["state"], f["percent"]) for f in body["files"]] == [
        ("01.flac", "completed", 100.0),
        ("02.flac", "downloading", 50.0),
    ]
    assert body["abandoned"][0]["reason"] == "stalled"
    assert body["progress"]["files_done"] == 1


def test_item_transfers_of_a_finished_item_skips_slskd(
    test_app, monkeypatch, slskd_calls
):
    item = {**_live_item(1), "status": "failed", "result": None, "error": "gone"}
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("done", items=[item]),
    )

    body = test_app.get(
        f"/api/acquisition/discography/{BATCH_ID}/items/1/transfers"
    ).json()

    assert slskd_calls["calls"] == []
    assert body["live"] is False
    assert body["item_status"] == "failed"
    assert body["files"] == []


def test_item_transfers_when_slskd_is_down(test_app, monkeypatch, slskd_calls):
    slskd_calls["rows"]["value"] = None
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("downloading", items=[_live_item(1)]),
    )

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}/items/1/transfers")

    assert resp.status_code == 200
    assert resp.json()["slskd_available"] is False
    assert resp.json()["files"] == []


def test_get_batch_keeps_the_peer_history_of_a_finished_album(
    test_app, monkeypatch, slskd_calls
):
    history = [
        {"attempt": 1, "username": "peer-a", "reason": "stalled"},
        {"attempt": 2, "username": "peer-b", "reason": "impossible"},
    ]
    failed = {
        **_live_item(1),
        "status": "failed",
        "error": "incomplete: 7/10",
        "result": {"set_aside": "/dl/_discography_failed/b/1", "abandoned": history},
    }
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("done", items=[failed]),
    )

    body = test_app.get(f"/api/acquisition/discography/{BATCH_ID}").json()

    assert slskd_calls["calls"] == []
    assert body["items"][0]["result"]["abandoned"] == history
    assert body["items"][0]["progress"] is None

    detail = test_app.get(
        f"/api/acquisition/discography/{BATCH_ID}/items/1/transfers"
    ).json()
    assert detail["live"] is False
    assert detail["abandoned"] == history


def test_get_batch_strips_peer_files_from_a_live_status_only(
    test_app, monkeypatch, slskd_calls
):
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda batch_id: _batch("downloading", items=[_live_item(1)]),
    )

    item = test_app.get(f"/api/acquisition/discography/{BATCH_ID}").json()["items"][0]

    assert "files" not in item["result"]["download_status"]
    assert item["result"]["download_status"]["abandoned"][0]["username"] == "peer-a"


@pytest.mark.parametrize(
    ("batch_id", "item_id", "found"),
    [
        ("not-a-uuid", 1, True),
        (BATCH_ID, 1, False),
        (BATCH_ID, 99, True),
    ],
)
def test_item_transfers_404s(test_app, monkeypatch, batch_id, item_id, found):
    monkeypatch.setattr(
        f"{API}.get_discography_batch",
        lambda _id: _batch("downloading", items=[_live_item(1)]) if found else None,
    )

    resp = test_app.get(
        f"/api/acquisition/discography/{batch_id}/items/{item_id}/transfers"
    )

    assert resp.status_code == 404


@pytest.fixture
def batch_state(monkeypatch):
    state = {"status": "review"}
    monkeypatch.setattr(
        f"{API}.get_discography_batch", lambda batch_id: _batch(state["status"])
    )
    return state


def test_download_requires_batch_in_review(test_app, batch_state, create_stubs):
    batch_state["status"] = "downloading"
    resp = test_app.post(
        f"/api/acquisition/discography/{BATCH_ID}/download",
        json={"selections": [{"item_id": 1, "candidate_index": 0}]},
    )
    assert resp.status_code == 409
    assert create_stubs["task"] == []


@pytest.fixture
def review_lock(monkeypatch):
    """Patch the batch row lock and the dedup-key release used by start-download."""
    released = []

    class _Row:
        status = "review"
        task_id = "review-driver"

    monkeypatch.setattr(f"{REPO}._lock_batch", lambda session, batch_id: _Row())
    monkeypatch.setattr(
        f"{REPO}.release_task_dedup_key",
        lambda task_id, *, session=None: released.append((task_id, session)),
    )
    return released


def test_download_attaches_new_task_to_batch(
    test_app, batch_state, create_stubs, fake_tx, review_lock, monkeypatch
):
    queued = {}

    def _queue(batch_id, selections, *, session=None):
        queued.update(batch_id=batch_id, selections=selections, session=session)
        return len(selections)

    monkeypatch.setattr(f"{REPO}.queue_discography_downloads", _queue)
    resp = test_app.post(
        f"/api/acquisition/discography/{BATCH_ID}/download",
        json={"selections": [{"item_id": 4, "candidate_index": 1}]},
    )

    assert resp.status_code == 200
    assert resp.json()["task_id"] == "task-new"
    assert queued["selections"] == [(4, 1)]
    assert queued["session"] is fake_tx
    assert review_lock == [("review-driver", fake_tx)]
    assert create_stubs["task"][0]["type"] == "soulseek_discography"
    assert create_stubs["task"][0]["session"] is fake_tx
    assert create_stubs["attach"] == [
        {"batch_id": BATCH_ID, "task_id": "task-new", "session": fake_tx}
    ]


def test_download_never_attaches_a_deduplicated_task(
    test_app, batch_state, create_stubs, fake_tx, review_lock, monkeypatch
):
    monkeypatch.setattr(f"{REPO}.queue_discography_downloads", lambda *a, **k: 1)
    monkeypatch.setattr(f"{REPO}.create_task_dedup", lambda *a, **k: None)
    monkeypatch.setattr(
        f"{REPO}.find_active_task_by_type_params", lambda *a, **k: "live-task"
    )
    resp = test_app.post(
        f"/api/acquisition/discography/{BATCH_ID}/download",
        json={"selections": [{"item_id": 4, "candidate_index": 0}]},
    )

    assert resp.status_code == 409
    assert create_stubs["attach"] == []
    assert fake_tx.rolled_back and not fake_tx.committed


def test_download_rejects_empty_selections(test_app, batch_state):
    resp = test_app.post(
        f"/api/acquisition/discography/{BATCH_ID}/download", json={"selections": []}
    )
    assert resp.status_code == 422


def test_download_returns_422_for_invalid_selection(
    test_app, batch_state, create_stubs, review_lock, monkeypatch
):
    def _queue(batch_id, selections, *, session=None):
        raise ValueError("item 4 has no candidate 9")

    monkeypatch.setattr(f"{REPO}.queue_discography_downloads", _queue)
    resp = test_app.post(
        f"/api/acquisition/discography/{BATCH_ID}/download",
        json={"selections": [{"item_id": 4, "candidate_index": 9}]},
    )
    assert resp.status_code == 422
    assert create_stubs["attach"] == []


@pytest.fixture
def locked_status(monkeypatch):
    """Patch the batch row lock used by resume."""
    state = {"status": "downloading"}

    class _Row:
        task_id = "old-task"

        @property
        def status(self):
            return state["status"]

    monkeypatch.setattr(f"{REPO}._lock_batch", lambda session, batch_id: _Row())
    return state


def test_resume_requeues_driver_task(
    test_app, batch_state, create_stubs, fake_tx, locked_status
):
    resp = test_app.post(f"/api/acquisition/discography/{BATCH_ID}/resume")

    assert resp.status_code == 200
    assert resp.json()["task_id"] == "task-new"
    assert create_stubs["task"][0]["type"] == "soulseek_discography"
    assert create_stubs["task"][0]["dedup_key"] == f"soulseek_discography:{BATCH_ID}"
    assert create_stubs["attach"] == [
        {"batch_id": BATCH_ID, "task_id": "task-new", "session": fake_tx}
    ]

    locked_status["status"] = "done"
    create_stubs["task"].clear()
    done = test_app.post(f"/api/acquisition/discography/{BATCH_ID}/resume")
    assert done.status_code == 409
    assert create_stubs["task"] == []


def test_resume_returns_live_task_id_when_deduplicated(
    test_app, batch_state, create_stubs, locked_status, monkeypatch
):
    monkeypatch.setattr(f"{REPO}.create_task_dedup", lambda *a, **k: None)
    monkeypatch.setattr(
        f"{REPO}.find_active_task_by_type_params",
        lambda task_type, params=None, *, dedup_key="", session=None: "live-task",
    )
    resp = test_app.post(f"/api/acquisition/discography/{BATCH_ID}/resume")

    assert resp.status_code == 200
    assert resp.json()["task_id"] == "live-task"
    assert resp.json()["deduplicated"] is True
    assert create_stubs["attach"][0]["task_id"] == "live-task"


def test_cancel_route_returns_the_cancelled_batch(test_app, monkeypatch):
    state = {"status": "downloading"}
    monkeypatch.setattr(
        f"{API}.get_discography_batch", lambda batch_id: _batch(state["status"])
    )

    def _cancel(batch_id, *, actor_user_id=None):
        state["status"] = "cancelled"
        return {"released": 0, "skipped": 0}

    monkeypatch.setattr(f"{API}.cancel_discography_batch", _cancel)
    resp = test_app.post(f"/api/acquisition/discography/{BATCH_ID}/cancel")

    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"


def test_cancel_route_returns_409_for_finished_batch(test_app, monkeypatch):
    from crate.db.repositories.soulseek_discography import DiscographyBatchConflict

    monkeypatch.setattr(f"{API}.get_discography_batch", lambda batch_id: _batch("done"))

    def _cancel(batch_id, *, actor_user_id=None):
        raise DiscographyBatchConflict("done")

    monkeypatch.setattr(f"{API}.cancel_discography_batch", _cancel)
    assert (
        test_app.post(f"/api/acquisition/discography/{BATCH_ID}/cancel").status_code
        == 409
    )


def test_discography_routes_require_acquisition_capability(test_app, monkeypatch):
    async def _resolve(self, request):
        return {"id": 9, "role": "user", "username": "fan", "email": "fan@x"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", _resolve)
    base = "/api/acquisition"
    checks = [
        ("get", f"{base}/musicbrainz/artists?q=ab", None),
        ("get", f"{base}/musicbrainz/artists/{ARTIST_MBID}/discography", None),
        ("put", f"{base}/discography/artists/5/mbid", {"mbid": ARTIST_MBID}),
        (
            "post",
            f"{base}/discography",
            {
                "artist_mbid": ARTIST_MBID,
                "artist_name": "A",
                "items": [{"release_group_mbid": "rg-1"}],
            },
        ),
        ("get", f"{base}/discography", None),
        ("get", f"{base}/discography/{BATCH_ID}", None),
        ("get", f"{base}/discography/{BATCH_ID}/items/1/transfers", None),
        (
            "post",
            f"{base}/discography/{BATCH_ID}/download",
            {"selections": [{"item_id": 1, "candidate_index": 0}]},
        ),
        ("post", f"{base}/discography/{BATCH_ID}/resume", None),
        ("post", f"{base}/discography/{BATCH_ID}/cancel", None),
    ]
    for method, url, body in checks:
        kwargs = {"json": body} if body is not None else {}
        resp = getattr(test_app, method)(url, **kwargs)
        assert resp.status_code == 403, (method, url)


@pytest.mark.parametrize(
    ("stored_flag", "audio_count", "expected_track_count", "sent_flag"),
    [
        (None, 9, 10, True),  # candidate saved before the flag existed
        (None, 10, 10, False),
        (None, 10, 0, False),
        (False, 9, 10, False),  # a stored flag is sent as is
    ],
)
def test_get_batch_reports_candidates_that_cannot_complete(
    test_app, monkeypatch, stored_flag, audio_count, expected_track_count, sent_flag
):
    candidate = {
        "username": "peer-a",
        "audio_count": audio_count,
        "expected_track_count": expected_track_count,
    }
    if stored_flag is not None:
        candidate["cannot_complete"] = stored_flag
    item = {
        "id": 1,
        "batch_id": BATCH_ID,
        "position": 0,
        "release_group_mbid": "rg-1",
        "title": "Album",
        "status": "doubtful",
        "candidates": [candidate],
    }
    monkeypatch.setattr(
        f"{API}.get_discography_batch", lambda batch_id: _batch(items=[item])
    )

    resp = test_app.get(f"/api/acquisition/discography/{BATCH_ID}")

    assert resp.status_code == 200
    assert resp.json()["items"][0]["candidates"][0]["cannot_complete"] is sent_flag
