"""Streaming federated search: local results at once, remote within the window (FED1.4)."""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from crate.federation import search_fanout, search_stream
from crate.federation.search_fanout import FanoutSettings, MemoryFanoutCache, PeerAnswer
from crate.federation.search_stream import federated_search_events, sse_frame

LOCAL_NODE = {"node_uid": "local", "active_key_id": "k", "private_key_ref": "r"}
PEERS = [
    {"node_uid": "fast", "display_name": "Fast"},
    {"node_uid": "slow", "display_name": "Slow"},
    {"node_uid": "empty", "display_name": "Empty"},
]
QUICK = FanoutSettings(per_peer_timeout_s=0.3, deadline_s=0.4)
EMPTY = {"artists": [], "albums": [], "tracks": []}


def _remote_track(node_uid: str, title: str) -> dict:
    return {
        "origin": "remote",
        "node_uid": node_uid,
        "node_name": node_uid.title(),
        "remote_entity_uid": f"{node_uid}-{title}",
        "title": title,
        "artist": "Joy Division",
        "album": "Closer",
    }


@pytest.fixture
def peers(monkeypatch):
    def fake_query_peer(peer, query, limit, local_node, user, timeout_s):
        del query, limit, local_node, user, timeout_s
        if peer["node_uid"] == "slow":
            time.sleep(1.0)
        if peer["node_uid"] == "empty":
            return PeerAnswer(status="answered")
        return PeerAnswer(
            status="answered",
            results={**EMPTY, "tracks": [_remote_track(peer["node_uid"], "Isolation")]},
        )

    monkeypatch.setattr(search_fanout, "_query_peer", fake_query_peer)


def _events(
    local=EMPTY,
    *,
    query="joy division",
    user=None,
    peers=PEERS,
    node=LOCAL_NODE,
    replica_ready=lambda _uids: set(),
    search_replicas=None,
    stale=frozenset(),
):
    async def run():
        collected = []
        started = time.monotonic()
        async for name, payload in federated_search_events(
            query,
            limit=20,
            user=user if user is not None else {"id": 7},
            local_search=lambda: local,
            load_context=lambda: (node, peers),
            settings=QUICK,
            cache=MemoryFanoutCache(),
            stale_node_uids=lambda uids: {uid for uid in uids if uid in stale},
            summaries=lambda _uids: {},
            replica_ready=replica_ready,
            search_replicas=search_replicas or (lambda *_args, **_kwargs: []),
        ):
            collected.append((time.monotonic() - started, name, payload))
        return collected

    return asyncio.run(run())


def test_local_results_come_first_and_at_once(peers):
    local = {**EMPTY, "artists": [{"name": "Joy Division"}]}

    events = _events(local)

    at, name, payload = events[0]
    assert name == "local"
    assert payload == {"query": "joy division", "results": local}
    assert at < 0.1


def test_coverage_starts_searching_with_the_peer_count(peers):
    events = _events()

    _, name, payload = events[1]
    assert name == "coverage"
    assert payload["state"] == "searching"
    assert payload["reason"] == "few_local_results"
    assert payload["peers_total"] == 3
    assert payload["peers_answered"] == 0


def test_remote_results_stream_before_the_window_closes(peers):
    events = _events()

    remote = [(at, payload) for at, name, payload in events if name == "remote"]
    assert remote
    first_at, first = remote[0]
    assert first_at < 0.2
    assert [t["remote_entity_uid"] for t in first["results"]["tracks"]] == [
        "fast-Isolation"
    ]


def test_the_final_coverage_counts_every_peer(peers):
    events = _events()

    at, name, payload = events[-1]
    assert name == "done"
    coverage = payload["coverage"]
    assert coverage["state"] == "partial"
    assert coverage["peers_total"] == 3
    assert coverage["peers_answered"] == 2
    assert coverage["peers_timed_out"] == 1
    assert coverage["peers_failed"] == 0
    assert {peer["node_uid"]: peer["status"] for peer in coverage["peers"]} == {
        "fast": "answered",
        "slow": "timed_out",
        "empty": "answered",
    }
    assert at < QUICK.deadline_s + 0.2


def test_every_peer_answering_is_complete(peers):
    events = _events(peers=[PEERS[0], PEERS[2]])

    assert events[-1][2]["coverage"]["state"] == "complete"


def test_an_empty_network_answer_is_still_only_the_peers_that_answered(peers):
    events = _events(peers=[PEERS[2]])

    coverage = events[-1][2]["coverage"]
    assert coverage["state"] == "complete"
    assert coverage["peers_answered"] == 1
    assert not [name for _, name, _ in events if name == "remote"]


def test_enough_local_results_skip_the_network(peers):
    local = {**EMPTY, "tracks": [{"title": str(index)} for index in range(6)]}

    events = _events(local)

    assert [name for _, name, _ in events] == ["local", "done"]
    coverage = events[-1][2]["coverage"]
    assert coverage["state"] == "skipped"
    assert coverage["reason"] == "enough_local_results"
    assert coverage["peers_total"] == 0


def test_short_queries_stay_local(peers):
    events = _events(query="jo")

    assert events[-1][2]["coverage"]["reason"] == "query_too_short"


def test_without_a_local_node_the_network_is_unavailable(peers):
    events = _events(node=None)

    assert events[-1][2]["coverage"]["reason"] == "federation_unavailable"


def test_access_tokens_only_search_the_local_library(peers):
    events = _events(user={"id": 7, "auth_type": "access_token"})

    assert events[-1][2]["coverage"]["reason"] == "local_only"


def test_sse_frames_are_named_events_with_json_data():
    frame = sse_frame("remote", {"a": 1})

    assert frame == 'event: remote\ndata: {"a":1}\n\n'
    assert json.loads(frame.split("data: ", 1)[1]) == {"a": 1}


def test_the_endpoint_streams_server_sent_events(monkeypatch, peers):
    from crate.api import catalog

    monkeypatch.setattr(catalog, "_require_auth", lambda _request: {"id": 7})
    monkeypatch.setattr(catalog, "_catalog_mode", lambda _response: "global")
    monkeypatch.setattr(catalog, "search_global_catalog", lambda q, **kw: EMPTY)
    monkeypatch.setattr(search_stream, "_load_context", lambda: (LOCAL_NODE, PEERS[:1]))
    monkeypatch.setattr(search_stream, "_stale_replica_node_uids", lambda _uids: set())
    monkeypatch.setattr(search_stream, "_load_summaries", lambda _uids: {})
    monkeypatch.setattr(search_stream, "_replica_ready_node_uids", lambda _uids: set())
    monkeypatch.setattr(search_fanout, "DEFAULT_CACHE", MemoryFanoutCache())

    response = catalog.catalog_search_stream(object(), q="joy division", limit=20)

    assert response.media_type == "text/event-stream"
    assert response.headers["X-Accel-Buffering"] == "no"

    async def body():
        return "".join([chunk async for chunk in response.body_iterator])

    text = asyncio.run(body())
    names = [
        line.removeprefix("event: ")
        for line in text.splitlines()
        if line.startswith("event: ")
    ]
    assert names[0] == "local"
    assert names[-1] == "done"
    assert "remote" in names


def test_a_failure_before_the_fan_out_still_ends_with_done(peers):
    def broken_context():
        raise RuntimeError("database down")

    async def run():
        return [
            (name, payload)
            async for name, payload in federated_search_events(
                "joy division",
                limit=20,
                user={"id": 7},
                local_search=lambda: EMPTY,
                load_context=broken_context,
                settings=QUICK,
                cache=MemoryFanoutCache(),
            )
        ]

    events = asyncio.run(run())

    assert [name for name, _ in events] == ["local", "done"]
    assert events[-1][1]["coverage"]["reason"] == "federation_unavailable"


def test_a_failure_during_the_fan_out_ends_with_the_coverage_so_far(monkeypatch, peers):
    async def broken_stream(*args, **kwargs):
        yield search_fanout.PeerOutcome(
            node_uid="fast", node_name="Fast", status="answered"
        )
        raise RuntimeError("peer pool broke")

    monkeypatch.setattr(search_stream, "stream_peer_outcomes", broken_stream)

    events = _events()

    assert events[-1][1] == "done"
    coverage = events[-1][2]["coverage"]
    assert coverage["state"] == "partial"
    assert coverage["peers_answered"] == 1
    assert coverage["peers_timed_out"] == 2


# ── Replicated peers answer from the source index (FED3, Task 8) ─────────

REPLICA = {"node_uid": "replica", "display_name": "Replica"}


def _replica_row(node_uid: str, title: str = "Isolation") -> dict:
    return {
        "node_uid": node_uid,
        "remote_entity_uid": f"{node_uid}-{title}",
        "entity_type": "track",
        "title": title,
        "artist": "Joy Division",
        "album": "Closer",
        "year": "1980",
        "duration_seconds": 173,
        "track_number": 3,
        "disc_number": 1,
    }


def _never_live(monkeypatch, forbidden: set[str]) -> list[str]:
    asked: list[str] = []
    real = search_stream.stream_peer_outcomes

    async def guarded(query, peers, **kwargs):
        uids = [str(peer["node_uid"]) for peer in peers]
        assert not forbidden & set(uids), f"replica peer queried live: {uids}"
        asked.extend(uids)
        async for outcome in real(query, peers, **kwargs):
            yield outcome

    monkeypatch.setattr(search_stream, "stream_peer_outcomes", guarded)
    return asked


def test_replica_peer_answers_without_fanout(monkeypatch, peers):
    asked = _never_live(monkeypatch, {"replica"})
    calls = []

    def search_replicas(query, *, node_uids, limit_per_type):
        calls.append((query, list(node_uids), limit_per_type))
        return [_replica_row("replica")]

    events = _events(
        peers=[REPLICA],
        replica_ready=lambda uids: set(uids),
        search_replicas=search_replicas,
    )

    assert [name for _, name, _ in events] == ["local", "remote", "done"]
    assert calls == [("joy division", ["replica"], 20)]
    assert asked == []
    remote = events[1][2]
    [track] = remote["results"]["tracks"]
    assert track["via"] == "replica"
    assert track["title"] == "Isolation"
    assert track["duration"] == 173
    assert track["sources"][0]["node_uid"] == "replica"
    assert track["sources"][0]["via"] == "replica"
    assert remote["coverage"]["peers_answered"] == 1
    coverage = events[-1][2]["coverage"]
    assert coverage["state"] == "complete"
    assert coverage["reason"] == "replica"
    assert coverage["peers"] == [
        {"node_uid": "replica", "node_name": "Replica", "status": "answered"}
    ]


def test_replica_peers_leave_the_fanout_and_count_as_answered(monkeypatch, peers):
    asked = _never_live(monkeypatch, {"replica"})

    events = _events(
        peers=[REPLICA, PEERS[0]],
        replica_ready=lambda uids: {"replica"} & set(uids),
        search_replicas=lambda *_a, **_k: [_replica_row("replica", "Atmosphere")],
    )

    assert asked == ["fast"]
    names = [name for _, name, _ in events]
    assert names[:2] == ["local", "remote"]
    assert names[-1] == "done"
    final = events[-1][2]["coverage"]
    assert final["state"] == "complete"
    assert final["reason"] == "few_local_results"
    assert {peer["node_uid"]: peer["status"] for peer in final["peers"]} == {
        "replica": "answered",
        "fast": "answered",
    }
    last_remote = [payload for _, name, payload in events if name == "remote"][-1]
    titles = sorted(track["title"] for track in last_remote["results"]["tracks"])
    assert titles == ["Atmosphere", "Isolation"]


def test_replica_without_hits_still_counts_when_the_network_is_asked(
    monkeypatch, peers
):
    _never_live(monkeypatch, {"replica"})

    events = _events(
        peers=[REPLICA, PEERS[0]],
        replica_ready=lambda uids: {"replica"} & set(uids),
    )

    final = events[-1][2]["coverage"]
    assert {peer["node_uid"]: peer["status"] for peer in final["peers"]} == {
        "replica": "answered",
        "fast": "answered",
    }


def test_replica_without_hits_and_no_fanout_still_states_its_coverage(
    monkeypatch, peers
):
    # The replicas were consulted: an empty answer never claims absence.
    _never_live(monkeypatch, {"replica"})

    events = _events(
        peers=[REPLICA],
        replica_ready=lambda uids: set(uids),
    )

    assert [name for _, name, _ in events] == ["local", "done"]
    coverage = events[-1][2]["coverage"]
    assert coverage["state"] == "complete"
    assert coverage["reason"] == "replica"
    assert coverage["peers_total"] == 1
    assert coverage["peers_answered"] == 1


def test_a_failed_source_index_search_never_logs_the_query(monkeypatch, peers, caplog):
    secret = "unmistakable private query"

    def leaky_search(query, *, node_uids, limit_per_type):
        raise RuntimeError(f"statement timeout [parameters: {{'fts': '{query}'}}]")

    asked = _never_live(monkeypatch, set())

    with caplog.at_level("DEBUG", logger="crate.federation"):
        events = _events(
            query=secret,
            peers=[PEERS[0]],
            replica_ready=lambda uids: set(uids),
            search_replicas=leaky_search,
        )

    assert asked == ["fast"]
    assert events[-1][1] == "done"
    assert "Source index unavailable" in caplog.text
    assert "RuntimeError" in caplog.text
    assert secret not in caplog.text


def test_stale_replica_peer_still_fans_out(monkeypatch, peers):
    stale_peer = {"node_uid": "fast", "display_name": "Fast"}
    searched = []

    def search_replicas(query, *, node_uids, limit_per_type):
        searched.append(list(node_uids))
        return []

    asked = _never_live(monkeypatch, set())

    events = _events(
        peers=[stale_peer],
        replica_ready=lambda uids: set(uids),
        search_replicas=search_replicas,
        stale={"fast"},
    )

    assert searched == []
    assert asked == ["fast"]
    [track] = [payload for _, name, payload in events if name == "remote"][-1][
        "results"
    ]["tracks"]
    assert "via" not in track
    assert track["sources"][0]["node_uid"] == "fast"


def test_on_demand_peer_is_never_answered_from_the_replica(monkeypatch, peers):
    on_demand = {
        "node_uid": "fast",
        "display_name": "Fast",
        "policy_json": {"replication": "on_demand"},
    }
    readiness_asked = []

    def replica_ready(uids):
        readiness_asked.append(list(uids))
        return set(uids)

    asked = _never_live(monkeypatch, set())

    _events(peers=[on_demand], replica_ready=replica_ready)

    assert readiness_asked == []
    assert asked == ["fast"]


def test_replica_and_live_results_merge_in_one_group(monkeypatch, peers):
    _never_live(monkeypatch, {"replica"})

    events = _events(
        peers=[REPLICA, PEERS[0]],
        replica_ready=lambda uids: {"replica"} & set(uids),
        search_replicas=lambda *_a, **_k: [_replica_row("replica")],
    )

    last_remote = [payload for _, name, payload in events if name == "remote"][-1]
    [track] = last_remote["results"]["tracks"]
    assert [source["node_uid"] for source in track["sources"]] == ["replica", "fast"]
    assert track["sources"][0]["via"] == "replica"
    assert "via" not in track["sources"][1]
    # Not only a replica answer any more: the item-level tag is dropped.
    assert "via" not in track


def test_a_broken_replica_lookup_falls_back_to_the_live_fanout(monkeypatch, peers):
    def broken(_uids):
        raise RuntimeError("database down")

    asked = _never_live(monkeypatch, set())

    events = _events(peers=[PEERS[0]], replica_ready=broken)

    assert asked == ["fast"]
    assert events[-1][2]["coverage"]["peers_answered"] == 1


def test_access_tokens_never_read_the_replica(peers):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("access tokens stay local")

    events = _events(
        user={"id": 7, "auth_type": "access_token"},
        replica_ready=forbidden,
        search_replicas=forbidden,
    )

    assert [name for _, name, _ in events] == ["local", "done"]
    assert events[-1][2]["coverage"]["reason"] == "local_only"


def test_short_queries_never_read_the_replica(peers):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("short queries stay local")

    events = _events(query="jo", replica_ready=forbidden, search_replicas=forbidden)

    assert events[-1][2]["coverage"]["reason"] == "query_too_short"
