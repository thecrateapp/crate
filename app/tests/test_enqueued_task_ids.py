from __future__ import annotations

import json

import crate.actors as actors


class _FakeClient:
    def __init__(self, hashes: dict[str, list[bytes]]) -> None:
        self.hashes = hashes
        self.read: list[str] = []

    def hvals(self, key: str) -> list[bytes]:
        self.read.append(key)
        return self.hashes.get(key, [])


class _FakeBroker:
    namespace = "dramatiq"

    def __init__(self, client: _FakeClient) -> None:
        self.client = client


def _message(task_id: str) -> bytes:
    return json.dumps({"actor_name": "scan", "args": [task_id]}).encode()


def test_finds_queued_and_delayed_messages(monkeypatch):
    queue = actors.get_queue_for_task("scan")
    client = _FakeClient(
        {
            f"dramatiq:{queue}.msgs": [_message("a"), _message("x"), b"not json"],
            f"dramatiq:{queue}.DQ.msgs": [_message("b")],
        }
    )
    monkeypatch.setattr(actors.dramatiq, "get_broker", lambda: _FakeBroker(client))

    found = actors.enqueued_task_ids(
        [
            {"id": "a", "type": "scan"},
            {"id": "b", "type": "scan"},
            {"id": "c", "type": "scan"},
        ]
    )

    assert found == {"a", "b"}
    assert set(client.read) == {f"dramatiq:{queue}.msgs", f"dramatiq:{queue}.DQ.msgs"}


def test_returns_none_when_the_broker_cannot_be_read(monkeypatch):
    def broken():
        raise RuntimeError("redis down")

    monkeypatch.setattr(actors.dramatiq, "get_broker", broken)

    assert actors.enqueued_task_ids([{"id": "a", "type": "scan"}]) is None


def test_empty_input_reads_nothing(monkeypatch):
    monkeypatch.setattr(
        actors.dramatiq,
        "get_broker",
        lambda: (_ for _ in ()).throw(AssertionError("must not read the broker")),
    )

    assert actors.enqueued_task_ids([]) == set()
