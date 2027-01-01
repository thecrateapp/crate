"""Data layer of Soulseek discography batches (PostgreSQL)."""

import json

import pytest
from sqlalchemy import text

from crate.db.tx import read_scope, transaction_scope
from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

ARTIST_MBID = "11111111-1111-1111-1111-111111111111"


@pytest.fixture(autouse=True)
def no_dispatch(monkeypatch):
    dispatched: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "crate.db.repositories.tasks_mutations.dispatch_task",
        lambda task_type, task_id: dispatched.append((task_type, task_id)),
    )
    return dispatched


def _items(count: int = 3) -> list[dict]:
    return [
        {
            "release_group_mbid": f"rg-{index}",
            "title": f"Album {index}",
            "primary_type": "Album",
            "secondary_types": [],
            "first_release_date": f"199{index}-01-01",
            "local_album_id": None,
            "upgrade": False,
        }
        for index in range(count)
    ]


def _create(
    pg_db, *, mbid: str = ARTIST_MBID, count: int = 3, task_id: str | None = None
):
    from crate.db.repositories.soulseek_discography import (
        attach_discography_batch_task,
        create_discography_batch,
    )

    batch_id = create_discography_batch(
        artist_name="Artist",
        artist_mbid=mbid,
        library_artist_id=None,
        created_by=None,
        items=_items(count),
    )
    if task_id:
        attach_discography_batch_task(batch_id, task_id)
    return batch_id


def _insert_task(
    task_id: str,
    status: str,
    *,
    task_type: str = "soulseek_download",
    params: dict | None = None,
):
    with transaction_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO tasks (id, type, status, params_json, created_at, updated_at)
                VALUES (:id, :type, :status, CAST(:params AS jsonb), now(), now())
                """
            ),
            {
                "id": task_id,
                "type": task_type,
                "status": status,
                "params": json.dumps(params or {}),
            },
        )


def _set_batch(batch_id: str, **fields) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in fields)
    with transaction_scope() as session:
        session.execute(
            text(
                f"UPDATE soulseek_discography_batches SET {assignments} WHERE id = :id"
            ),
            {"id": batch_id, **fields},
        )


def _set_item(item_id: int, **fields) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in fields)
    with transaction_scope() as session:
        session.execute(
            text(f"UPDATE soulseek_discography_items SET {assignments} WHERE id = :id"),
            {"id": item_id, **fields},
        )


def _item_ids(batch_id: str) -> list[int]:
    from crate.db.queries.soulseek_discography import get_discography_batch

    return [item["id"] for item in get_discography_batch(batch_id)["items"]]


def _statuses(batch_id: str) -> list[str]:
    from crate.db.queries.soulseek_discography import get_discography_batch

    return [item["status"] for item in get_discography_batch(batch_id)["items"]]


def test_create_batch_persists_items_in_order(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db)

    batch = get_discography_batch(batch_id)
    assert batch["status"] == "searching"
    assert batch["artist_mbid"] == ARTIST_MBID
    assert [item["position"] for item in batch["items"]] == [0, 1, 2]
    assert [item["status"] for item in batch["items"]] == ["pending"] * 3
    assert [item["title"] for item in batch["items"]] == [
        "Album 0",
        "Album 1",
        "Album 2",
    ]
    assert get_discography_batch("00000000-0000-0000-0000-000000000000") is None


def test_create_batch_rejects_second_active_batch_for_same_mbid(pg_db):
    from crate.db.repositories.soulseek_discography import (
        ActiveDiscographyBatchExists,
    )

    first = _create(pg_db, task_id="task-alive")
    _insert_task("task-alive", "running", task_type="soulseek_discography")

    with pytest.raises(ActiveDiscographyBatchExists) as raised:
        _create(pg_db)
    assert raised.value.batch_id == first

    _set_batch(first, status="done")
    second = _create(pg_db)
    assert second != first


def test_create_batch_rejects_batch_in_review(pg_db):
    from crate.db.repositories.soulseek_discography import ActiveDiscographyBatchExists

    first = _create(pg_db)
    _set_batch(first, status="review")

    with pytest.raises(ActiveDiscographyBatchExists) as raised:
        _create(pg_db)
    assert raised.value.batch_id == first


def test_create_batch_supersedes_batch_whose_task_died(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import ActiveDiscographyBatchExists

    first = _create(pg_db, task_id="task-dead")
    _insert_task("task-dead", "failed", task_type="soulseek_discography")

    second = _create(pg_db)

    assert second != first
    assert get_discography_batch(first)["status"] == "interrupted"
    assert get_discography_batch(second)["status"] == "searching"

    _insert_task("task-pending", "pending", task_type="soulseek_discography")
    from crate.db.repositories.soulseek_discography import attach_discography_batch_task

    attach_discography_batch_task(second, "task-pending")
    with pytest.raises(ActiveDiscographyBatchExists) as raised:
        _create(pg_db)
    assert raised.value.batch_id == second
    assert get_discography_batch(second)["status"] == "searching"


def test_create_batch_supersedes_batch_without_task_row(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch

    first = _create(pg_db)  # no task attached
    _create(pg_db)
    assert get_discography_batch(first)["status"] == "interrupted"


def test_attach_batch_task_points_to_the_latest_task(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import attach_discography_batch_task

    batch_id = _create(pg_db, task_id="task-1")
    attach_discography_batch_task(batch_id, "task-2")
    assert get_discography_batch(batch_id)["task_id"] == "task-2"


def _prepare_review(batch_id: str) -> list[int]:
    from crate.db.jobs.soulseek_discography import update_discography_item

    ids = _item_ids(batch_id)
    candidate = {"username": "peer", "folder": "x"}
    update_discography_item(ids[0], status="found", candidates=[candidate, candidate])
    update_discography_item(ids[1], status="doubtful", candidates=[candidate])
    update_discography_item(ids[2], status="not_found")
    _set_batch(batch_id, status="review")
    return ids


def test_queue_downloads_skips_unselected_and_moves_batch_to_downloading(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import queue_discography_downloads

    batch_id = _create(pg_db)
    ids = _prepare_review(batch_id)

    queued = queue_discography_downloads(batch_id, [(ids[0], 1)])

    assert queued == 1
    batch = get_discography_batch(batch_id)
    assert batch["status"] == "downloading"
    assert [item["status"] for item in batch["items"]] == [
        "queued",
        "skipped",
        "skipped",
    ]
    assert batch["items"][0]["selected_candidate"] == 1


def test_queue_downloads_rejects_batch_not_in_review(pg_db):
    from crate.db.repositories.soulseek_discography import queue_discography_downloads

    batch_id = _create(pg_db)
    with pytest.raises(ValueError):
        queue_discography_downloads(batch_id, [])


def test_queue_downloads_rejects_unknown_candidate_index(pg_db):
    from crate.db.repositories.soulseek_discography import queue_discography_downloads

    batch_id = _create(pg_db)
    ids = _prepare_review(batch_id)

    with pytest.raises(ValueError):
        queue_discography_downloads(batch_id, [(ids[1], 5)])
    with pytest.raises(ValueError):
        queue_discography_downloads(batch_id, [(ids[2], 0)])
    assert _statuses(batch_id) == ["found", "doubtful", "not_found"]


def test_list_batches_counts_items_by_status(pg_db):
    from crate.db.queries.soulseek_discography import list_discography_batches

    batch_id = _create(pg_db)
    _prepare_review(batch_id)

    summaries = list_discography_batches()

    assert len(summaries) == 1
    assert summaries[0]["id"] == batch_id
    assert summaries[0]["counts"] == {"found": 1, "doubtful": 1, "not_found": 1}


def test_update_item_rejects_unknown_field(pg_db):
    from crate.db.jobs.soulseek_discography import update_discography_item

    batch_id = _create(pg_db)
    with pytest.raises(ValueError):
        update_discography_item(_item_ids(batch_id)[0], batch_id="x")


def test_update_item_writes_json_fields(pg_db):
    from crate.db.jobs.soulseek_discography import update_discography_item
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db)
    item_id = _item_ids(batch_id)[0]
    update_discography_item(
        item_id,
        status="found",
        edition_track_counts=[10, 12],
        candidates=[{"username": "peer"}],
        search_query_index=2,
    )
    item = get_discography_batch(batch_id)["items"][0]
    assert item["status"] == "found"
    assert item["edition_track_counts"] == [10, 12]
    assert item["candidates"] == [{"username": "peer"}]
    assert item["search_query_index"] == 2


def test_get_next_search_item_prefers_the_searching_one(pg_db):
    from crate.db.jobs.soulseek_discography import (
        get_next_search_item,
        update_discography_item,
    )

    batch_id = _create(pg_db)
    ids = _item_ids(batch_id)
    assert get_next_search_item(batch_id)["id"] == ids[0]
    update_discography_item(ids[1], status="searching")
    assert get_next_search_item(batch_id)["id"] == ids[1]
    for item_id in ids:
        update_discography_item(item_id, status="found")
    assert get_next_search_item(batch_id) is None


def test_set_batch_state_keeps_next_search_at_unless_given(pg_db):
    from datetime import datetime, timezone

    from crate.db.jobs.soulseek_discography import set_discography_batch_state
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db)
    when = datetime(2030, 1, 1, tzinfo=timezone.utc)
    set_discography_batch_state(batch_id, next_search_at=when)
    set_discography_batch_state(batch_id, status="review")
    batch = get_discography_batch(batch_id)
    assert batch["status"] == "review"
    assert batch["next_search_at"] == when
    set_discography_batch_state(batch_id, next_search_at=None, error="boom")
    batch = get_discography_batch(batch_id)
    assert batch["next_search_at"] is None
    assert batch["error"] == "boom"
    assert batch["status"] == "review"


def test_count_active_manual_download_tasks_ignores_batch_tasks(pg_db):
    from crate.db.queries.soulseek_discography import count_active_manual_download_tasks

    _insert_task("manual", "pending")
    _insert_task("batch", "pending", params={"discography_item_id": 7})
    _insert_task("finished", "completed")
    _insert_task("other", "pending", task_type="scan")

    assert count_active_manual_download_tasks(["soulseek_download"]) == 1
    assert count_active_manual_download_tasks({"soulseek_download", "scan"}) == 2
    assert count_active_manual_download_tasks([]) == 0


def test_reconcile_marks_items_failed_when_task_ended_without_result(pg_db):
    from crate.db.jobs.soulseek_discography import (
        reconcile_discography_downloads,
        update_discography_item,
    )
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db, count=2)
    ids = _item_ids(batch_id)
    _insert_task("dead", "failed")
    _insert_task("alive", "running")
    update_discography_item(ids[0], status="downloading", download_task_id="dead")
    update_discography_item(ids[1], status="downloading", download_task_id="alive")

    assert reconcile_discography_downloads(batch_id) == 1

    items = get_discography_batch(batch_id)["items"]
    assert items[0]["status"] == "failed"
    assert items[0]["error"] == "download task ended without a result"
    assert items[1]["status"] == "downloading"
    assert reconcile_discography_downloads(batch_id) == 0


def test_reconcile_treats_a_missing_task_row_as_ended(pg_db):
    from crate.db.jobs.soulseek_discography import (
        reconcile_discography_downloads,
        update_discography_item,
    )

    batch_id = _create(pg_db, count=1)
    update_discography_item(
        _item_ids(batch_id)[0], status="downloading", download_task_id="gone"
    )
    assert reconcile_discography_downloads(batch_id) == 1
    assert _statuses(batch_id) == ["failed"]


def test_reconcile_requeues_downloading_items_without_a_task_after_300_seconds(pg_db):
    from crate.db.jobs.soulseek_discography import (
        reconcile_discography_downloads,
        update_discography_item,
    )

    # A live driver: reads of a batch with a dead one report these items failed.
    batch_id = _create(pg_db, count=2, task_id="driver-running")
    _insert_task("driver-running", "running", task_type="soulseek_discography")
    ids = _item_ids(batch_id)
    update_discography_item(ids[0], status="downloading")
    update_discography_item(ids[1], status="downloading")
    _set_item(ids[0], updated_at="2000-01-01T00:00:00+00:00")

    assert reconcile_discography_downloads(batch_id) == 1
    assert _statuses(batch_id) == ["queued", "downloading"]


def test_finish_item_records_result_or_error(pg_db):
    from crate.db.jobs.soulseek_discography import finish_discography_item
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db, count=2)
    ids = _item_ids(batch_id)
    finish_discography_item(ids[0], status="completed", result={"tracks": 10})
    finish_discography_item(ids[1], status="failed", error="incomplete")

    items = get_discography_batch(batch_id)["items"]
    assert (items[0]["status"], items[0]["result"]) == ("completed", {"tracks": 10})
    assert (items[1]["status"], items[1]["error"]) == ("failed", "incomplete")


def _attach_live_driver(batch_id: str, task_id: str) -> None:
    from crate.db.repositories.soulseek_discography import attach_discography_batch_task

    _insert_task(task_id, "running", task_type="soulseek_discography")
    attach_discography_batch_task(batch_id, task_id)


def _queued_batch(
    pg_db, mbid: str, *, downloading: int = 0, queued: int = 2
) -> tuple[str, list[int]]:
    from crate.db.jobs.soulseek_discography import update_discography_item

    batch_id = _create(pg_db, mbid=mbid, count=downloading + queued)
    ids = _item_ids(batch_id)
    for index, item_id in enumerate(ids):
        update_discography_item(
            item_id,
            status="downloading" if index < downloading else "queued",
            selected_candidate=0,
            **(
                {"download_task_id": f"t-{mbid[-3:]}-{index}"}
                if index < downloading
                else {}
            ),
        )
    for index in range(downloading):
        _insert_task(f"t-{mbid[-3:]}-{index}", "running")
    _set_batch(batch_id, status="downloading")
    _attach_live_driver(batch_id, f"driver-{mbid[-3:]}")
    return batch_id, ids


def _params(batch: dict, item: dict) -> tuple[dict, str]:
    return (
        {"discography_item_id": item["id"], "batch_id": batch["id"]},
        f"soulseek-discography-item:{item['id']}",
    )


def test_claim_respects_global_quota_across_batches(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    _queued_batch(
        pg_db, "22222222-2222-2222-2222-222222222222", downloading=1, queued=1
    )
    other, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    assert (
        claim_and_enqueue_discography_download(
            other, quota=1, build_task_params=_params
        )
        is None
    )
    assert _statuses(other) == ["queued", "queued"]


def test_claim_takes_turns_between_batches(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    first, _ = _queued_batch(pg_db, "22222222-2222-2222-2222-222222222222")
    second, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    assert claim_and_enqueue_discography_download(
        first, quota=2, build_task_params=_params
    )
    assert (
        claim_and_enqueue_discography_download(
            first, quota=3, build_task_params=_params
        )
        is None
    )
    assert claim_and_enqueue_discography_download(
        second, quota=3, build_task_params=_params
    )
    assert claim_and_enqueue_discography_download(
        first, quota=3, build_task_params=_params
    )


def test_claim_ignores_turn_of_batch_without_queued_items(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    first, _ = _queued_batch(pg_db, "22222222-2222-2222-2222-222222222222", queued=1)
    second, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    assert claim_and_enqueue_discography_download(
        first, quota=5, build_task_params=_params
    )
    assert claim_and_enqueue_discography_download(
        second, quota=5, build_task_params=_params
    )
    assert claim_and_enqueue_discography_download(
        second, quota=5, build_task_params=_params
    )


def test_claim_returns_none_when_batch_has_nothing_queued(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    batch_id = _create(pg_db, count=1)
    _set_batch(batch_id, status="downloading")
    assert (
        claim_and_enqueue_discography_download(
            batch_id, quota=3, build_task_params=_params
        )
        is None
    )


def test_claim_creates_soulseek_download_task_with_item_params(pg_db, no_dispatch):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id, ids = _queued_batch(pg_db, ARTIST_MBID, queued=2)

    item = claim_and_enqueue_discography_download(
        batch_id, quota=2, build_task_params=_params
    )

    assert item["id"] == ids[0]
    batch = get_discography_batch(batch_id)
    assert batch["items"][0]["status"] == "downloading"
    assert batch["items"][1]["status"] == "queued"
    assert batch["last_dispatched_at"] is not None
    task_id = batch["items"][0]["download_task_id"]
    assert task_id == item["download_task_id"]
    with read_scope() as session:
        row = session.execute(
            text(
                "SELECT type, params_json, dedup_key, max_retries "
                "FROM tasks WHERE id = :id"
            ),
            {"id": task_id},
        ).one()
    assert row.type == "soulseek_download"
    assert row.max_retries == 0  # the batch is the retry mechanism
    assert row.params_json["discography_item_id"] == ids[0]
    assert row.dedup_key == f"soulseek-discography-item:{ids[0]}"
    assert no_dispatch == [("soulseek_download", task_id)]


def test_claim_reuses_live_task_with_same_dedup_key(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id, ids = _queued_batch(pg_db, ARTIST_MBID, queued=1)
    _insert_task("existing", "pending")
    with transaction_scope() as session:
        session.execute(
            text("UPDATE tasks SET dedup_key = :key WHERE id = 'existing'"),
            {"key": f"soulseek-discography-item:{ids[0]}"},
        )

    item = claim_and_enqueue_discography_download(
        batch_id, quota=2, build_task_params=_params
    )

    assert item["download_task_id"] == "existing"
    assert get_discography_batch(batch_id)["items"][0]["download_task_id"] == "existing"


def test_superseded_batch_items_do_not_consume_quota(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
        update_discography_item,
    )
    from crate.db.queries.soulseek_discography import get_discography_batch

    mbid = "22222222-2222-2222-2222-222222222222"
    dead, dead_ids = _queued_batch(pg_db, mbid, downloading=2, queued=0)
    update_discography_item(dead_ids[1], download_task_id=None)
    with transaction_scope() as session:
        session.execute(
            text("UPDATE tasks SET status = 'failed' WHERE id = ANY(:ids)"),
            {"ids": [f"driver-{mbid[-3:]}", f"t-{mbid[-3:]}-0"]},
        )

    live, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    _create(pg_db, mbid=mbid, count=1)

    superseded = get_discography_batch(dead)
    assert superseded["status"] == "interrupted"
    assert [item["status"] for item in superseded["items"]] == ["failed", "failed"]
    assert superseded["items"][0]["error"] == "download task ended without a result"
    assert claim_and_enqueue_discography_download(
        live, quota=1, build_task_params=_params
    )


def test_claim_ignores_downloading_items_whose_task_ended(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    zombie, _ = _queued_batch(
        pg_db, "22222222-2222-2222-2222-222222222222", downloading=1, queued=0
    )
    with transaction_scope() as session:
        session.execute(text("UPDATE tasks SET status = 'failed' WHERE id = 't-222-0'"))
    live, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    assert claim_and_enqueue_discography_download(
        live, quota=1, build_task_params=_params
    )
    assert _statuses(zombie) == ["downloading"]  # not touched by the claim


def test_claim_counts_live_downloads_of_cancelled_batches(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    cancelled, _ = _queued_batch(
        pg_db, "22222222-2222-2222-2222-222222222222", downloading=1, queued=0
    )
    _set_batch(cancelled, status="cancelled")
    live, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    assert (
        claim_and_enqueue_discography_download(live, quota=1, build_task_params=_params)
        is None
    )
    assert claim_and_enqueue_discography_download(
        live, quota=2, build_task_params=_params
    )


def test_quota_ignores_downloads_of_cancelled_batches_whose_task_ended(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    stale, _ = _queued_batch(
        pg_db, "22222222-2222-2222-2222-222222222222", downloading=1, queued=0
    )
    _set_batch(stale, status="cancelled")
    with transaction_scope() as session:
        session.execute(
            text("UPDATE tasks SET status = 'cancelled' WHERE id = 't-222-0'")
        )
    live, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    assert claim_and_enqueue_discography_download(
        live, quota=1, build_task_params=_params
    )


def test_claim_does_not_yield_to_batch_with_dead_driver(pg_db):
    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    first, _ = _queued_batch(pg_db, "22222222-2222-2222-2222-222222222222")
    second, _ = _queued_batch(pg_db, "33333333-3333-3333-3333-333333333333")

    assert (
        claim_and_enqueue_discography_download(
            second, quota=5, build_task_params=_params
        )
        is None
    )

    with transaction_scope() as session:
        session.execute(
            text("UPDATE tasks SET status = 'failed' WHERE id = 'driver-222'")
        )
    assert claim_and_enqueue_discography_download(
        second, quota=5, build_task_params=_params
    )

    _set_batch(first, task_id=None)
    assert claim_and_enqueue_discography_download(
        second, quota=5, build_task_params=_params
    )


def _task_status(task_id: str) -> str:
    with read_scope() as session:
        return session.execute(
            text("SELECT status FROM tasks WHERE id = :id"), {"id": task_id}
        ).scalar_one()


def test_cancel_releases_items_and_marks_batch_cancelled(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import cancel_discography_batch

    batch_id = _create(pg_db, count=8, task_id="driver-pending")
    _insert_task("driver-pending", "pending", task_type="soulseek_discography")
    _insert_task("dl-alive", "running")
    _insert_task("dl-ended", "failed")
    ids = _item_ids(batch_id)
    plan = [
        "pending",
        "found",
        "doubtful",
        "not_found",
        "queued",
        "downloading",
        "downloading",
        "done",
    ]
    for item_id, status in zip(ids, plan, strict=True):
        _set_item(item_id, status=status)
    _set_item(ids[5], download_task_id="dl-alive")
    _set_item(ids[6], download_task_id="dl-ended")
    _set_batch(batch_id, status="downloading")

    summary = cancel_discography_batch(batch_id)

    batch = get_discography_batch(batch_id)
    assert batch["status"] == "cancelled"
    assert _task_status("driver-pending") == "cancelled"
    assert _statuses(batch_id) == [
        "skipped",
        "skipped",
        "skipped",
        "skipped",
        "skipped",
        "downloading",
        "failed",
        "done",
    ]
    assert summary == {"released": 1, "skipped": 5}
    assert _task_status("dl-alive") == "running"


def test_cancel_requests_cancellation_of_a_running_driver(pg_db):
    from crate.db.repositories.soulseek_discography import cancel_discography_batch

    batch_id = _create(pg_db, count=1, task_id="driver-running")
    _insert_task("driver-running", "running", task_type="soulseek_discography")

    cancel_discography_batch(batch_id)

    with read_scope() as session:
        requested = session.execute(
            text(
                "SELECT cancellation_requested_at FROM tasks WHERE id = 'driver-running'"
            )
        ).scalar_one()
    assert requested is not None


def test_cancel_rejects_finished_and_unknown_batches(pg_db):
    from crate.db.repositories.soulseek_discography import (
        DiscographyBatchConflict,
        DiscographyBatchNotFound,
        cancel_discography_batch,
    )

    batch_id = _create(pg_db, count=1)
    _set_batch(batch_id, status="done")

    with pytest.raises(DiscographyBatchConflict):
        cancel_discography_batch(batch_id)
    with pytest.raises(DiscographyBatchNotFound):
        cancel_discography_batch("33333333-3333-3333-3333-333333333333")


def test_create_batch_with_task_commits_batch_and_task_together(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import (
        create_discography_batch_with_task,
    )

    batch_id, task_id = create_discography_batch_with_task(
        artist_name="Artist",
        artist_mbid=ARTIST_MBID,
        library_artist_id=None,
        created_by=None,
        items=_items(2),
    )

    batch = get_discography_batch(batch_id)
    assert batch["task_id"] == task_id
    assert _task_status(task_id) == "pending"
    with read_scope() as session:
        row = session.execute(
            text("SELECT type, dedup_key, params_json FROM tasks WHERE id = :id"),
            {"id": task_id},
        ).one()
    assert row.type == "soulseek_discography"
    assert row.dedup_key == f"soulseek_discography:{batch_id}"
    assert row.params_json == {"batch_id": batch_id}


def test_create_batch_with_task_leaves_no_batch_when_task_creation_fails(
    pg_db, monkeypatch
):
    from crate.db.repositories import soulseek_discography as repo

    def _boom(*args, **kwargs):
        raise RuntimeError("queue down")

    monkeypatch.setattr(repo, "create_task_dedup", _boom)
    with pytest.raises(RuntimeError):
        repo.create_discography_batch_with_task(
            artist_name="Artist",
            artist_mbid=ARTIST_MBID,
            library_artist_id=None,
            created_by=None,
            items=_items(1),
        )

    with read_scope() as session:
        count = session.execute(
            text("SELECT count(*) FROM soulseek_discography_batches")
        ).scalar_one()
    assert count == 0


def test_resume_requeues_and_returns_the_live_driver(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import (
        DiscographyBatchNotFound,
        resume_discography_batch,
    )

    batch_id = _create(pg_db, count=1, task_id="old-driver")
    _insert_task("old-driver", "failed", task_type="soulseek_discography")

    task_id, deduplicated = resume_discography_batch(batch_id)
    assert deduplicated is False
    assert get_discography_batch(batch_id)["task_id"] == task_id

    again, deduplicated = resume_discography_batch(batch_id)
    assert (again, deduplicated) == (task_id, True)
    with pytest.raises(DiscographyBatchNotFound):
        resume_discography_batch("33333333-3333-3333-3333-333333333333")


def _review_batch_with_running_driver(pg_db, driver_status: str = "running"):
    from crate.acquisition_tasks import discography_batch_dedup_key

    batch_id = _create(pg_db, count=1, task_id="review-driver")
    _insert_task("review-driver", driver_status, task_type="soulseek_discography")
    with transaction_scope() as session:
        session.execute(
            text("UPDATE tasks SET dedup_key = :key WHERE id = 'review-driver'"),
            {"key": discography_batch_dedup_key(batch_id)},
        )
    _set_batch(batch_id, status="review")
    item_id = _item_ids(batch_id)[0]
    _set_item(item_id, status="found", candidates=json.dumps([{"username": "u"}]))
    return batch_id, item_id


@pytest.mark.parametrize("driver_status", ["running", "completing"])
def test_start_downloads_creates_a_new_task_while_review_driver_is_alive(
    pg_db, driver_status
):
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import start_discography_downloads

    batch_id, item_id = _review_batch_with_running_driver(pg_db, driver_status)

    task_id, deduplicated = start_discography_downloads(batch_id, [(item_id, 0)])

    batch = get_discography_batch(batch_id)
    assert deduplicated is False
    assert task_id != "review-driver"
    assert batch["status"] == "downloading"
    assert batch["task_id"] == task_id
    assert _task_status(task_id) == "pending"
    assert _statuses(batch_id) == ["queued"]


def test_start_downloads_requires_review(pg_db):
    from crate.db.repositories.soulseek_discography import (
        BatchNotInReview,
        start_discography_downloads,
    )

    batch_id, item_id = _review_batch_with_running_driver(pg_db)
    _set_batch(batch_id, status="downloading")

    with pytest.raises(BatchNotInReview):
        start_discography_downloads(batch_id, [(item_id, 0)])


def test_cancelled_batch_ignores_late_driver_state_writes(pg_db):
    from crate.db.jobs.soulseek_discography import set_discography_batch_state
    from crate.db.queries.soulseek_discography import get_discography_batch
    from crate.db.repositories.soulseek_discography import cancel_discography_batch

    batch_id = _create(pg_db, count=1, task_id="driver")
    _insert_task("driver", "running", task_type="soulseek_discography")
    cancel_discography_batch(batch_id)

    assert set_discography_batch_state(batch_id, status="review") is False
    assert set_discography_batch_state(batch_id, status="done") is False
    assert get_discography_batch(batch_id)["status"] == "cancelled"


def test_live_batch_still_accepts_driver_state_writes(pg_db):
    from crate.db.jobs.soulseek_discography import set_discography_batch_state
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db, count=1)

    assert set_discography_batch_state(batch_id, status="review") is True
    assert get_discography_batch(batch_id)["status"] == "review"


def test_cancelled_batch_ignores_late_driver_item_writes(pg_db):
    from crate.db.jobs.soulseek_discography import update_discography_item
    from crate.db.repositories.soulseek_discography import cancel_discography_batch

    batch_id = _create(pg_db, count=1, task_id="driver")
    _insert_task("driver", "running", task_type="soulseek_discography")
    item_id = _item_ids(batch_id)[0]
    cancel_discography_batch(batch_id)

    assert update_discography_item(item_id, status="found") is False
    assert _statuses(batch_id) == ["skipped"]


def test_live_batch_still_accepts_driver_item_writes(pg_db):
    from crate.db.jobs.soulseek_discography import update_discography_item

    batch_id = _create(pg_db, count=1)
    item_id = _item_ids(batch_id)[0]

    assert update_discography_item(item_id, status="found") is True
    assert _statuses(batch_id) == ["found"]


def test_finish_item_still_completes_downloads_of_a_cancelled_batch(pg_db):
    from crate.db.jobs.soulseek_discography import finish_discography_item
    from crate.db.repositories.soulseek_discography import cancel_discography_batch

    batch_id = _create(pg_db, count=1, task_id="driver")
    _insert_task("driver", "running", task_type="soulseek_discography")
    _insert_task("dl-alive", "running")
    item_id = _item_ids(batch_id)[0]
    _set_item(item_id, status="downloading", download_task_id="dl-alive")
    cancel_discography_batch(batch_id)
    assert _statuses(batch_id) == ["downloading"]

    finish_discography_item(item_id, status="completed", result={"ok": True})

    assert _statuses(batch_id) == ["completed"]


def test_claim_waits_for_the_batch_lock_before_touching_items(pg_db):
    """Claim and cancel lock batch then items, so they never deadlock."""
    import threading
    import time

    from crate.db.jobs.soulseek_discography import (
        claim_and_enqueue_discography_download,
    )

    batch_id, ids = _queued_batch(
        pg_db, "44444444-4444-4444-4444-444444444444", queued=1
    )
    outcome: dict = {}

    def _claim():
        try:
            outcome["result"] = claim_and_enqueue_discography_download(
                batch_id, quota=5, build_task_params=_params
            )
        except Exception as exc:  # surfaced by the assertions below
            outcome["error"] = exc

    claimer = threading.Thread(target=_claim, daemon=True)
    with transaction_scope() as cancel_tx:
        try:
            # What cancel_discography_batch holds first.
            cancel_tx.execute(
                text(
                    "SELECT 1 FROM soulseek_discography_batches "
                    "WHERE id = CAST(:id AS uuid) FOR UPDATE"
                ),
                {"id": batch_id},
            )
            claimer.start()
            deadline = time.monotonic() + 2.5  # under the 3 s lock_timeout
            waiting = False
            while time.monotonic() < deadline and not waiting:
                # pg_stat_activity is snapshotted per transaction: refresh it.
                cancel_tx.execute(text("SELECT pg_stat_clear_snapshot()"))
                waiting = bool(
                    cancel_tx.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                            "WHERE wait_event_type = 'Lock' AND pid <> pg_backend_pid())"
                        )
                    ).scalar_one()
                )
                if not waiting:
                    time.sleep(0.05)
            assert waiting, f"the claim never waited for the batch lock: {outcome}"
            # Cancel's second step: the claim must not be holding any item.
            cancel_tx.execute(
                text(
                    "SELECT 1 FROM soulseek_discography_items "
                    "WHERE batch_id = CAST(:id AS uuid) FOR UPDATE NOWAIT"
                ),
                {"id": batch_id},
            )
            cancel_tx.execute(
                text(
                    "UPDATE soulseek_discography_batches SET status = 'cancelled' "
                    "WHERE id = CAST(:id AS uuid)"
                ),
                {"id": batch_id},
            )
        except BaseException:
            cancel_tx.rollback()
            raise
    claimer.join(timeout=10)

    assert not claimer.is_alive()
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"] is None
    assert _statuses(batch_id) == ["queued"]


def test_claim_looks_up_a_deduplicated_task_in_its_own_transaction(pg_db, monkeypatch):
    import crate.db.jobs.soulseek_discography as jobs

    batch_id, ids = _queued_batch(
        pg_db, "55555555-5555-5555-5555-555555555555", queued=1
    )
    seen: list = []
    monkeypatch.setattr(jobs, "create_task_dedup", lambda *a, **kw: None)

    def _find(task_type, params, *, dedup_key=None, session=None):
        seen.append(session)
        return None

    monkeypatch.setattr(jobs, "find_active_task_by_type_params", _find)

    assert (
        jobs.claim_and_enqueue_discography_download(
            batch_id, quota=5, build_task_params=_params
        )
        is None
    )
    assert len(seen) == 1 and seen[0] is not None


def test_cancel_stops_pending_child_downloads_and_lets_running_ones_finish(pg_db):
    from crate.db.repositories.soulseek_discography import cancel_discography_batch

    batch_id = _create(pg_db, count=2, task_id="driver-dl")
    _insert_task("driver-dl", "running", task_type="soulseek_discography")
    _insert_task("dl-pending", "pending")
    _insert_task("dl-running", "running")
    ids = _item_ids(batch_id)
    _set_item(ids[0], status="downloading", download_task_id="dl-pending")
    _set_item(ids[1], status="downloading", download_task_id="dl-running")
    _set_batch(batch_id, status="downloading")

    cancel_discography_batch(batch_id)

    assert _task_status("dl-pending") == "cancelled"
    assert _task_status("dl-running") == "running"
    assert _statuses(batch_id) == ["skipped", "downloading"]


def test_driver_cancel_in_download_phase_releases_items_like_the_cancel_endpoint(
    pg_db,
):
    from crate.db.jobs.soulseek_discography import cancel_discography_batch_by_driver
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db, count=6, task_id="driver-dl")
    _insert_task("driver-dl", "cancelled", task_type="soulseek_discography")
    _insert_task("dl-pending", "pending")
    _insert_task("dl-running", "running")
    _insert_task("dl-ended", "failed")
    ids = _item_ids(batch_id)
    _set_item(ids[0], status="queued")
    _set_item(ids[1], status="downloading", download_task_id="dl-pending")
    _set_item(ids[2], status="downloading", download_task_id="dl-running")
    _set_item(ids[3], status="downloading", download_task_id="dl-ended")
    _set_item(ids[4], status="downloading")  # no task: nothing will finish it
    _set_item(ids[5], status="completed")
    _set_batch(batch_id, status="downloading")

    assert cancel_discography_batch_by_driver(batch_id, "driver-dl") is True

    assert get_discography_batch(batch_id)["status"] == "cancelled"
    assert _statuses(batch_id) == [
        "skipped",
        "skipped",
        "downloading",
        "failed",
        "failed",
        "completed",
    ]
    assert _task_status("dl-pending") == "cancelled"
    assert _task_status("dl-running") == "running"


@pytest.mark.parametrize("status", ["cancelled", "interrupted", "done"])
def test_driver_cancel_leaves_a_finished_or_frozen_batch_alone(pg_db, status):
    from crate.db.jobs.soulseek_discography import cancel_discography_batch_by_driver
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db, count=1)
    _set_item(_item_ids(batch_id)[0], status="queued")
    _set_batch(batch_id, status=status)

    assert cancel_discography_batch_by_driver(batch_id, "driver-dl") is False

    assert get_discography_batch(batch_id)["status"] == status
    assert _statuses(batch_id) == ["queued"]


def test_driver_cancel_skips_a_batch_now_owned_by_another_driver(pg_db):
    from crate.db.jobs.soulseek_discography import cancel_discography_batch_by_driver
    from crate.db.queries.soulseek_discography import get_discography_batch

    batch_id = _create(pg_db, count=1, task_id="driver-new")
    _insert_task("driver-new", "running", task_type="soulseek_discography")
    _set_item(_item_ids(batch_id)[0], status="queued")
    _set_batch(batch_id, status="downloading")

    assert cancel_discography_batch_by_driver(batch_id, "driver-old") is False

    assert get_discography_batch(batch_id)["status"] == "downloading"
    assert _statuses(batch_id) == ["queued"]


def test_superseded_batch_releases_items_like_the_cancel_endpoint(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch

    first = _create(pg_db, count=3, task_id="driver-dead")
    _insert_task("driver-dead", "failed", task_type="soulseek_discography")
    _insert_task("dl-ended", "failed")
    ids = _item_ids(first)
    _set_item(ids[0], status="queued")
    _set_item(ids[1], status="downloading", download_task_id="dl-ended")
    _set_item(ids[2], status="completed")
    _set_batch(first, status="downloading")

    _create(pg_db)

    assert get_discography_batch(first)["status"] == "interrupted"
    assert _statuses(first) == ["skipped", "failed", "completed"]


def test_superseding_a_dead_driver_batch_cancels_its_pending_child_downloads(pg_db):
    from crate.db.queries.soulseek_discography import get_discography_batch

    first = _create(pg_db, count=2, task_id="driver-dead")
    _insert_task("driver-dead", "failed", task_type="soulseek_discography")
    _insert_task("dl-pending", "pending")
    _insert_task("dl-running", "running")
    ids = _item_ids(first)
    _set_item(ids[0], status="downloading", download_task_id="dl-pending")
    _set_item(ids[1], status="downloading", download_task_id="dl-running")
    _set_batch(first, status="downloading")

    _create(pg_db)

    assert get_discography_batch(first)["status"] == "interrupted"
    assert _task_status("dl-pending") == "cancelled"
    assert _task_status("dl-running") == "running"


@pytest.mark.parametrize("status", ["cancelled", "interrupted"])
def test_get_batch_reports_dead_downloads_of_a_frozen_batch_as_failed(pg_db, status):
    from crate.db.queries.soulseek_discography import (
        get_discography_batch,
        list_discography_batches,
    )
    from crate.db.repositories.soulseek_discography import DOWNLOAD_ENDED_ERROR

    batch_id = _create(pg_db, count=3)
    _insert_task("dl-ended", "failed")
    _insert_task("dl-running", "running")
    ids = _item_ids(batch_id)
    _set_item(ids[0], status="downloading", download_task_id="dl-ended")
    _set_item(ids[1], status="downloading", download_task_id="dl-running")
    _set_item(ids[2], status="downloading")
    # Frozen by a path that did not release the items.
    _set_batch(batch_id, status=status)

    items = get_discography_batch(batch_id)["items"]

    assert [item["status"] for item in items] == ["failed", "downloading", "failed"]
    assert items[0]["error"] == DOWNLOAD_ENDED_ERROR
    assert items[1]["error"] is None
    (listed,) = list_discography_batches()
    assert listed["counts"] == {"failed": 2, "downloading": 1}


def test_get_batch_leaves_dead_downloads_of_a_live_batch_to_the_driver(pg_db):
    from crate.db.queries.soulseek_discography import (
        get_discography_batch,
        list_discography_batches,
    )

    batch_id = _create(pg_db, count=1, task_id="driver-running")
    _insert_task("driver-running", "running", task_type="soulseek_discography")
    _insert_task("dl-ended", "failed")
    _set_item(_item_ids(batch_id)[0], status="downloading", download_task_id="dl-ended")
    _set_batch(batch_id, status="downloading")

    assert _statuses(batch_id) == ["downloading"]
    assert get_discography_batch(batch_id)["items"][0]["error"] is None
    assert list_discography_batches()[0]["counts"] == {"downloading": 1}


def test_get_batch_reports_dead_downloads_as_failed_when_the_driver_is_dead(pg_db):
    # A driver waiting between runs is pending; cancelling it from Tasks ends it
    # without running the handler, so nothing releases the batch's items.
    from crate.db.queries.soulseek_discography import (
        get_discography_batch,
        list_discography_batches,
    )
    from crate.db.repositories.soulseek_discography import DOWNLOAD_ENDED_ERROR

    batch_id = _create(pg_db, count=3, task_id="driver-cancelled")
    _insert_task("driver-cancelled", "cancelled", task_type="soulseek_discography")
    _insert_task("dl-ended", "failed")
    _insert_task("dl-running", "running")
    ids = _item_ids(batch_id)
    _set_item(ids[0], status="downloading", download_task_id="dl-ended")
    _set_item(ids[1], status="downloading", download_task_id="dl-running")
    _set_item(ids[2], status="queued")
    _set_batch(batch_id, status="downloading")

    batch = get_discography_batch(batch_id)

    assert batch["status"] == "downloading"  # Resume can still pick it up
    assert [item["status"] for item in batch["items"]] == [
        "failed",
        "downloading",
        "queued",
    ]
    assert batch["items"][0]["error"] == DOWNLOAD_ENDED_ERROR
    assert list_discography_batches()[0]["counts"] == {
        "failed": 1,
        "downloading": 1,
        "queued": 1,
    }
