"""FED7 Task 4: the receiver's integrity check against the owner's digests.

``federated_get`` is monkeypatched. By default it answers through the
owner's real integrity routes (same database), and a test can script any
status code instead.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import text

from crate.db.jobs.federation_catalog_changes import (
    catalog_high_water_mark,
    list_catalog_changes,
    publish_pending_catalog_changes,
)
from crate.db.jobs.global_catalog_reconciliation import apply_federation_delta_page
from crate.db.repositories.federation_catalog_fence import (
    CatalogSyncFenced,
    begin_catalog_sync_session,
)
from crate.db.tx import read_scope
from crate.federation import integrity_check
from crate.federation.integrity import INTEGRITY_CONTRACT
from crate.federation.integrity_builder import build_catalog_digest_set
from tests.test_federation_integrity_repair import (
    DIGEST,
    OPEN,
    cursor_row,
    force_applied_cursor,
    item_rows,
    new_peer,
    owner_items,
    patch_owner_api,
    replicate,
    seed_owner,
    set_applied_cursor,
    write_rows,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
LOCAL = {
    "node_uid": "22222222-2222-2222-2222-222222222222",
    "active_key_id": "key-local",
    "private_key_ref": "federation/keys/key-local.pem",
}
SET_PATH = "/api/federation/v1/catalog/integrity"
BUCKETS_PATH = "/api/federation/v1/catalog/integrity/buckets"


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self.payload = payload if payload is not None else {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


def _real(response) -> FakeResponse:
    return FakeResponse(response.status_code, json.loads(bytes(response.body)))


@pytest.fixture
def owner(pg_db, monkeypatch):
    """Scripted answers per route, else the owner's real routes."""
    from crate.api import federation
    from crate.db.repositories import tasks_mutations, tasks_shared

    patch_owner_api(monkeypatch)
    monkeypatch.setattr(tasks_mutations, "dispatch_task", lambda *args: None)
    monkeypatch.setattr(tasks_shared, "publish_tasks_surface_signal", lambda: None)
    monkeypatch.setattr(tasks_shared, "_publish_task_transition_signal", lambda _: None)
    state = SimpleNamespace(
        set=[], buckets=[], paths=[], calls=[], bucket_watermarks=[], db=pg_db
    )

    def federated_get(**kwargs):
        state.calls.append(kwargs)
        path = kwargs["path"]
        state.paths.append(path)
        split = urlsplit(path)
        scripted = state.set if split.path == SET_PATH else state.buckets
        if split.path not in {SET_PATH, BUCKETS_PATH}:
            raise AssertionError(f"unexpected path {path}")
        if scripted:
            answer = scripted.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        request = SimpleNamespace(headers={})
        if split.path == SET_PATH:
            return _real(asyncio.run(federation.catalog_integrity(request)))
        query = parse_qs(split.query)
        answer = _real(
            asyncio.run(
                federation.catalog_integrity_buckets(
                    request,
                    scope_digest=query["scope_digest"][0],
                    ids=query["ids"][0],
                )
            )
        )
        if answer.status_code == 200:
            state.bucket_watermarks.append(int(answer.payload["watermark"]))
        return answer

    monkeypatch.setattr(integrity_check, "federated_get", federated_get)
    return state


@pytest.fixture
def replica(owner):
    seed_owner(owner.db)
    node_uid, generation = new_peer()
    replicate(node_uid, generation, owner_items())
    watermark = catalog_high_water_mark()
    set_applied_cursor(node_uid, generation, watermark)
    owner_set = build_catalog_digest_set(OPEN, True)
    return SimpleNamespace(
        uid=node_uid,
        generation=generation,
        watermark=watermark,
        owner_set=owner_set,
        peer={
            "node_uid": node_uid,
            "api_base_url": f"https://{node_uid}.example.test",
        },
    )


def _run(replica, **kwargs):
    return integrity_check.run_integrity_check(
        peer=replica.peer,
        local_node=dict(LOCAL),
        sync_generation=replica.generation,
        now=NOW,
        **kwargs,
    )


def _recorded(replica) -> tuple[dict, datetime]:
    row = cursor_row(replica.uid)
    return row["integrity_json"], row["integrity_next_at"]


def _bucket_paths(owner) -> list[str]:
    return [p for p in owner.paths if urlsplit(p).path == BUCKETS_PATH]


def _corrupt_all_titles(replica) -> None:
    write_rows(
        replica.uid,
        replica.generation,
        "UPDATE federation_catalog_items SET title = title || ' (corrupt)' "
        "WHERE node_uid = CAST(:n AS uuid)",
        {},
    )


def test_check_in_sync_completes(replica, owner):
    result = _run(replica)
    assert result["status"] == "completed"
    assert result["watermark"] == replica.watermark
    assert result["compared"] == len(replica.owner_set["buckets_json"])
    assert result["mismatched"] == 0
    assert result["repaired"] == 0
    assert result["unrepaired"] == []
    assert (result["upserted"], result["tombstoned"]) == (0, 0)
    assert result["checked_at"] == NOW.isoformat()
    assert _bucket_paths(owner) == []
    recorded, next_at = _recorded(replica)
    assert recorded == result
    assert next_at == NOW + timedelta(hours=24)
    call = owner.calls[0]
    assert call["base_url"] == replica.peer["api_base_url"]
    assert call["node_id"] == LOCAL["node_uid"]
    assert call["key_id"] == LOCAL["active_key_id"]
    assert call["private_key_ref"] == LOCAL["private_key_ref"]


def test_check_repairs_differing_buckets(replica, owner):
    victim = next(r for r in item_rows(replica.uid) if r["entity_type"] == "album")
    write_rows(
        replica.uid,
        replica.generation,
        "UPDATE federation_catalog_items SET title = 'Wrong' "
        "WHERE node_uid = CAST(:n AS uuid) AND remote_entity_uid = :u",
        {"u": victim["remote_entity_uid"]},
    )
    result = _run(replica)
    assert result["status"] == "completed"
    assert result["mismatched"] == 1
    assert result["repaired"] == 1
    assert result["unrepaired"] == []
    assert result["upserted"] >= 1
    bucket = f"album:{victim['remote_entity_uid'][: replica.owner_set['prefix_json']['album']]}"
    assert len(_bucket_paths(owner)) == 1
    query = parse_qs(urlsplit(_bucket_paths(owner)[0]).query)
    assert query["ids"] == [bucket]
    assert query["scope_digest"] == [DIGEST]
    rows = {r["remote_entity_uid"]: r for r in item_rows(replica.uid)}
    assert rows[victim["remote_entity_uid"]]["title"] == victim["title"]
    assert _run(replica)["mismatched"] == 0


def test_change_after_digest_watermark_repairs_harmlessly(replica, owner):
    """Review Focus 2: an owner change between W and the receiver's cursor."""
    track = next(r for r in item_rows(replica.uid) if r["entity_type"] == "track")
    with read_scope() as session:
        album_id, path = session.execute(
            text(
                "SELECT album_id, path FROM library_tracks "
                "WHERE entity_uid = CAST(:u AS uuid)"
            ),
            {"u": track["remote_entity_uid"]},
        ).one()
    owner.db.upsert_track(
        {
            "album_id": album_id,
            "artist": track["artist"],
            "album": track["album"],
            "filename": path.rsplit("/", 1)[1],
            "title": "Renamed after the digest",
            "path": path,
            "duration": 100.0,
            "format": "flac",
            "track_number": track["track_number"],
            "entity_uid": track["remote_entity_uid"],
        }
    )
    publish_pending_catalog_changes()
    changes = list_catalog_changes(after_sequence=replica.watermark, limit=500)
    assert changes, "the rename must reach the change feed"
    change_sequence = max(int(c["sequence"]) for c in changes)
    assert change_sequence > replica.watermark
    applied = apply_federation_delta_page(
        node_uid=replica.uid,
        items=[
            {
                "sequence": int(c["sequence"]),
                "entity_type": c["entity_type"],
                "remote_entity_uid": c["entity_uid"],
                "operation": c["operation"],
                "payload_revision": c["payload_revision"],
                "payload": dict(c["payload_json"] or {}),
            }
            for c in changes
        ],
        next_cursor="delta-after-rename-" + "x" * 48,
        last_sequence=change_sequence,
        sync_generation=replica.generation,
    )
    assert applied["applied"] >= 1

    result = _run(replica)
    assert result["status"] == "completed"
    assert result["watermark"] == replica.watermark  # the set stayed at W
    assert result["mismatched"] >= 1
    assert result["unrepaired"] == []
    # The bucket response is read at W' >= C, after the change.
    assert owner.bucket_watermarks
    assert min(owner.bucket_watermarks) >= change_sequence
    rows = {r["remote_entity_uid"]: r for r in item_rows(replica.uid)}
    assert rows[track["remote_entity_uid"]]["title"] == "Renamed after the digest"
    assert cursor_row(replica.uid)["last_applied_cursor"] == change_sequence
    fresh = build_catalog_digest_set(OPEN, True)
    from crate.db.repositories.federation_integrity import local_bucket_digests

    assert (
        local_bucket_digests(replica.uid, fresh["prefix_json"])
        == (fresh["buckets_json"])
    )


@pytest.mark.parametrize(
    ("answer", "status", "delay"),
    [
        (
            FakeResponse(404, {"code": "integrity_pending", "message": "later"}),
            "pending",
            timedelta(minutes=10),
        ),
        (
            FakeResponse(404, {"detail": "Not Found"}),
            "unsupported",
            timedelta(hours=24),
        ),
        (
            FakeResponse(401, {"detail": "unauthorized"}),
            "unsupported",
            timedelta(hours=24),
        ),
        (
            FakeResponse(403, {"detail": "capability_denied"}),
            "unsupported",
            timedelta(hours=24),
        ),
        (
            FakeResponse(405, {"detail": "Method Not Allowed"}),
            "unsupported",
            timedelta(hours=24),
        ),
        (FakeResponse(503, {}), "failed", timedelta(hours=1)),
        (httpx.ConnectError("refused"), "failed", timedelta(hours=1)),
    ],
)
def test_check_statuses(replica, owner, answer, status, delay):
    from crate.db.repositories.federation_catalog import renew_catalog_lease

    renew_catalog_lease(replica.uid, sync_generation=replica.generation, now=NOW)
    before = cursor_row(replica.uid)
    owner.set.append(answer)
    result = _run(replica)
    assert result["status"] == status
    recorded, next_at = _recorded(replica)
    assert recorded["status"] == status
    assert next_at == NOW + delay
    assert _bucket_paths(owner) == []
    after = cursor_row(replica.uid)
    for column in (
        "lease_expires_at",
        "lease_revoked_at",
        "cursor",
        "last_applied_cursor",
        "snapshot_cursor",
        "sync_generation",
        "last_error",
        "consecutive_failures",
    ):
        assert after[column] == before[column], column


def test_check_behind_when_cursor_below_watermark(replica, owner):
    force_applied_cursor(replica.uid, replica.generation, replica.watermark - 1)
    _corrupt_all_titles(replica)
    result = _run(replica)
    assert result["status"] == "behind"
    assert result["watermark"] == replica.watermark
    assert _recorded(replica)[1] == NOW + timedelta(minutes=10)
    assert _bucket_paths(owner) == []


def test_check_scope_changed_keeps_earlier_chunks(replica, owner):
    """Review Focus 3: a 410 on a bucket fetch writes nothing for that chunk."""
    from crate.db.repositories.federation_integrity import local_bucket_digests

    _corrupt_all_titles(replica)
    lens = replica.owner_set["prefix_json"]
    mismatched = sorted(local_bucket_digests(replica.uid, lens))
    assert len(mismatched) > 16
    owner.buckets.extend(
        [
            _real_bucket_answer(mismatched[:16]),
            FakeResponse(410, {"code": "integrity_scope_changed"}),
        ]
    )
    before = {r["remote_entity_uid"]: r for r in item_rows(replica.uid)}

    result = _run(replica)
    assert result["status"] == "scope_changed"
    assert result["repaired"] == 16
    assert _recorded(replica)[1] == NOW + timedelta(minutes=10)
    assert len(_bucket_paths(owner)) == 2

    owner_digests = replica.owner_set["buckets_json"]
    local = local_bucket_digests(replica.uid, lens)
    assert all(local[b] == owner_digests[b] for b in mismatched[:16])
    second = mismatched[16:32]
    assert all(local[b] != owner_digests[b] for b in second)
    after = {r["remote_entity_uid"]: r for r in item_rows(replica.uid)}
    for uid, row in after.items():
        bucket = f"{row['entity_type']}:{uid[: lens[row['entity_type']]]}"
        if bucket in second:
            assert row == before[uid]


def _real_bucket_answer(ids: list[str]) -> FakeResponse:
    from crate.api import federation

    return _real(
        asyncio.run(
            federation.catalog_integrity_buckets(
                SimpleNamespace(headers={}), scope_digest=DIGEST, ids=",".join(ids)
            )
        )
    )


@pytest.mark.parametrize(
    ("answer", "status", "delay"),
    [
        (
            FakeResponse(413, {"code": "bucket_response_too_large"}),
            "failed",
            timedelta(hours=1),
        ),
        (
            FakeResponse(400, {"code": "invalid_bucket_ids"}),
            "failed",
            timedelta(hours=1),
        ),
        (FakeResponse(502, {}), "failed", timedelta(hours=1)),
        (
            FakeResponse(403, {"detail": "capability_denied"}),
            "unsupported",
            timedelta(hours=24),
        ),
    ],
)
def test_bucket_fetch_statuses(replica, owner, answer, status, delay):
    _corrupt_all_titles(replica)
    before = item_rows(replica.uid)
    owner.buckets.append(answer)
    result = _run(replica)
    assert result["status"] == status
    assert _recorded(replica)[1] == NOW + delay
    assert item_rows(replica.uid) == before
    assert cursor_row(replica.uid)["lease_revoked_at"] is None


def test_check_stale_when_cursor_passed_bucket_watermark(replica, owner):
    _corrupt_all_titles(replica)
    force_applied_cursor(replica.uid, replica.generation, replica.watermark + 5)
    before = item_rows(replica.uid)
    result = _run(replica)
    assert result["status"] == "stale"
    assert _recorded(replica)[1] == NOW + timedelta(minutes=10)
    assert item_rows(replica.uid) == before


def test_check_stops_between_chunks(replica, owner):
    _corrupt_all_titles(replica)
    result = _run(replica, should_stop=lambda: True)
    assert result["status"] == "pending"
    assert result["stopped"] is True
    assert result["repaired"] == 16
    assert len(_bucket_paths(owner)) == 1
    assert _recorded(replica)[1] == NOW + timedelta(minutes=10)


def test_massive_divergence_queues_full_sync(replica, owner):
    """Review Focus 4: 300 differing buckets queue one force_full sync."""
    buckets = {f"track:{i:03x}": f"{i:032x}" for i in range(300)}
    answer = {
        "contract": INTEGRITY_CONTRACT,
        "scope_digest": DIGEST,
        "watermark": replica.watermark,
        "built_at": NOW.isoformat(),
        "total_items": 300,
        "prefix_lens": {"track": 3},
        "buckets": buckets,
    }
    owner.set.extend([FakeResponse(200, answer), FakeResponse(200, answer)])
    first = _run(replica)
    second = _run(replica)
    assert first["status"] == second["status"] == "full_repair_queued"
    assert first["mismatched"] >= 300
    assert _bucket_paths(owner) == []
    assert _recorded(replica)[1] == NOW + timedelta(hours=24)
    with read_scope() as session:
        tasks = [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT params_json, dedup_key FROM tasks "
                    "WHERE type = 'federation_sync_catalog'"
                )
            ).mappings()
        ]
    assert len(tasks) == 1
    params = tasks[0]["params_json"]
    if isinstance(params, str):
        params = json.loads(params)
    assert params == {
        "node_uid": replica.uid,
        "force_full": True,
        "reason": "integrity",
    }
    assert tasks[0]["dedup_key"] == f"federation_sync_catalog:integrity:{replica.uid}"


def test_check_is_fenced_and_records_nothing(replica, owner):
    begin_catalog_sync_session(replica.uid)
    with pytest.raises(CatalogSyncFenced):
        _run(replica)
    assert cursor_row(replica.uid)["integrity_json"] == {}


def test_check_unknown_contract_is_unsupported(replica, owner):
    owner.set.append(FakeResponse(200, {"contract": "crate.federation.integrity/9"}))
    assert _run(replica)["status"] == "unsupported"


def test_check_peer_uid_is_a_string(replica, owner):
    peer = dict(replica.peer, node_uid=uuid.UUID(replica.uid))
    result = integrity_check.run_integrity_check(
        peer=peer, local_node=dict(LOCAL), sync_generation=replica.generation, now=NOW
    )
    assert result["status"] == "completed"


def _massive_set_answer(replica) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "contract": INTEGRITY_CONTRACT,
            "scope_digest": DIGEST,
            "watermark": replica.watermark,
            "built_at": NOW.isoformat(),
            "total_items": 300,
            "prefix_lens": {"track": 3},
            "buckets": {f"track:{i:03x}": f"{i:032x}" for i in range(300)},
        },
    )


def _sync_tasks() -> list[dict]:
    with read_scope() as session:
        return [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT params_json, dedup_key FROM tasks "
                    "WHERE type = 'federation_sync_catalog'"
                )
            ).mappings()
        ]


def test_massive_divergence_ahead_of_stale_set_waits(replica, owner):
    """Ruling P7: a replica ahead of the set's watermark is never bootstrapped.

    Owner changes after W count as mismatches; the owner serves a fresh set
    within DIGEST_SET_MAX_AGE, so the check retries soon instead.
    """
    force_applied_cursor(replica.uid, replica.generation, replica.watermark + 1)
    owner.set.append(_massive_set_answer(replica))
    result = _run(replica)
    assert result["status"] == "pending"
    assert result["mismatched"] >= 300
    assert _bucket_paths(owner) == []
    assert _sync_tasks() == []
    recorded, next_at = _recorded(replica)
    assert recorded["status"] == "pending"
    assert next_at == NOW + timedelta(minutes=10)


def test_massive_divergence_at_set_watermark_queues_full_sync(replica, owner):
    """Ruling P7: with the cursor at W the divergence is the replica's own."""
    assert cursor_row(replica.uid)["last_applied_cursor"] == replica.watermark
    owner.set.append(_massive_set_answer(replica))
    result = _run(replica)
    assert result["status"] == "full_repair_queued"
    assert _bucket_paths(owner) == []
    assert len(_sync_tasks()) == 1
    assert _recorded(replica)[1] == NOW + timedelta(hours=24)


def test_check_mid_session_repair_is_recorded_stale(replica, owner):
    """Ruling P10: a repair refused mid-session is recorded like a stale one."""
    _corrupt_all_titles(replica)
    write_rows(
        replica.uid,
        replica.generation,
        "UPDATE federation_catalog_cursors SET cursor = :c "
        "WHERE node_uid = CAST(:n AS uuid)",
        {"c": json.dumps({"status": "partial", "page_size": 500, "next_page": 1})},
    )
    before = item_rows(replica.uid)
    result = _run(replica)
    assert result["status"] == "stale"
    assert item_rows(replica.uid) == before
    recorded, next_at = _recorded(replica)
    assert recorded["status"] == "stale"
    assert next_at == NOW + timedelta(minutes=10)


def _overcap_answer(replica, watermark: int, **extra) -> FakeResponse:
    answer = _massive_set_answer(replica)
    answer.payload = {**answer.payload, "watermark": watermark, **extra}
    return answer


def test_overcap_pending_escalates_on_third_set_watermark(replica, owner):
    """Ruling P8: three over-cap waits on different set watermarks bootstrap."""
    w = replica.watermark
    force_applied_cursor(replica.uid, replica.generation, w + 10)
    for step, watermark in enumerate((w, w + 1), start=1):
        owner.set.append(_overcap_answer(replica, watermark))
        result = _run(replica)
        assert result["status"] == "pending"
        assert result["error"] == "ahead_of_digest_set"
        recorded, _ = _recorded(replica)
        assert recorded["overcap_pending"] == step
        assert recorded["overcap_watermark"] == watermark
        assert _sync_tasks() == []
    owner.set.append(_overcap_answer(replica, w + 2))
    result = _run(replica)
    assert result["status"] == "full_repair_queued"
    assert result["escalated"] is True
    assert len(_sync_tasks()) == 1
    recorded, next_at = _recorded(replica)
    assert recorded["status"] == "full_repair_queued"
    assert "overcap_pending" not in recorded
    assert next_at == NOW + timedelta(hours=24)


def test_overcap_pending_same_watermark_does_not_advance(replica, owner):
    w = replica.watermark
    force_applied_cursor(replica.uid, replica.generation, w + 10)
    for _ in range(4):
        owner.set.append(_overcap_answer(replica, w))
        assert _run(replica)["status"] == "pending"
        assert _recorded(replica)[0]["overcap_pending"] == 1
    owner.set.append(_overcap_answer(replica, w + 1))
    assert _run(replica)["status"] == "pending"
    assert _recorded(replica)[0]["overcap_pending"] == 2
    assert _sync_tasks() == []


def test_overcap_counter_survives_a_set_still_building(replica, owner):
    """A check that compared nothing keeps the counter across set turnover."""
    w = replica.watermark
    force_applied_cursor(replica.uid, replica.generation, w + 10)
    owner.set.append(_overcap_answer(replica, w))
    _run(replica)
    owner.set.append(FakeResponse(404, {"code": "integrity_pending"}))
    assert _run(replica)["status"] == "pending"
    recorded, _ = _recorded(replica)
    assert recorded["overcap_pending"] == 1
    assert recorded["overcap_watermark"] == w
    owner.set.append(_overcap_answer(replica, w + 1))
    _run(replica)
    assert _recorded(replica)[0]["overcap_pending"] == 2


def test_normal_result_resets_overcap_counter(replica, owner):
    w = replica.watermark
    force_applied_cursor(replica.uid, replica.generation, w + 10)
    owner.set.extend([_overcap_answer(replica, w), _overcap_answer(replica, w + 1)])
    _run(replica)
    _run(replica)
    assert _recorded(replica)[0]["overcap_pending"] == 2
    # The owner's real (in-sync) set: a normal comparison resets the counter.
    assert _run(replica)["status"] == "completed"
    assert "overcap_pending" not in _recorded(replica)[0]
    owner.set.append(_overcap_answer(replica, w + 2))
    assert _run(replica)["status"] == "pending"
    assert _recorded(replica)[0]["overcap_pending"] == 1
    assert _sync_tasks() == []


def test_overcap_with_owner_outbox_pending_waits(replica, owner):
    """Ruling P9: cursor at W but the owner's publisher lags: wait, count."""
    w = replica.watermark
    for _ in range(2):
        owner.set.append(_overcap_answer(replica, w, outbox_pending=True))
        result = _run(replica)
        assert result["status"] == "pending"
        assert result["error"] == "owner_outbox_pending"
    assert _recorded(replica)[0]["overcap_pending"] == 1
    assert _recorded(replica)[1] == NOW + timedelta(minutes=10)
    assert _bucket_paths(owner) == []
    assert _sync_tasks() == []


def test_overcap_without_outbox_flag_still_bootstraps(replica, owner):
    """An older owner omits outbox_pending: P7 behaviour is unchanged."""
    owner.set.append(_overcap_answer(replica, replica.watermark, outbox_pending=False))
    assert _run(replica)["status"] == "full_repair_queued"
    assert len(_sync_tasks()) == 1


@pytest.mark.parametrize(
    "prefix_lens",
    [{"track": 0}, {"track": 5}, {"track": -1}, {"track": "3"}, {"track": True}, []],
)
def test_invalid_owner_prefix_lens_fail(replica, owner, prefix_lens):
    owner.set.append(
        _overcap_answer(replica, replica.watermark, prefix_lens=prefix_lens)
    )
    result = _run(replica)
    assert result["status"] == "failed"
    assert result["error"] == "invalid_prefix_lens"
    assert _bucket_paths(owner) == []
    assert _sync_tasks() == []
    assert _recorded(replica)[1] == NOW + timedelta(hours=1)
