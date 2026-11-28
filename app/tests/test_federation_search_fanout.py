"""Federated search fan-out: deadlines, negative cache and grouping (FED1.2)."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from crate.federation import search_fanout
from crate.federation.search_fanout import (
    FanoutSettings,
    MemoryFanoutCache,
    PeerAnswer,
    RemoteResultGroups,
    eligible_search_peers,
    stream_peer_outcomes,
)

LOCAL_NODE = {"node_uid": "local", "active_key_id": "k", "private_key_ref": "r"}
FAST = {"node_uid": "fast", "display_name": "Fast", "api_base_url": "https://fast.test"}
SLOW = {"node_uid": "slow", "display_name": "Slow", "api_base_url": "https://slow.test"}

QUICK = FanoutSettings(per_peer_timeout_s=0.3, deadline_s=0.4, max_concurrency=4)


def _track(peer: dict, title: str, uid: str | None = None) -> dict:
    return {
        "origin": "remote",
        "node_uid": peer["node_uid"],
        "node_name": peer["display_name"],
        "remote_entity_uid": uid or f"{peer['node_uid']}-{title}",
        "title": title,
        "artist": "Joy Division",
        "album": "Unknown Pleasures",
    }


def _answer(*tracks: dict) -> PeerAnswer:
    return PeerAnswer(
        status="answered",
        results={"artists": [], "albums": [], "tracks": list(tracks)},
    )


def _collect(peers, *, settings=QUICK, cache=None, query="joy division", user=None):
    async def run():
        outcomes = []
        started = time.monotonic()
        async for outcome in stream_peer_outcomes(
            query,
            peers,
            local_node=LOCAL_NODE,
            user=user,
            limit=20,
            settings=settings,
            cache=cache if cache is not None else MemoryFanoutCache(),
        ):
            outcomes.append((time.monotonic() - started, outcome))
        return outcomes

    return asyncio.run(run())


@pytest.fixture
def peers_answer(monkeypatch):
    """Fake peers: FAST answers at once, SLOW after ``slow_delay`` seconds."""
    calls: list[str] = []
    state = {"slow_delay": 1.0, "fast": _answer(_track(FAST, "Disorder"))}
    finished = threading.Event()

    def fake_query_peer(peer, query, limit, local_node, user, timeout_s):
        del query, limit, local_node, user, timeout_s
        calls.append(peer["node_uid"])
        if peer["node_uid"] == "slow":
            time.sleep(state["slow_delay"])
            finished.set()
            return _answer(_track(SLOW, "Shadowplay"))
        return state["fast"]

    monkeypatch.setattr(search_fanout, "_query_peer", fake_query_peer)
    return calls, state, finished


class TestDeadlines:
    def test_a_slow_peer_never_delays_the_first_results(self, peers_answer):
        outcomes = _collect([SLOW, FAST])

        first_at, first = outcomes[0]
        assert first.node_uid == "fast"
        assert first.status == "answered"
        assert first_at < 0.2

    def test_the_total_deadline_closes_the_window(self, peers_answer):
        outcomes = _collect([SLOW, FAST])

        last_at, _ = outcomes[-1]
        statuses = {outcome.node_uid: outcome.status for _, outcome in outcomes}
        assert statuses == {"fast": "answered", "slow": "timed_out"}
        assert last_at < QUICK.deadline_s + 0.2

    def test_the_per_peer_timeout_is_shorter_than_the_window(self, peers_answer):
        settings = FanoutSettings(per_peer_timeout_s=0.1, deadline_s=1.0)

        outcomes = _collect([SLOW, FAST], settings=settings)

        slow_at, slow = next((at, o) for at, o in outcomes if o.node_uid == "slow")
        assert slow.status == "timed_out"
        assert slow_at < 0.4

    def test_concurrency_is_bounded(self, monkeypatch):
        running = 0
        peak = 0
        lock = threading.Lock()

        def fake_query_peer(peer, query, limit, local_node, user, timeout_s):
            nonlocal running, peak
            with lock:
                running += 1
                peak = max(peak, running)
            time.sleep(0.05)
            with lock:
                running -= 1
            return _answer()

        monkeypatch.setattr(search_fanout, "_query_peer", fake_query_peer)
        peers = [
            {"node_uid": f"p{index}", "display_name": f"P{index}"} for index in range(6)
        ]

        outcomes = _collect(
            peers, settings=FanoutSettings(max_concurrency=2, deadline_s=2.0)
        )

        assert peak == 2
        assert all(outcome.status == "answered" for _, outcome in outcomes)

    def test_a_failing_peer_is_reported_not_raised(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("connection refused")

        monkeypatch.setattr(search_fanout, "_query_peer", boom)

        [(_, outcome)] = _collect([FAST])

        assert outcome.status == "failed"


class TestNegativeCache:
    def test_a_late_answer_is_cached_and_served_next_time(self, peers_answer):
        calls, state, finished = peers_answer
        state["slow_delay"] = 0.5
        cache = MemoryFanoutCache()

        first = _collect([SLOW], cache=cache)
        assert [outcome.status for _, outcome in first] == ["timed_out"]
        assert finished.wait(2.0)
        time.sleep(0.05)

        second = _collect([SLOW], cache=cache)

        [(at, outcome)] = second
        assert outcome.status == "cached"
        assert outcome.results["tracks"][0]["title"] == "Shadowplay"
        assert at < 0.1
        assert calls == ["slow"]

    def test_an_empty_answer_is_remembered_per_query_and_peer(self, peers_answer):
        calls, state, _ = peers_answer
        state["fast"] = _answer()
        cache = MemoryFanoutCache()

        _collect([FAST], cache=cache, query="nothing here")
        [(_, again)] = _collect([FAST], cache=cache, query="Nothing  Here")
        _collect([FAST], cache=cache, query="something else")

        assert again.status == "cached"
        assert again.results == {"artists": [], "albums": [], "tracks": []}
        assert calls == ["fast", "fast"]

    def test_the_cache_is_per_viewer(self, peers_answer):
        calls, _, _ = peers_answer
        cache = MemoryFanoutCache()

        _collect([FAST], cache=cache, user={"id": 1})
        _collect([FAST], cache=cache, user={"id": 2})

        assert calls == ["fast", "fast"]

    def test_a_429_backs_off_that_peer_for_the_query(self, monkeypatch):
        calls: list[str] = []

        def limited(peer, query, limit, local_node, user, timeout_s):
            calls.append(peer["node_uid"])
            return PeerAnswer(status="rate_limited", retry_after_s=10)

        monkeypatch.setattr(search_fanout, "_query_peer", limited)
        cache = MemoryFanoutCache()

        [(_, first)] = _collect([FAST], cache=cache)
        [(_, second)] = _collect([FAST], cache=cache)

        assert first.status == second.status == "rate_limited"
        assert calls == ["fast"]

    def test_failures_are_not_cached(self, monkeypatch):
        calls: list[str] = []

        def failed(peer, query, limit, local_node, user, timeout_s):
            calls.append(peer["node_uid"])
            return PeerAnswer(status="failed")

        monkeypatch.setattr(search_fanout, "_query_peer", failed)
        cache = MemoryFanoutCache()

        _collect([FAST], cache=cache)
        _collect([FAST], cache=cache)

        assert calls == ["fast", "fast"]

    def test_cache_keys_do_not_contain_the_query_text(self):
        key = search_fanout.peer_cache_key("fast", "joy division", limit=20, user=None)

        assert "joy" not in key
        assert key.startswith("federation:search:v1:fast:")


class TestGrouping:
    def test_the_same_entity_from_two_peers_is_one_result_with_two_sources(self):
        groups = RemoteResultGroups(local={"artists": [], "albums": [], "tracks": []})
        groups.add(_answer(_track(FAST, "Disorder", "f1")).results)
        groups.add(_answer(_track(SLOW, "disorder ", "s1")).results)

        [track] = groups.snapshot()["tracks"]

        assert track["remote_entity_uid"] == "f1"
        assert [source["node_uid"] for source in track["sources"]] == ["fast", "slow"]
        assert [source["remote_entity_uid"] for source in track["sources"]] == [
            "f1",
            "s1",
        ]

    def test_artists_and_albums_already_in_the_local_library_are_dropped(self):
        groups = RemoteResultGroups(
            local={
                "artists": [{"name": "Joy Division"}],
                "albums": [
                    {"artist": "Joy Division", "name": "Closer", "year": "1980"}
                ],
                "tracks": [],
            }
        )
        groups.add(
            {
                "artists": [
                    {
                        "name": "joy division",
                        "node_uid": "fast",
                        "remote_entity_uid": "a",
                    },
                    {"name": "New Order", "node_uid": "fast", "remote_entity_uid": "b"},
                ],
                "albums": [
                    {
                        "artist": "Joy Division",
                        "name": "Closer",
                        "year": "1980",
                        "node_uid": "fast",
                        "remote_entity_uid": "c",
                    }
                ],
                "tracks": [],
            }
        )

        snapshot = groups.snapshot()

        assert [artist["name"] for artist in snapshot["artists"]] == ["New Order"]
        assert snapshot["albums"] == []

    def test_results_are_grouped_by_entity_type(self):
        groups = RemoteResultGroups(local={})
        groups.add(_answer(_track(FAST, "Disorder")).results)

        assert set(groups.snapshot()) == {"artists", "albums", "tracks"}


class TestPeerSelection:
    def test_only_direct_approved_enabled_searchable_peers(self):
        peers = [
            {"node_uid": "ok", "trust_state": "approved", "capabilities_json": {}},
            {"node_uid": "disabled", "trust_state": "approved", "disabled_at": "x"},
            {"node_uid": "pending", "trust_state": "pending"},
            {
                "node_uid": "no-search",
                "trust_state": "approved",
                "capabilities_json": {"catalog.sync": True},
            },
            {
                "node_uid": "list-caps",
                "trust_state": "approved",
                "capabilities_json": ["catalog.search"],
            },
            {
                "node_uid": "backoff",
                "trust_state": "approved",
                "health_json": {
                    "healthy": False,
                    "backoff_until": "2999-01-01T00:00:00Z",
                },
            },
        ]

        selected = eligible_search_peers(peers)

        assert [peer["node_uid"] for peer in selected] == ["ok", "list-caps"]


class TestReviewRegressions:
    def test_a_429_backs_off_the_peer_for_every_query(self, monkeypatch):
        calls: list[str] = []

        def limited(peer, query, limit, local_node, user, timeout_s):
            calls.append(query)
            return PeerAnswer(status="rate_limited", retry_after_s=10)

        monkeypatch.setattr(search_fanout, "_query_peer", limited)
        cache = MemoryFanoutCache()

        _collect([FAST], cache=cache, query="joy division")
        [(_, other)] = _collect([FAST], cache=cache, query="new order")

        assert other.status == "rate_limited"
        assert calls == ["joy division"]

    def test_a_full_pool_reports_timed_out_without_queueing(
        self, monkeypatch, peers_answer
    ):
        calls, _, _ = peers_answer
        monkeypatch.setattr(search_fanout, "_PEER_SLOTS", threading.BoundedSemaphore(1))
        assert search_fanout._PEER_SLOTS.acquire(blocking=False)

        started = time.monotonic()
        [(_, outcome)] = _collect([FAST])

        assert outcome.status == "timed_out"
        assert time.monotonic() - started < 0.1
        assert calls == []

    def test_one_query_per_peer_is_in_flight_at_a_time(self, peers_answer):
        calls, state, _ = peers_answer
        state["slow_delay"] = 0.3
        cache = MemoryFanoutCache()

        async def both():
            async def one():
                return [
                    outcome
                    async for outcome in stream_peer_outcomes(
                        "joy division",
                        [SLOW],
                        local_node=LOCAL_NODE,
                        user=None,
                        limit=20,
                        settings=FanoutSettings(per_peer_timeout_s=1.0, deadline_s=1.0),
                        cache=cache,
                    )
                ]

            return await asyncio.gather(one(), one())

        first, second = asyncio.run(both())

        assert [o.status for o in first] == [o.status for o in second] == ["answered"]
        assert calls == ["slow"]

    def test_an_expired_cache_entry_is_ignored(self, peers_answer):
        calls, _, _ = peers_answer
        cache = MemoryFanoutCache()
        key = search_fanout.peer_cache_key("fast", "joy division", limit=20, user=None)
        cache.set(
            key,
            {"status": "answered", "results": {}, "expires_at": time.time() - 1},
            300,
        )

        [(_, outcome)] = _collect([FAST], cache=cache)

        assert outcome.status == "answered"
        assert calls == ["fast"]

    def test_an_old_owner_answer_loses_its_local_ids(self):
        legacy = {
            "artists": [{"id": 9, "entity_uid": "a", "slug": "x", "name": "IDLES"}],
            "albums": [],
            "tracks": [
                {
                    "id": 12,
                    "entity_uid": "t",
                    "album_id": 3,
                    "artist_id": 9,
                    "album_slug": "brutalism",
                    "title": "Mother",
                    "artist": "IDLES",
                    "album": "Brutalism",
                }
            ],
        }

        results = search_fanout._adapt_peer_answer(
            legacy, peer={**FAST, "default_grant_preset": "listen"}
        )

        [track] = results["tracks"]
        assert track["remote_entity_uid"] == "t"
        for leaked in ("id", "entity_uid", "album_id", "artist_id", "album_slug"):
            assert leaked not in track
        assert "id" not in results["artists"][0]

    def test_album_years_match_across_formats(self):
        from crate.federation.search_fanout import _album_match_key

        local = {"artist": "IDLES", "name": "Brutalism", "year": "2017-03-10"}
        assert _album_match_key(local) == _album_match_key({**local, "year": "2017"})
        assert _album_match_key({**local, "year": None}) == _album_match_key(
            {"artist": "IDLES", "name": "Brutalism"}
        )


def _approved_peer_with_lease(assignment: str | None) -> dict:
    import uuid

    from sqlalchemy import text

    from crate.db.tx import transaction_scope
    from tests.conftest import approve_federation_node

    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
        if assignment is not None:
            session.execute(
                text(
                    "INSERT INTO federation_catalog_cursors (node_uid) "
                    "VALUES (CAST(:uid AS uuid))"
                ),
                {"uid": node_uid},
            )
            session.execute(
                text(
                    f"UPDATE federation_catalog_cursors SET {assignment} "
                    "WHERE node_uid = CAST(:uid AS uuid)"
                ),
                {"uid": node_uid},
            )
    return {"node_uid": node_uid}


def test_revoked_peer_is_still_a_live_candidate_without_its_cached_answers(
    pg_db, monkeypatch
):
    # F7: live search keeps its own scope (catalog.search, checked by the owner
    # on every query); a revoked metadata lease only purges cached answers.
    del pg_db
    revoked = _approved_peer_with_lease("lease_revoked_at = NOW()")
    live = _approved_peer_with_lease(None)

    peers = search_fanout._get_approved_peers_for_search()
    assert {str(p["node_uid"]) for p in peers} >= {
        revoked["node_uid"],
        live["node_uid"],
    }
    peers = [
        p
        for p in peers
        if str(p["node_uid"]) in {revoked["node_uid"], live["node_uid"]}
    ]

    cache = MemoryFanoutCache()
    for peer in (revoked, live):
        peer.update(display_name="P", api_base_url="https://p.test")
        key = search_fanout.peer_cache_key(
            peer["node_uid"], "joy division", limit=20, user=None
        )
        cache.set(
            key, search_fanout._cache_entry(_answer(_track(peer, "Isolation")), 60), 60
        )
    # What the worker does on a new revocation.
    assert search_fanout.forget_peer_search_cache(revoked["node_uid"], cache=cache) == 1

    calls: list[str] = []

    def fake_query_peer(peer, query, limit, local_node, user, timeout_s):
        del query, limit, local_node, user, timeout_s
        calls.append(str(peer["node_uid"]))
        return PeerAnswer(status="failed")

    monkeypatch.setattr(search_fanout, "_query_peer", fake_query_peer)

    outcomes = {str(o.node_uid): o for _, o in _collect(peers, cache=cache)}

    # The revoked peer is asked live (its cached answer is gone); the other
    # peer is still served from the cache.
    assert calls == [revoked["node_uid"]]
    assert set(outcomes) == {revoked["node_uid"], live["node_uid"]}
    assert outcomes[live["node_uid"]].status == "cached"
    assert outcomes[revoked["node_uid"]].status == "failed"


def test_expired_lease_peer_still_fans_out_live(pg_db, monkeypatch):
    del pg_db
    expired = _approved_peer_with_lease("lease_expires_at = NOW() - INTERVAL '2 days'")
    calls: list[str] = []

    def fake_query_peer(peer, query, limit, local_node, user, timeout_s):
        del query, limit, local_node, user, timeout_s
        calls.append(str(peer["node_uid"]))
        return _answer(_track({**peer, "display_name": "P"}, "Isolation"))

    monkeypatch.setattr(search_fanout, "_query_peer", fake_query_peer)
    peers = search_fanout._get_approved_peers_for_search()

    outcomes = _collect(peers)

    assert calls == [str(expired["node_uid"])]
    assert [o.status for _, o in outcomes] == ["answered"]
