"""The receiver's delta consumer is idempotent (FED4.1).

``apply_federation_delta_page`` skips items whose feed sequence is at or below
the stored ``last_applied_cursor`` (read under the fence lock) and items whose
revision and deletion state equal the stored row. Only rows that really
changed are written and queued as dirty sources; a replayed page is a no-op
and a no-change poll touches no item or dirty-source row.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from tests.conftest import approve_federation_node

LOCAL = {
    "node_uid": "22222222-2222-2222-2222-222222222222",
    "active_key_id": "key-local",
    "private_key_ref": "federation/keys/key-local.pem",
}
ENTITY_UID = "track-1"


@pytest.fixture
def peer(pg_db, monkeypatch):
    del pg_db
    from crate.db.repositories import (
        global_catalog_dirty_sources,
        tasks_mutations,
        tasks_shared,
    )
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )
    from crate.db.tx import transaction_scope

    monkeypatch.setattr(tasks_mutations, "dispatch_task", lambda *args: None)
    monkeypatch.setattr(tasks_shared, "publish_tasks_surface_signal", lambda: None)
    monkeypatch.setattr(tasks_shared, "_publish_task_transition_signal", lambda _: None)

    queued: list[tuple] = []
    real_enqueue = global_catalog_dirty_sources.enqueue_federated_dirty_source

    def spy_enqueue(entity_type, node_uid, remote_entity_uid, operation, **kwargs):
        queued.append((entity_type, remote_entity_uid, operation))
        return real_enqueue(
            entity_type, node_uid, remote_entity_uid, operation, **kwargs
        )

    monkeypatch.setattr(
        global_catalog_dirty_sources, "enqueue_federated_dirty_source", spy_enqueue
    )
    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
    generation = begin_catalog_sync_session(node_uid)
    return {"uid": node_uid, "generation": generation, "queued": queued}


def _item(
    sequence: int,
    revision: str,
    *,
    operation: str = "upsert",
    uid: str = ENTITY_UID,
) -> dict[str, Any]:
    return {
        "sequence": sequence,
        "entity_type": "track",
        "remote_entity_uid": uid,
        "operation": operation,
        "payload_revision": revision,
        "payload": {"title": f"Title {revision}", "artist": "High Vis"},
    }


def _apply(peer, items, *, cursor: str, last_sequence: int | None = None):
    from crate.db.jobs.global_catalog_reconciliation import apply_federation_delta_page

    return apply_federation_delta_page(
        node_uid=peer["uid"],
        items=items,
        next_cursor=cursor,
        last_sequence=last_sequence,
        sync_generation=peer["generation"],
    )


def _row(peer, uid: str = ENTITY_UID) -> dict[str, Any]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return dict(
            session.execute(
                text(
                    "SELECT remote_revision, deleted_at, indexed_at, title "
                    "FROM federation_catalog_items "
                    "WHERE node_uid = CAST(:uid AS uuid) "
                    "AND entity_type = 'track' AND remote_entity_uid = :entity"
                ),
                {"uid": peer["uid"], "entity": uid},
            )
            .mappings()
            .one()
        )


def _dirty(peer, uid: str = ENTITY_UID) -> dict[str, Any]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return dict(
            session.execute(
                text(
                    "SELECT operation, source_revision, requested_at "
                    "FROM global_catalog_dirty_sources WHERE dedupe_key = :key"
                ),
                {"key": f"federated:{peer['uid']}:track:{uid}"},
            )
            .mappings()
            .one()
        )


def _cursor(peer) -> dict[str, Any]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return dict(
            session.execute(
                text(
                    "SELECT * FROM federation_catalog_cursors "
                    "WHERE node_uid = CAST(:uid AS uuid)"
                ),
                {"uid": peer["uid"]},
            )
            .mappings()
            .one()
        )


def _table_snapshot() -> dict[str, list]:
    """Every item and dirty-source row, as JSON, in a stable order."""
    from crate.db.tx import read_scope

    with read_scope() as session:
        return {
            table: list(
                session.execute(
                    text(
                        f"SELECT to_jsonb(t) FROM {table} t "  # noqa: S608
                        "ORDER BY to_jsonb(t)::text"
                    )
                ).scalars()
            )
            for table in ("federation_catalog_items", "global_catalog_dirty_sources")
        }


def test_a_b_a_applies_each_state_once(peer):
    pages = [(1, "rev-a"), (2, "rev-b"), (3, "rev-a")]
    for sequence, revision in pages:
        before = len(peer["queued"])
        result = _apply(peer, [_item(sequence, revision)], cursor=f"c{sequence}")
        assert result["applied"] == 1
        assert _row(peer)["remote_revision"] == revision
        assert peer["queued"][before:] == [("track", ENTITY_UID, "upsert")]
        assert _dirty(peer)["source_revision"] == revision

    dirty_before = _dirty(peer)
    indexed_before = _row(peer)["indexed_at"]
    result = _apply(peer, [_item(3, "rev-a")], cursor="c3")

    assert result["applied"] == 0
    assert result["skipped"] == 1
    assert len(peer["queued"]) == 3
    assert _dirty(peer) == dirty_before
    assert _row(peer)["indexed_at"] == indexed_before


def test_delete_restore_delete_tracks_state_and_dirty_operation(peer):
    _apply(peer, [_item(1, "rev-a")], cursor="c1")
    peer["queued"].clear()

    _apply(peer, [_item(2, "rev-a", operation="delete")], cursor="c2")
    assert _row(peer)["deleted_at"] is not None
    assert _dirty(peer)["operation"] == "delete"

    _apply(peer, [_item(3, "rev-a", operation="restore")], cursor="c3")
    assert _row(peer)["deleted_at"] is None
    assert _dirty(peer)["operation"] == "upsert"

    _apply(peer, [_item(4, "rev-a", operation="delete")], cursor="c4")
    assert _row(peer)["deleted_at"] is not None
    assert _dirty(peer)["operation"] == "delete"

    assert [operation for *_, operation in peer["queued"]] == [
        "delete",
        "upsert",
        "delete",
    ]

    # A hide of an already deleted row with the same revision changes nothing.
    indexed_before = _row(peer)["indexed_at"]
    result = _apply(peer, [_item(5, "rev-a", operation="hide")], cursor="c5")
    assert result == {"applied": 0, "skipped": 1, "last_sequence": 5}
    assert _row(peer)["indexed_at"] == indexed_before
    assert len(peer["queued"]) == 3


def test_replayed_page_is_a_no_op(peer):
    page1 = [_item(1, "rev-a"), _item(2, "rev-x", uid="track-2")]
    page2 = [_item(3, "rev-b"), _item(4, "rev-y", uid="track-2")]
    _apply(peer, page1, cursor="c-page1", last_sequence=2)
    _apply(peer, page2, cursor="c-page2", last_sequence=4)
    rows_before = (_row(peer), _row(peer, "track-2"))
    dirty_before = (_dirty(peer), _dirty(peer, "track-2"))
    queued_before = len(peer["queued"])

    result = _apply(peer, page1, cursor="c-page1", last_sequence=2)

    assert result["applied"] == 0
    assert result["skipped"] == len(page1)
    assert (_row(peer), _row(peer, "track-2")) == rows_before
    assert rows_before[0]["remote_revision"] == "rev-b"
    assert (_dirty(peer), _dirty(peer, "track-2")) == dirty_before
    assert len(peer["queued"]) == queued_before
    cursor = _cursor(peer)
    assert cursor["last_applied_cursor"] == 4
    assert cursor["cursor"] == "c-page2"


def test_items_after_a_skipped_item_in_the_same_page_still_apply(peer):
    _apply(peer, [_item(1, "rev-a"), _item(2, "rev-x", uid="track-2")], cursor="c2")
    peer["queued"].clear()

    # An overlapping page: seq 2 was applied, seq 3 is new.
    result = _apply(
        peer,
        [_item(2, "rev-x", uid="track-2"), _item(3, "rev-b")],
        cursor="c3",
    )

    assert result == {"applied": 1, "skipped": 1, "last_sequence": 3}
    assert _row(peer)["remote_revision"] == "rev-b"
    assert peer["queued"] == [("track", ENTITY_UID, "upsert")]
    assert _cursor(peer)["last_applied_cursor"] == 3


def test_unchanged_revision_is_skipped(peer):
    _apply(peer, [_item(1, "rev-a")], cursor="c1")
    indexed_before = _row(peer)["indexed_at"]
    dirty_before = _dirty(peer)
    queued_before = len(peer["queued"])

    result = _apply(peer, [_item(2, "rev-a")], cursor="c2")

    assert result == {"applied": 0, "skipped": 1, "last_sequence": 2}
    assert _row(peer)["indexed_at"] == indexed_before
    assert _dirty(peer) == dirty_before
    assert len(peer["queued"]) == queued_before
    # The checkpoint still moves forward past the skipped item.
    cursor = _cursor(peer)
    assert cursor["last_applied_cursor"] == 2
    assert cursor["cursor"] == "c2"


def test_no_change_poll_creates_no_item_or_dirty_writes(peer, monkeypatch):
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )
    from crate.worker_handlers import federation

    current_cursor = "delta-" + "x" * 50
    _apply(peer, [_item(1, "rev-a")], cursor=current_cursor, last_sequence=1)

    paths: list[str] = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "items": [],
                "next_cursor": current_cursor,
                "scanned_sequence": 1,
                "has_more": False,
            }

    def fake_get(**kwargs):
        paths.append(kwargs["path"])
        return Response()

    monkeypatch.setattr("crate.federation.client.federated_get", fake_get)
    monkeypatch.setattr(
        "crate.federation.snapshot_import.fetch_snapshot_manifest",
        lambda *_a, **_k: pytest.fail("a no-change poll fetched a snapshot"),
    )
    monkeypatch.setattr(
        "crate.db.repositories.federation_manifest_import.apply_federation_manifest_page",
        lambda **_k: pytest.fail("a no-change poll ran a manifest page"),
    )
    before = _table_snapshot()
    queued_before = len(peer["queued"])

    for _ in range(2):
        generation = begin_catalog_sync_session(peer["uid"])
        result = federation._sync_peer_catalog_delta(
            peer={"node_uid": peer["uid"], "api_base_url": "https://peer.invalid"},
            local_node=LOCAL,
            cursor=current_cursor,
            page_size=500,
            sync_generation=generation,
        )
        assert result["status"] == "completed"
        assert result["synced"] == 0

    assert _table_snapshot() == before
    assert len(peer["queued"]) == queued_before
    assert len(paths) == 2
    assert all(path.startswith("/api/federation/v1/catalog/delta?") for path in paths)
    cursor = _cursor(peer)
    assert cursor["cursor"] == current_cursor
    assert cursor["last_applied_cursor"] == 1
