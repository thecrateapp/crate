"""Receiver bootstraps a full replica from the owner's snapshot (FED3, Task 7).

The fake owner is a monkeypatched ``federated_get`` (snapshot manifest, legacy
manifest and delta routes) plus a monkeypatched ``download_block``; the
receiver side (fence, import rows, source index, cursor) is real PostgreSQL.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import text

from crate.federation.snapshot_format import (
    SnapshotPending,
    SnapshotScopeChanged,
    block_digest,
    encode_block,
)
from tests.conftest import approve_federation_node

LOCAL = {
    "node_uid": "22222222-2222-2222-2222-222222222222",
    "active_key_id": "key-local",
    "private_key_ref": "federation/keys/key-local.pem",
}
SNAPSHOT_PATH = "/api/federation/v1/catalog/snapshot"
MANIFEST_PATH = "/api/federation/v1/catalog/manifest"
DELTA_PATH = "/api/federation/v1/catalog/delta"


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self.payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


def _artist(uid: str, title: str | None = None) -> dict:
    return {"entity_type": "artist", "remote_entity_uid": uid, "title": title or uid}


def _snapshot(blocks: list[list[dict]], *, watermark: int = 100, schema_version=1):
    generation_uid = str(uuid.uuid4())
    encoded = [encode_block(items) for items in blocks]
    manifest = {
        "contract": "crate.federation.snapshot/1",
        "schema_version": schema_version,
        "sender": {"node_uid": str(uuid.uuid4())},
        "scope_digest": "scope-digest",
        "generation_uid": generation_uid,
        "watermark": watermark,
        "created_at": "2026-11-27T10:00:00+00:00",
        "total_items": sum(len(items) for items in blocks),
        "block_items": 5000,
        "delta_cursor": f"delta-cursor-{watermark}-" + "x" * 48,
        "blocks": [
            {
                "index": index,
                "items": len(items),
                "bytes": len(data),
                "sha256": block_digest(data),
                "token": f"secret-token-{index}",
            }
            for index, (items, data) in enumerate(zip(blocks, encoded, strict=True))
        ],
    }
    return manifest, dict(enumerate(encoded))


@pytest.fixture
def owner(pg_db, monkeypatch):
    """A real receiver peer row plus a scripted fake owner."""
    del pg_db
    from crate.db.repositories import federation as federation_repo
    from crate.db.repositories import tasks_mutations, tasks_shared
    from crate.db.tx import transaction_scope
    from crate.federation import snapshot_import
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(tasks_mutations, "dispatch_task", lambda *args: None)
    monkeypatch.setattr(tasks_shared, "publish_tasks_surface_signal", lambda: None)
    monkeypatch.setattr(tasks_shared, "_publish_task_transition_signal", lambda _: None)
    for name in ("emit_catalog_sync_completed", "emit_catalog_sync_failed"):
        monkeypatch.setattr(f"crate.federation.events.{name}", lambda *_a, **_k: None)
    monkeypatch.setattr(handlers.repo, "get_local_node", lambda: dict(LOCAL))

    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)

    state = SimpleNamespace(
        uid=node_uid,
        snapshot=[],  # scripted answers to GET /catalog/snapshot
        manifest=[],  # scripted answers to GET /catalog/manifest
        delta=[],  # scripted answers to GET /catalog/delta (default: empty page)
        blocks={},  # generation_uid -> {index: bytes}
        block_errors={},  # (generation_uid, index) -> [exception, ...]
        paths=[],
        downloads=[],
        sleeps=[],
    )

    def federated_get(**kwargs):
        path = kwargs["path"]
        state.paths.append(path)
        route = urlsplit(path).path
        if route == SNAPSHOT_PATH:
            assert state.snapshot, "unexpected snapshot manifest request"
            answer = state.snapshot.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if route == MANIFEST_PATH:
            assert state.manifest, "unexpected manifest request"
            return state.manifest.pop(0)
        if route == DELTA_PATH:
            if state.delta:
                return state.delta.pop(0)
            return FakeResponse(
                200,
                {
                    "items": [],
                    "next_cursor": "delta-next-" + "y" * 48,
                    "scanned_sequence": 10_000,
                    "has_more": False,
                },
            )
        raise AssertionError(f"unexpected path {path}")

    def download_block(peer, local_node, block, *, generation_uid):
        assert str(peer["node_uid"]) == node_uid
        assert local_node["node_uid"] == LOCAL["node_uid"]
        index = int(block["index"])
        state.downloads.append((generation_uid, index))
        errors = state.block_errors.get((generation_uid, index))
        if errors:
            raise errors.pop(0)
        return state.blocks[generation_uid][index]

    monkeypatch.setattr("crate.federation.client.federated_get", federated_get)
    monkeypatch.setattr(snapshot_import, "download_block", download_block)
    monkeypatch.setattr(snapshot_import, "_sleep", state.sleeps.append)

    def serve(manifest, encoded):
        state.blocks[manifest["generation_uid"]] = encoded
        state.snapshot.append(FakeResponse(200, manifest))

    def peer():
        return federation_repo.get_peer(node_uid)

    def generation():
        from crate.db.repositories.federation_catalog_fence import (
            begin_catalog_sync_session,
        )

        return begin_catalog_sync_session(node_uid)

    state.serve = serve
    state.peer = peer
    state.generation = generation

    def sync(pending_deadline=None, **params):
        return handlers._sync_single_peer_catalog(
            node_uid, params, pending_deadline=pending_deadline
        )

    state.sync = sync
    return state


def _items(node_uid) -> dict[str, dict]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT remote_entity_uid, title, deleted_at "
                "FROM federation_catalog_items WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        ).mappings()
        return {row["remote_entity_uid"]: dict(row) for row in rows}


def _imports(node_uid) -> dict[str, dict]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT generation_uid::text AS generation_uid, status, next_block "
                "FROM federation_snapshot_imports "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        ).mappings()
        return {row["generation_uid"]: dict(row) for row in rows}


def _cursor(node_uid) -> dict:
    from crate.db.repositories.federation_catalog import get_cursor

    return get_cursor(node_uid) or {}


def _manifest_page(uid: str, *, sequence: int = 50) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "revision": "rev-1",
            "items": [{"entity_type": "artist", "entity_uid": uid, "title": uid}],
            "has_more": False,
            "snapshot_cursor": "manifest-snapshot-" + "z" * 48,
            "snapshot_sequence": sequence,
        },
    )


def _routes(paths: list[str]) -> list[str]:
    return [urlsplit(path).path for path in paths]


# ── Bootstrap from the snapshot, then catch up with deltas ────────────────


def test_snapshot_bootstrap_publishes_then_catches_up_with_deltas(owner):
    blocks = [[_artist("a-1", "Radiohead"), _artist("a-2")], [_artist("a-3")]]
    manifest, encoded = _snapshot(blocks, watermark=321)
    owner.serve(manifest, encoded)

    result = owner.sync()

    assert result["status"] == "completed"
    assert result["mode"] == "snapshot"
    assert result["synced"] == 3
    assert result["generation_uid"] == manifest["generation_uid"]
    assert set(_items(owner.uid)) == {"a-1", "a-2", "a-3"}
    assert _imports(owner.uid)[manifest["generation_uid"]]["status"] == "published"
    assert _routes(owner.paths) == [SNAPSHOT_PATH, DELTA_PATH]
    delta_query = parse_qs(urlsplit(owner.paths[1]).query)
    assert delta_query["cursor"] == [manifest["delta_cursor"]]
    assert MANIFEST_PATH not in _routes(owner.paths)
    cursor = _cursor(owner.uid)
    assert cursor["cursor"] == "delta-next-" + "y" * 48
    assert int(cursor["last_applied_cursor"]) == 10_000


def test_unsupported_peer_falls_back_to_manifest(owner):
    owner.snapshot.append(FakeResponse(404, {"detail": "Not Found"}))
    owner.manifest.append(_manifest_page("legacy-artist"))

    result = owner.sync()

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert _routes(owner.paths) == [SNAPSHOT_PATH, MANIFEST_PATH, DELTA_PATH]
    assert set(_items(owner.uid)) == {"legacy-artist"}
    assert _imports(owner.uid) == {}
    assert owner.downloads == []


@pytest.mark.parametrize(
    "response",
    [
        FakeResponse(404, {"detail": "Not Found"}),
        FakeResponse(404, {"code": "not_found"}),
        FakeResponse(403, {"detail": "capability_denied"}),
        FakeResponse(405, {"detail": "Method Not Allowed"}),
        FakeResponse(200, {"revision": "legacy", "items": []}),
    ],
)
def test_fetch_snapshot_manifest_reports_unsupported_peers(monkeypatch, response):
    from crate.federation.snapshot_import import fetch_snapshot_manifest

    monkeypatch.setattr(
        "crate.federation.client.federated_get", lambda **_kwargs: response
    )
    peer = {"node_uid": "peer", "api_base_url": "https://peer.invalid"}

    assert fetch_snapshot_manifest(peer, LOCAL) is None


def test_fetch_snapshot_manifest_rejects_newer_schema_and_raises_pending(monkeypatch):
    from crate.federation.snapshot_import import fetch_snapshot_manifest

    peer = {"node_uid": "peer", "api_base_url": "https://peer.invalid"}
    newer, _ = _snapshot([[_artist("a")]], schema_version=2)
    current, _ = _snapshot([[_artist("a")]])
    answers = [
        FakeResponse(200, newer),
        FakeResponse(404, {"code": "snapshot_pending", "message": "building"}),
        FakeResponse(200, current),
    ]
    monkeypatch.setattr(
        "crate.federation.client.federated_get", lambda **_kwargs: answers.pop(0)
    )

    assert fetch_snapshot_manifest(peer, LOCAL) is None
    with pytest.raises(SnapshotPending):
        fetch_snapshot_manifest(peer, LOCAL)
    assert fetch_snapshot_manifest(peer, LOCAL) == current


def test_pending_snapshot_polls_then_imports(owner):
    from crate.federation.snapshot_import import SNAPSHOT_PENDING_POLL_S

    pending = FakeResponse(404, {"code": "snapshot_pending", "message": "building"})
    owner.snapshot.extend([pending, pending])
    manifest, encoded = _snapshot([[_artist("a-1")]], watermark=7)
    owner.serve(manifest, encoded)

    result = owner.sync()

    assert result["status"] == "completed"
    assert result["mode"] == "snapshot"
    assert owner.sleeps == [SNAPSHOT_PENDING_POLL_S, SNAPSHOT_PENDING_POLL_S]
    assert set(_items(owner.uid)) == {"a-1"}


def test_pending_snapshot_falls_back_to_manifest_after_the_poll_budget(owner):
    """R15: a scope the owner never builds must not strand the receiver."""
    from crate.federation.snapshot_import import (
        SNAPSHOT_PENDING_MAX_S,
        SNAPSHOT_PENDING_POLL_S,
    )

    polls = SNAPSHOT_PENDING_MAX_S // SNAPSHOT_PENDING_POLL_S
    pending = FakeResponse(404, {"code": "snapshot_pending", "message": "building"})
    owner.snapshot.extend([pending] * (polls + 1))
    owner.manifest.append(_manifest_page("legacy-artist"))

    result = owner.sync()

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert len(owner.sleeps) == polls
    assert owner.snapshot == []
    assert _routes(owner.paths)[-2:] == [MANIFEST_PATH, DELTA_PATH]
    assert set(_items(owner.uid)) == {"legacy-artist"}
    assert _imports(owner.uid) == {}


def test_spent_run_budget_falls_back_without_sleeping(owner):
    from crate.federation import snapshot_import

    pending = FakeResponse(404, {"code": "snapshot_pending", "message": "building"})
    owner.snapshot.append(pending)
    owner.manifest.append(_manifest_page("legacy-artist"))
    # An earlier peer of this catalog-sync run already spent the budget.
    deadline = snapshot_import._monotonic() - 1

    result = owner.sync(pending_deadline=deadline)

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert owner.sleeps == []
    assert _routes(owner.paths) == [SNAPSHOT_PATH, MANIFEST_PATH, DELTA_PATH]


def test_run_budget_cuts_the_pending_wait_short(owner, monkeypatch):
    from crate.federation import snapshot_import
    from crate.federation.snapshot_import import (
        SNAPSHOT_PENDING_POLL_S,
        run_snapshot_bootstrap,
    )

    clock = [1000.0]
    monkeypatch.setattr(snapshot_import, "_monotonic", lambda: clock[0])

    def sleep(seconds):
        owner.sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(snapshot_import, "_sleep", sleep)
    pending = FakeResponse(404, {"code": "snapshot_pending", "message": "building"})
    owner.snapshot.extend([pending] * 4)

    result = run_snapshot_bootstrap(
        owner.peer(),
        LOCAL,
        sync_generation=owner.generation(),
        should_stop=lambda: False,
        pending_deadline=clock[0] + 2 * SNAPSHOT_PENDING_POLL_S,
    )

    assert result == {"status": "unsupported", "reason": "pending"}
    assert owner.sleeps == [SNAPSHOT_PENDING_POLL_S, SNAPSHOT_PENDING_POLL_S]


def test_catalog_sync_run_shares_one_pending_budget_across_peers(monkeypatch):
    from crate.federation import snapshot_import
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(snapshot_import, "_monotonic", lambda: 500.0)
    monkeypatch.setattr(
        handlers.repo,
        "list_peers",
        lambda trust_state=None: [
            {"node_uid": "p1", "disabled_at": None},
            {"node_uid": "p2", "disabled_at": None},
        ],
    )
    monkeypatch.setattr(handlers, "emit_progress", lambda *_a, **_k: None)
    seen: list[tuple[str, float | None]] = []

    def sync_one(node_uid, params, **kwargs):
        seen.append((node_uid, kwargs.get("pending_deadline")))
        return {"status": "completed", "synced": 0}

    monkeypatch.setattr(handlers, "_sync_single_peer_catalog", sync_one)

    handlers._handle_catalog_sync("task-1", {}, {})

    deadline = 500.0 + snapshot_import.SNAPSHOT_PENDING_RUN_BUDGET_S
    assert seen == [("p1", deadline), ("p2", deadline)]


def test_scope_change_restarts_bootstrap_once(owner):
    first, first_blocks = _snapshot([[_artist("a-1")], [_artist("a-2")]], watermark=10)
    second, second_blocks = _snapshot([[_artist("a-1")]], watermark=12)
    owner.serve(first, first_blocks)
    owner.serve(second, second_blocks)
    owner.block_errors[(first["generation_uid"], 1)] = [
        SnapshotScopeChanged("grant changed")
    ]

    result = owner.sync()

    assert result["status"] == "completed"
    assert result["generation_uid"] == second["generation_uid"]
    imports = _imports(owner.uid)
    assert imports[first["generation_uid"]]["status"] == "failed"
    assert imports[second["generation_uid"]]["status"] == "published"
    # Nothing from the abandoned scope leaks: a-2 was never applied.
    assert set(_items(owner.uid)) == {"a-1"}
    assert _items(owner.uid)["a-1"]["deleted_at"] is None


def test_second_scope_change_fails_and_leaves_the_cursor_untouched(owner):
    from crate.federation.snapshot_import import run_snapshot_bootstrap

    first, first_blocks = _snapshot([[_artist("a-1")]], watermark=10)
    second, second_blocks = _snapshot([[_artist("a-1")]], watermark=12)
    owner.serve(first, first_blocks)
    owner.serve(second, second_blocks)
    for manifest in (first, second):
        owner.block_errors[(manifest["generation_uid"], 0)] = [
            SnapshotScopeChanged("grant changed")
        ]
    before = _cursor(owner.uid)

    result = run_snapshot_bootstrap(
        owner.peer(),
        LOCAL,
        sync_generation=owner.generation(),
        should_stop=lambda: False,
    )

    assert result["status"] == "failed"
    assert "scope" in result["error"]
    assert owner.snapshot == []
    imports = _imports(owner.uid)
    assert {row["status"] for row in imports.values()} == {"failed"}
    after = _cursor(owner.uid)
    assert after.get("cursor") == before.get("cursor")
    assert after.get("last_applied_cursor") == before.get("last_applied_cursor")
    assert _items(owner.uid) == {}


def test_second_scope_change_records_a_failed_sync(owner):
    first, first_blocks = _snapshot([[_artist("a-1")]], watermark=10)
    second, second_blocks = _snapshot([[_artist("a-1")]], watermark=12)
    owner.serve(first, first_blocks)
    owner.serve(second, second_blocks)
    for manifest in (first, second):
        owner.block_errors[(manifest["generation_uid"], 0)] = [
            SnapshotScopeChanged("grant changed")
        ]

    result = owner.sync()

    assert result["status"] == "failed"
    assert result["phase"] == "snapshot"
    assert MANIFEST_PATH not in _routes(owner.paths)


def test_second_retirement_falls_back_to_the_manifest(owner):
    """R16: a generation retired twice in one run (for example a ready row
    whose files are gone) must not end the run as failed."""
    from crate.federation.snapshot_format import SnapshotRetired

    first, first_blocks = _snapshot([[_artist("a-1")]], watermark=10)
    second, second_blocks = _snapshot([[_artist("a-1")]], watermark=12)
    owner.serve(first, first_blocks)
    owner.serve(second, second_blocks)
    for manifest in (first, second):
        owner.block_errors[(manifest["generation_uid"], 0)] = [
            SnapshotRetired("generation retired")
        ]
    owner.manifest.append(_manifest_page("legacy-artist"))

    result = owner.sync()

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert owner.snapshot == []
    assert _routes(owner.paths) == [
        SNAPSHOT_PATH,
        SNAPSHOT_PATH,
        MANIFEST_PATH,
        DELTA_PATH,
    ]
    imports = _imports(owner.uid)
    assert {row["status"] for row in imports.values()} == {"failed"}
    assert set(_items(owner.uid)) == {"legacy-artist"}


def test_should_stop_leaves_import_resumable(owner):
    from crate.federation.snapshot_import import run_snapshot_bootstrap

    blocks = [[_artist("a-1")], [_artist("a-2")], [_artist("a-3")]]
    manifest, encoded = _snapshot(blocks, watermark=40)
    owner.serve(manifest, encoded)
    checks = iter([False, True])

    stopped = run_snapshot_bootstrap(
        owner.peer(),
        LOCAL,
        sync_generation=owner.generation(),
        should_stop=lambda: next(checks),
    )

    assert stopped["status"] == "stopped"
    row = _imports(owner.uid)[manifest["generation_uid"]]
    assert row["status"] == "importing"
    assert row["next_block"] == 1
    assert owner.downloads == [(manifest["generation_uid"], 0)]

    owner.downloads.clear()
    owner.serve(manifest, encoded)
    resumed = run_snapshot_bootstrap(
        owner.peer(),
        LOCAL,
        sync_generation=owner.generation(),
        should_stop=lambda: False,
    )

    assert resumed["status"] == "published"
    assert resumed["delta_cursor"] == manifest["delta_cursor"]
    assert resumed["watermark"] == 40
    assert resumed["items"] == 3
    assert owner.downloads == [
        (manifest["generation_uid"], 1),
        (manifest["generation_uid"], 2),
    ]


def test_should_stop_aborts_pending_polling(owner):
    from crate.federation.snapshot_import import run_snapshot_bootstrap

    owner.snapshot.append(
        FakeResponse(404, {"code": "snapshot_pending", "message": "building"})
    )

    result = run_snapshot_bootstrap(
        owner.peer(),
        LOCAL,
        sync_generation=owner.generation(),
        should_stop=lambda: True,
    )

    assert result["status"] == "stopped"
    assert owner.sleeps == []


def test_force_manifest_skips_snapshot(owner):
    owner.manifest.append(_manifest_page("legacy-artist"))

    result = owner.sync(force_manifest=True)

    assert result["status"] == "completed"
    assert SNAPSHOT_PATH not in _routes(owner.paths)
    assert _routes(owner.paths) == [MANIFEST_PATH, DELTA_PATH]


def test_superseded_snapshot_falls_back_to_manifest(owner):
    from crate.db.repositories.federation_catalog import upsert_cursor

    upsert_cursor(
        owner.uid,
        "opaque-" + "c" * 48,
        last_applied_cursor=500,
        sync_generation=owner.generation(),
    )
    manifest, encoded = _snapshot([[_artist("a-1")]], watermark=100)
    owner.serve(manifest, encoded)
    owner.manifest.append(_manifest_page("legacy-artist", sequence=600))

    result = owner.sync(force_full=True)

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert _routes(owner.paths) == [SNAPSHOT_PATH, MANIFEST_PATH, DELTA_PATH]
    assert owner.downloads == []
    assert "a-1" not in _items(owner.uid)


def test_rejected_block_fails_the_import_and_falls_back_to_manifest(owner):
    manifest, encoded = _snapshot([[_artist("a-1")]], watermark=10)
    encoded[0] = encoded[0][:-4] + b"oops"
    owner.serve(manifest, encoded)
    owner.manifest.append(_manifest_page("legacy-artist"))

    result = owner.sync()

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert _imports(owner.uid)[manifest["generation_uid"]]["status"] == "failed"
    # The corrupt block was downloaded twice (one retry) before giving up.
    assert owner.downloads == [(manifest["generation_uid"], 0)] * 2
    assert set(_items(owner.uid)) == {"legacy-artist"}


def test_block_http_failure_never_leaks_the_token_and_stays_resumable(owner):
    manifest, encoded = _snapshot([[_artist("a-1")]], watermark=10)
    owner.serve(manifest, encoded)
    token = manifest["blocks"][0]["token"]
    request = httpx.Request(
        "GET",
        f"https://peer.invalid/api/federation/v1/catalog/snapshot/blocks/g/0?token={token}",
    )
    owner.block_errors[(manifest["generation_uid"], 0)] = [
        httpx.HTTPStatusError(
            f"Client error '403 Forbidden' for url '{request.url}'",
            request=request,
            response=httpx.Response(403, request=request),
        )
    ]

    result = owner.sync()

    assert result["status"] == "failed"
    assert token not in result["error"]
    assert token not in str(_cursor(owner.uid).get("last_error") or "")
    assert _imports(owner.uid)[manifest["generation_uid"]]["status"] == "importing"


# ── Fix round 1 ───────────────────────────────────────────────────────────


def test_force_full_repairs_through_the_manifest_when_already_published(owner):
    from crate.db.queries.federation_snapshot_import import get_snapshot_import

    manifest, encoded = _snapshot([[_artist("a-1")]], watermark=10_000)
    owner.serve(manifest, encoded)
    first = owner.sync()
    assert first["mode"] == "snapshot"
    # No owner changes since: the cursor sits exactly at the watermark.
    assert int(_cursor(owner.uid)["last_applied_cursor"]) == 10_000
    owner.paths.clear()
    owner.downloads.clear()
    owner.serve(manifest, encoded)
    owner.manifest.append(_manifest_page("repaired-artist", sequence=10_000))

    result = owner.sync(force_full=True)

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert _routes(owner.paths) == [SNAPSHOT_PATH, MANIFEST_PATH, DELTA_PATH]
    assert owner.downloads == []
    items = _items(owner.uid)
    assert items["repaired-artist"]["deleted_at"] is None
    # The manifest repair tombstoned what the owner no longer lists.
    assert items["a-1"]["deleted_at"] is not None
    row = get_snapshot_import(owner.uid, manifest["generation_uid"])
    assert row["status"] == "published"


def test_changed_generation_layout_fails_the_import_and_uses_the_manifest(owner):
    from crate.federation.snapshot_import import run_snapshot_bootstrap

    manifest, encoded = _snapshot([[_artist("a-1")], [_artist("a-2")]], watermark=10)
    owner.serve(manifest, encoded)
    stopped = run_snapshot_bootstrap(
        owner.peer(),
        LOCAL,
        sync_generation=owner.generation(),
        should_stop=iter([False, True]).__next__,
    )
    assert stopped["status"] == "stopped"
    assert _imports(owner.uid)[manifest["generation_uid"]]["status"] == "importing"
    changed = {**manifest, "total_items": 3}
    owner.snapshot.append(FakeResponse(200, changed))
    owner.manifest.append(_manifest_page("legacy-artist"))

    result = owner.sync()

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert _imports(owner.uid)[manifest["generation_uid"]]["status"] == "failed"
    assert _routes(owner.paths)[-2:] == [MANIFEST_PATH, DELTA_PATH]


def test_catch_up_410_after_publish_falls_through_to_the_manifest_once(owner):
    manifest, encoded = _snapshot([[_artist("a-1")]], watermark=10)
    owner.serve(manifest, encoded)
    owner.delta.append(FakeResponse(410, {"code": "cursor_expired"}))
    owner.manifest.append(_manifest_page("legacy-artist", sequence=900))

    result = owner.sync()

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    # One snapshot attempt, then the manifest bootstrap and its own catch-up.
    assert _routes(owner.paths) == [
        SNAPSHOT_PATH,
        DELTA_PATH,
        MANIFEST_PATH,
        DELTA_PATH,
    ]
    assert owner.snapshot == []
    assert set(_items(owner.uid)) >= {"legacy-artist"}
    assert _cursor(owner.uid)["cursor"] == "delta-next-" + "y" * 48


@pytest.mark.parametrize(
    "answer",
    [
        FakeResponse(503, {"detail": "unavailable"}),
        FakeResponse(500, {}),
        httpx.ConnectError("connection refused"),
    ],
)
def test_broken_snapshot_endpoint_falls_back_to_the_manifest(owner, answer):
    owner.snapshot.append(answer)
    owner.manifest.append(_manifest_page("legacy-artist"))

    result = owner.sync()

    assert result["status"] == "completed"
    assert result.get("mode") != "snapshot"
    assert _routes(owner.paths) == [SNAPSHOT_PATH, MANIFEST_PATH, DELTA_PATH]
    assert set(_items(owner.uid)) == {"legacy-artist"}
