"""FED3: the maintenance task that keeps one ready generation per live scope."""

from __future__ import annotations

import os
import time
import uuid
from datetime import timedelta

import pytest

from crate import actors, scheduler, task_registry
from crate.db.jobs.federation_catalog_snapshots import record_catalog_snapshot
from crate.db.queries.federation_catalog_snapshots import (
    get_ready_catalog_snapshot,
    list_ready_catalog_snapshots,
)
from crate.federation import snapshot_builder
from crate.federation.catalog_scope import catalog_scope_digest
from crate.worker_handlers.federation import FEDERATION_TASK_HANDLERS

OPEN = {}
DENY_A = {"catalog_filter": {"deny_entity_uids": ["a"]}}


class _World:
    def __init__(self, monkeypatch, root):
        self.peers: dict[str, dict | None] = {}
        self.hwm = 10
        self.floor = 1
        self.builds = 0
        self.root = root
        monkeypatch.setattr(snapshot_builder, "snapshot_root", lambda: root)
        monkeypatch.setattr(
            snapshot_builder.repo,
            "list_peers",
            lambda trust_state=None: [
                {"node_uid": uid, "disabled_at": None} for uid in self.peers
            ],
        )
        monkeypatch.setattr(
            snapshot_builder,
            "peer_sync_policy",
            lambda peer, **_kwargs: (
                (self.peers[peer["node_uid"]], False)
                if self.peers[peer["node_uid"]] is not None
                else None
            ),
        )
        monkeypatch.setattr(
            snapshot_builder, "catalog_high_water_mark", lambda: self.hwm
        )
        monkeypatch.setattr(
            snapshot_builder, "catalog_retention_floor", lambda: self.floor
        )
        monkeypatch.setattr(snapshot_builder, "build_catalog_snapshot", self._build)

    def _build(self, policy, include_genres, **_):
        self.builds += 1
        generation = str(uuid.uuid4())
        (self.root / generation).mkdir(parents=True)
        (self.root / generation / "block-00000.ndjson.gz").write_bytes(b"x")
        row = {
            "generation_uid": generation,
            "scope_digest": catalog_scope_digest(policy),
            "contract": "crate.federation.snapshot/1",
            "schema_version": 1,
            "watermark": self.hwm,
            "total_items": 0,
            "block_items": 5000,
            "blocks": [{"index": 0, "file": "block-00000.ndjson.gz", "items": 0}],
            "storage_dir": generation,
            "status": "ready",
        }
        record_catalog_snapshot(row)
        return row


@pytest.fixture
def world(pg_db, monkeypatch, tmp_path):
    root = tmp_path / "snapshots"
    root.mkdir()
    return _World(monkeypatch, root)


def _age(path, seconds):
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_builds_missing_scope_once(world):
    world.peers["p1"] = OPEN
    first = snapshot_builder.refresh_catalog_snapshots()
    assert first["built"] == [catalog_scope_digest(OPEN)]
    assert world.builds == 1
    second = snapshot_builder.refresh_catalog_snapshots()
    assert second["built"] == []
    assert second["kept"] == [catalog_scope_digest(OPEN)]
    assert world.builds == 1


def test_rebuilds_when_watermark_below_retention_floor(world):
    world.peers["p1"] = OPEN
    snapshot_builder.refresh_catalog_snapshots()
    world.hwm, world.floor = 50, 40
    result = snapshot_builder.refresh_catalog_snapshots()
    assert result["built"] == [catalog_scope_digest(OPEN)]
    assert get_ready_catalog_snapshot(catalog_scope_digest(OPEN))["watermark"] == 50


def test_rebuilds_after_24h_only_if_head_moved(world):
    world.peers["p1"] = OPEN
    snapshot_builder.refresh_catalog_snapshots()
    created = get_ready_catalog_snapshot(catalog_scope_digest(OPEN))["created_at"]
    later = created + timedelta(hours=25)
    assert snapshot_builder.refresh_catalog_snapshots(now=later)["built"] == []
    world.hwm = 11
    assert (
        snapshot_builder.refresh_catalog_snapshots(now=created + timedelta(hours=1))[
            "built"
        ]
        == []
    )
    assert snapshot_builder.refresh_catalog_snapshots(now=later)["built"] == [
        catalog_scope_digest(OPEN)
    ]


def test_retires_beyond_two_and_deletes_their_files(world):
    world.peers["p1"] = OPEN
    digest = catalog_scope_digest(OPEN)
    for step in range(3):
        world.hwm, world.floor = 10 + step * 100, 10 + step * 100 + 50
        result = snapshot_builder.refresh_catalog_snapshots()
        assert result["built"] == [digest]
    rows = list_ready_catalog_snapshots()
    assert len(rows) == 2
    assert result["retired"] == 1
    on_disk = {p.name for p in world.root.iterdir()}
    assert on_disk == {r["storage_dir"] for r in rows}


def test_removes_scopes_no_peer_uses(world):
    world.peers["p1"] = OPEN
    world.peers["p2"] = DENY_A
    snapshot_builder.refresh_catalog_snapshots()
    assert len(list_ready_catalog_snapshots()) == 2
    del world.peers["p2"]
    result = snapshot_builder.refresh_catalog_snapshots()
    assert result["removed_scopes"] == 1
    rows = list_ready_catalog_snapshots()
    assert [r["scope_digest"] for r in rows] == [catalog_scope_digest(OPEN)]
    assert {p.name for p in world.root.iterdir()} == {rows[0]["storage_dir"]}


def test_serves_on_demand_peers_and_skips_ungranted_ones(world, monkeypatch):
    """R14: `replication` says how this node replicates that peer (receiver
    side); the owner serves every granted peer whatever that mode is."""
    world.peers["p1"] = OPEN
    world.peers["p2"] = DENY_A
    world.peers["p3"] = None
    real = snapshot_builder.repo.list_peers
    monkeypatch.setattr(
        snapshot_builder.repo,
        "list_peers",
        lambda trust_state=None: [
            {**p, "policy_json": {"replication": "on_demand"}}
            if p["node_uid"] == "p2"
            else p
            for p in real(trust_state=trust_state)
        ],
    )
    result = snapshot_builder.refresh_catalog_snapshots()
    assert sorted(result["built"]) == sorted(
        [catalog_scope_digest(OPEN), catalog_scope_digest(DENY_A)]
    )


def test_sweeps_orphan_directories(world):
    world.peers["p1"] = OPEN
    snapshot_builder.refresh_catalog_snapshots()
    live = get_ready_catalog_snapshot(catalog_scope_digest(OPEN))["storage_dir"]
    orphan = world.root / str(uuid.uuid4())
    orphan.mkdir()
    stale_tmp = world.root / f".tmp-{uuid.uuid4()}"
    stale_tmp.mkdir()
    _age(stale_tmp, 3 * 3600)
    fresh_tmp = world.root / f".tmp-{uuid.uuid4()}"
    fresh_tmp.mkdir()
    result = snapshot_builder.refresh_catalog_snapshots()
    assert result["swept"] == 2
    assert not orphan.exists()
    assert not stale_tmp.exists()
    assert fresh_tmp.exists()
    assert (world.root / live).exists()


def test_one_failing_scope_does_not_stop_the_others_or_cleanup(world, monkeypatch):
    """R15: a scope whose build raises is recorded and skipped; the other
    scopes still build and retire, removed scopes and orphans are cleaned,
    and the failing scope keeps its ready generation."""
    world.peers["p1"] = DENY_A
    world.peers["p2"] = OPEN
    world.peers["p3"] = {"catalog_filter": {"deny_entity_uids": ["gone"]}}
    snapshot_builder.refresh_catalog_snapshots()
    broken = catalog_scope_digest(DENY_A)
    kept_head = get_ready_catalog_snapshot(broken)
    del world.peers["p3"]
    orphan = world.root / str(uuid.uuid4())
    orphan.mkdir()
    world.hwm, world.floor = 50, 40  # every scope needs a rebuild
    real_build = world._build

    def build(policy, include_genres, **kwargs):
        if catalog_scope_digest(policy) == broken:
            raise RuntimeError("disk full")
        return real_build(policy, include_genres, **kwargs)

    monkeypatch.setattr(snapshot_builder, "build_catalog_snapshot", build)

    result = snapshot_builder.refresh_catalog_snapshots()

    assert result["failed"] == [broken]
    assert result["built"] == [catalog_scope_digest(OPEN)]
    assert result["removed_scopes"] == 1
    assert result["swept"] == 1
    assert not orphan.exists()
    head = get_ready_catalog_snapshot(broken)
    assert head["generation_uid"] == kept_head["generation_uid"]
    assert (world.root / head["storage_dir"]).exists()


def test_skips_the_run_while_another_refresh_holds_the_lock(world):
    """R16: the API and the scheduler may both enqueue a refresh; only one
    builds, retires or sweeps at a time."""
    from crate.db.jobs.federation_catalog_snapshots import (
        catalog_snapshot_refresh_lock,
    )

    world.peers["p1"] = OPEN
    orphan = world.root / str(uuid.uuid4())
    orphan.mkdir()
    with catalog_snapshot_refresh_lock() as acquired:
        assert acquired is True
        result = snapshot_builder.refresh_catalog_snapshots()
    assert result == {"skipped": "locked"}
    assert world.builds == 0
    assert orphan.exists()
    # Released: the next run builds.
    assert snapshot_builder.refresh_catalog_snapshots()["built"] == [
        catalog_scope_digest(OPEN)
    ]


@pytest.mark.parametrize("missing", ["directory", "block"])
def test_rebuilds_a_ready_generation_whose_files_are_missing(world, missing):
    import shutil

    world.peers["p1"] = OPEN
    digest = catalog_scope_digest(OPEN)
    snapshot_builder.refresh_catalog_snapshots()
    broken = get_ready_catalog_snapshot(digest)
    generation_dir = world.root / broken["storage_dir"]
    if missing == "directory":
        shutil.rmtree(generation_dir)
    else:
        (generation_dir / "block-00000.ndjson.gz").unlink()

    result = snapshot_builder.refresh_catalog_snapshots()

    assert result["built"] == [digest]
    head = get_ready_catalog_snapshot(digest)
    assert head["generation_uid"] != broken["generation_uid"]
    assert (world.root / head["storage_dir"] / "block-00000.ndjson.gz").exists()


def test_task_is_registered_and_scheduled():
    name = "federation_build_catalog_snapshots"
    assert actors.TASK_POOL_CONFIG[name] == actors.TaskPoolConfig(
        "maintenance", 3, 1800, 1
    )
    assert name in FEDERATION_TASK_HANDLERS
    assert name in task_registry.TASK_TYPES
    assert scheduler.DEFAULT_SCHEDULES[name] == 3600
    assert name in scheduler.FEDERATION_SCHEDULED_TASKS
