"""FED3.5: snapshot bootstrap end to end, plus the opt-in capacity measurement.

The owner builds a snapshot of its library in the same ``pg_db`` the approved
peer imports into, which mirrors the receiver's work without the HTTP hop; the
transfer phase is modelled from the measured bytes and block count.
CRATE_FEDERATION_SNAPSHOT_CAPACITY=1 enables the 1050/11000/140000 profile.
"""

from __future__ import annotations

import json
import os
import random
import time
import uuid
from pathlib import Path

import pytest

from crate.federation.snapshot_format import decode_block
from tests.conftest import approve_federation_node
from tests.load.federation_catalog_profile import _seed

# Laptop profile: 100 Mbit/s, 30 ms round trip per block request.
LAPTOP_MBIT_S = 100e6
LAPTOP_RTT_S = 0.030
SAMPLES = 20


@pytest.fixture
def snapshot_peer(pg_db, monkeypatch):
    del pg_db
    from crate.db.repositories import tasks_mutations, tasks_shared
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )
    from crate.db.tx import transaction_scope

    monkeypatch.setattr(tasks_mutations, "dispatch_task", lambda *_: None)
    monkeypatch.setattr(tasks_shared, "publish_tasks_surface_signal", lambda: None)
    monkeypatch.setattr(tasks_shared, "_publish_task_transition_signal", lambda _: None)
    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
    return {"uid": node_uid, "generation": begin_catalog_sync_session(node_uid)}


def _manifest(row, node_uid) -> dict:
    from crate.federation.catalog import encode_catalog_cursor
    from crate.federation.catalog_scope import catalog_scope_digest

    digest = catalog_scope_digest({})
    watermark = int(row["watermark"])
    return {
        "contract": row["contract"],
        "schema_version": int(row["schema_version"]),
        "sender": {"node_uid": str(uuid.uuid4())},
        "scope_digest": digest,
        "generation_uid": str(row["generation_uid"]),
        "watermark": watermark,
        "created_at": "2026-11-28T00:00:00+00:00",
        "total_items": int(row["total_items"]),
        "block_items": int(row["block_items"]),
        "delta_cursor": encode_catalog_cursor(
            peer_uid=node_uid,
            mode="delta",
            position={"sequence": watermark, "policy_digest": digest},
        ),
        "blocks": [
            {
                "index": int(b["index"]),
                "items": int(b["items"]),
                "bytes": int(b["bytes"]),
                "sha256": str(b["sha256"]),
                "token": "capacity-token",
            }
            for b in row["blocks"]
        ],
    }


def _digest_measures(node_uid: str) -> dict:
    """FED7: owner digest build, receiver digest and /catalog/integrity size.

    Not part of ``total_s``: digests are built on demand, not on the bootstrap path.
    """
    from crate.db.repositories.federation_integrity import local_bucket_digests
    from crate.federation.integrity import INTEGRITY_CONTRACT
    from crate.federation.integrity_builder import build_catalog_digest_set

    started = time.perf_counter()
    row = build_catalog_digest_set({}, True)
    digest_build_s = time.perf_counter() - started
    started = time.perf_counter()
    local = local_bucket_digests(node_uid, row["prefix_json"])
    local_digest_s = time.perf_counter() - started
    # The /catalog/integrity body, serialised as the route's JSONResponse does.
    body = {
        "contract": INTEGRITY_CONTRACT,
        "scope_digest": row["scope_digest"],
        "watermark": int(row["watermark"]),
        "built_at": row["built_at"].isoformat(),
        "total_items": int(row["total_items"]),
        "prefix_lens": row["prefix_json"],
        "buckets": row["buckets_json"],
    }
    return {
        "digest_build_s": digest_build_s,
        "local_digest_s": local_digest_s,
        "digest_set_bytes": len(
            json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        ),
        "digest_buckets": len(row["buckets_json"]),
        "digest_in_sync": local == row["buckets_json"],
    }


def _run(peer, artists, albums, tracks, tmp_path) -> dict:
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
        publish_snapshot_import,
    )
    from crate.db.queries.federation_source_index import (
        replica_ready_node_uids,
        search_source_index,
    )
    from crate.federation.snapshot_builder import build_catalog_snapshot

    run_id = uuid.uuid4().hex[:8]
    _seed(run_id, artists, albums, tracks)
    report: dict = {"fixture": {"artists": artists, "albums": albums, "tracks": tracks}}

    started = time.perf_counter()
    row = build_catalog_snapshot({}, True, root=tmp_path)
    report["generation_s"] = time.perf_counter() - started
    blocks = row["blocks"]
    total_bytes = sum(int(b["bytes"]) for b in blocks)
    report["blocks"] = len(blocks)
    report["total_bytes"] = total_bytes
    report["items"] = int(row["total_items"])
    assert report["items"] == artists + albums + tracks
    report["transfer_s"] = total_bytes * 8 / LAPTOP_MBIT_S + len(blocks) * LAPTOP_RTT_S

    manifest = _manifest(row, peer["uid"])
    track_titles: list[str] = []
    started = time.perf_counter()
    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    for meta in blocks:
        data = (tmp_path / row["storage_dir"] / meta["file"]).read_bytes()
        items = decode_block(data)
        track_titles.extend(i["title"] for i in items if i["entity_type"] == "track")
        apply_snapshot_block(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            block_index=int(meta["index"]),
            items=items,
            sync_generation=peer["generation"],
        )
    publish_snapshot_import(
        node_uid=peer["uid"],
        generation_uid=manifest["generation_uid"],
        sync_generation=peer["generation"],
    )
    report["import_s"] = time.perf_counter() - started

    sample_titles = random.Random(7).sample(track_titles, SAMPLES)
    started = time.perf_counter()
    assert peer["uid"] in replica_ready_node_uids([peer["uid"]])
    hits = 0
    for title in sample_titles:
        found = search_source_index(
            f"Federation Profile {run_id} {title}",
            node_uids=[peer["uid"]],
            limit_per_type=5,
        )
        hits += any(r["title"] == title and r["entity_type"] == "track" for r in found)
    report["search_available_s"] = time.perf_counter() - started
    report["search_hits"] = f"{hits}/{len(sample_titles)}"
    assert len(sample_titles) == SAMPLES
    assert hits == len(sample_titles), report
    report.update(_digest_measures(peer["uid"]))
    report["total_s"] = (
        report["generation_s"]
        + report["transfer_s"]
        + report["import_s"]
        + report["search_available_s"]
    )
    return report


def test_snapshot_bootstrap_end_to_end_small(snapshot_peer, tmp_path):
    report = _run(snapshot_peer, 50, 450, 1500, tmp_path)
    assert report["items"] == 2000
    assert report["search_hits"] == f"{SAMPLES}/{SAMPLES}"
    assert report["digest_in_sync"], report
    assert report["digest_set_bytes"] > 0


@pytest.mark.skipif(
    os.environ.get("CRATE_FEDERATION_SNAPSHOT_CAPACITY") != "1",
    reason="opt-in 1050/11000/140000 snapshot capacity profile",
)
def test_snapshot_bootstrap_capacity(snapshot_peer, tmp_path, request):
    report = _run(snapshot_peer, 1050, 11000, 140000, tmp_path)
    output = os.environ.get("CRATE_FEDERATION_BOOTSTRAP_REPORT")
    if output:
        Path(output).write_text(json.dumps(report, indent=2, default=str) + "\n")
    request.node.user_properties.append(("snapshot_capacity", report))
    print(json.dumps(report, indent=2, default=str))
    budget = os.environ.get("CRATE_FEDERATION_SNAPSHOT_BUDGET_S")
    if budget:
        assert report["total_s"] <= float(budget), report
