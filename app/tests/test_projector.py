def test_genre_merge_refreshes_catalog_genre_snapshots(monkeypatch):
    from unittest.mock import Mock

    from crate import projector
    from crate.db.jobs import global_catalog_genres

    refresh = Mock()
    monkeypatch.setattr(
        global_catalog_genres, "refresh_global_catalog_genre_snapshots", refresh
    )
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_committed_invalidation",
        lambda *_scopes: None,
    )
    actions, skipped = projector._projection_actions(
        {
            "event_type": "genre.taxonomy.merged",
            "scope": "global_catalog",
            "payload_json": {"source_slug": "synth-pop", "target_slug": "synthpop"},
        }
    )
    assert not skipped
    action = ("global-catalog-genres", None)
    assert action in actions
    projector._execute_projection_action(action)
    refresh.assert_called_once_with()


def test_process_domain_events_refreshes_ops_and_home(monkeypatch):
    from crate import projector

    calls = {"ops": [], "home": [], "processed": []}

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000000-0",
                "event_type": "track.analysis.updated",
                "scope": "pipeline:analysis",
                "subject_key": "42",
                "payload_json": {"track_id": 42},
            },
            {
                "id": "1682349000001-0",
                "event_type": "ui.invalidate",
                "scope": "ui.invalidate",
                "subject_key": "home:user:7",
                "payload_json": {"scope": "home:user:7"},
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "get_cached_ops_snapshot",
        lambda fresh=False: calls["ops"].append(fresh) or {"status": {}},
    )
    monkeypatch.setattr(
        projector,
        "get_cached_home_discovery",
        lambda user_id, fresh=False: calls["home"].append((user_id, fresh)) or {},
    )
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: calls["processed"].append(event_ids),
    )

    result = projector.process_domain_events(limit=50)

    assert result == {
        "processed": 2,
        "ops_refreshes": 1,
        "home_refreshes": 1,
        "failed": 0,
    }
    assert calls["ops"] == [True]
    assert calls["home"] == [(7, True)]
    assert calls["processed"] == [["1682349000000-0", "1682349000001-0"]]


def test_process_domain_events_noops_when_empty(monkeypatch):
    from crate import projector

    monkeypatch.setattr(
        projector, "list_domain_events", lambda limit, unprocessed_only=True: []
    )

    result = projector.process_domain_events(limit=10)

    assert result == {
        "processed": 0,
        "ops_refreshes": 0,
        "home_refreshes": 0,
        "failed": 0,
    }


def test_process_domain_events_isolates_poison_projection(monkeypatch):
    from crate import projector

    processed = []
    failed = []
    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1-0",
                "event_uid": "bad",
                "event_type": "user.likes.changed",
                "scope": "user",
                "subject_key": "1",
                "payload_json": {"user_id": 1},
            },
            {
                "id": "2-0",
                "event_uid": "good",
                "event_type": "user.likes.changed",
                "scope": "user",
                "subject_key": "2",
                "payload_json": {"user_id": 2},
            },
        ],
    )

    def refresh_home(user_id, fresh=False):
        if user_id == 1:
            raise RuntimeError("poison projection")
        return {}

    monkeypatch.setattr(projector, "get_cached_home_discovery", refresh_home)
    monkeypatch.setattr(
        projector, "mark_domain_events_processed", lambda ids: processed.extend(ids)
    )
    monkeypatch.setattr(
        projector,
        "mark_domain_event_failed",
        lambda event, error: failed.append((event["id"], str(error))) or 1,
    )

    result = projector.process_domain_events(limit=10)

    assert result == {
        "processed": 1,
        "ops_refreshes": 0,
        "home_refreshes": 1,
        "failed": 1,
    }
    assert processed == ["2-0"]
    assert failed == [("1-0", "poison projection")]


def test_process_domain_events_refreshes_home_for_semantic_user_event(monkeypatch):
    from crate import projector

    calls = {"ops": [], "home": [], "processed": []}

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000010-0",
                "event_type": "user.likes.changed",
                "scope": "user",
                "subject_key": "3",
                "payload_json": {"user_id": 3, "action": "like", "track_id": 99},
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "get_cached_ops_snapshot",
        lambda fresh=False: calls["ops"].append(fresh) or {"status": {}},
    )
    monkeypatch.setattr(
        projector,
        "get_cached_home_discovery",
        lambda user_id, fresh=False: calls["home"].append((user_id, fresh)) or {},
    )
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: calls["processed"].append(event_ids),
    )

    result = projector.process_domain_events(limit=50)

    assert result == {
        "processed": 1,
        "ops_refreshes": 0,
        "home_refreshes": 1,
        "failed": 0,
    }
    assert calls["ops"] == []
    assert calls["home"] == [(3, True)]
    assert calls["processed"] == [["1682349000010-0"]]


def test_process_domain_events_refreshes_home_for_play_event_and_aggregate_update(
    monkeypatch,
):
    from crate import projector

    calls = {"ops": [], "home": [], "recent": [], "stats": [], "processed": []}

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000011-0",
                "event_type": "user.play_event.recorded",
                "scope": "user",
                "subject_key": "3",
                "payload_json": {"user_id": 3, "event_id": 77},
            },
            {
                "id": "1682349000012-0",
                "event_type": "user.listening_aggregates.updated",
                "scope": "user",
                "subject_key": "3",
                "payload_json": {"user_id": 3},
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "get_cached_ops_snapshot",
        lambda fresh=False: calls["ops"].append(fresh) or {"status": {}},
    )
    monkeypatch.setattr(
        projector,
        "get_cached_home_discovery",
        lambda user_id, fresh=False: calls["home"].append((user_id, fresh)) or {},
    )
    monkeypatch.setattr(
        projector,
        "refresh_home_recently_played_snapshot",
        lambda user_id: calls["recent"].append(user_id) or {},
    )
    monkeypatch.setattr(
        projector,
        "refresh_user_stats_dashboard_snapshots",
        lambda user_id: calls["stats"].append(user_id) or 1,
    )
    monkeypatch.setattr(
        projector,
        "schedule_instance_stats_dashboard_refresh",
        lambda: calls["stats"].append("instance") or 4,
    )
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: calls["processed"].append(event_ids),
    )

    result = projector.process_domain_events(limit=50)

    assert result == {
        "processed": 2,
        "ops_refreshes": 0,
        "home_refreshes": 2,
        "failed": 0,
    }
    assert calls["ops"] == []
    assert calls["home"] == [(3, True)]
    assert calls["recent"] == [3]
    assert sorted(calls["stats"], key=str) == [3, "instance"]
    assert calls["processed"] == [["1682349000011-0", "1682349000012-0"]]


def test_process_domain_events_does_not_refresh_ops_for_home_only_invalidation(
    monkeypatch,
):
    from crate import projector

    calls = {"ops": [], "home": [], "processed": []}

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000020-0",
                "event_type": "ui.invalidate",
                "scope": "ui.invalidate",
                "subject_key": "home:user:7",
                "payload_json": {"scope": "home:user:7"},
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "get_cached_ops_snapshot",
        lambda fresh=False: calls["ops"].append(fresh) or {"status": {}},
    )
    monkeypatch.setattr(
        projector,
        "get_cached_home_discovery",
        lambda user_id, fresh=False: calls["home"].append((user_id, fresh)) or {},
    )
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: calls["processed"].append(event_ids),
    )

    result = projector.process_domain_events(limit=50)

    assert result == {
        "processed": 1,
        "ops_refreshes": 0,
        "home_refreshes": 1,
        "failed": 0,
    }
    assert calls["ops"] == []
    assert calls["home"] == [(7, True)]
    assert calls["processed"] == [["1682349000020-0"]]


def test_process_domain_events_refreshes_ops_and_recent_home_for_catalog_invalidation(
    monkeypatch,
):
    from crate import projector

    calls = {"ops": [], "home": [], "processed": []}

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000021-0",
                "event_type": "ui.invalidate",
                "scope": "ui.invalidate",
                "subject_key": "playlist:42",
                "payload_json": {"scope": "playlist:42"},
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "get_cached_ops_snapshot",
        lambda fresh=False: calls["ops"].append(fresh) or {"status": {}},
    )
    monkeypatch.setattr(
        projector,
        "get_cached_home_discovery",
        lambda user_id, fresh=False: calls["home"].append((user_id, fresh)) or {},
    )
    monkeypatch.setattr(projector, "list_recent_home_user_ids", lambda **_: [5])
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: calls["processed"].append(event_ids),
    )

    result = projector.process_domain_events(limit=50)

    assert result == {
        "processed": 1,
        "ops_refreshes": 1,
        "home_refreshes": 1,
        "failed": 0,
    }
    assert calls["ops"] == [True]
    assert calls["home"] == [(5, True)]
    assert calls["processed"] == [["1682349000021-0"]]


def test_process_domain_events_refreshes_recent_home_for_global_home_invalidation(
    monkeypatch,
):
    from crate import projector

    calls = {"ops": [], "home": [], "processed": []}

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000022-0",
                "event_type": "ui.invalidate",
                "scope": "ui.invalidate",
                "subject_key": "home",
                "payload_json": {"scope": "home"},
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "get_cached_ops_snapshot",
        lambda fresh=False: calls["ops"].append(fresh) or {"status": {}},
    )
    monkeypatch.setattr(
        projector,
        "get_cached_home_discovery",
        lambda user_id, fresh=False: calls["home"].append((user_id, fresh)) or {},
    )
    monkeypatch.setattr(projector, "list_recent_home_user_ids", lambda **_: [7, 9])
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: calls["processed"].append(event_ids),
    )

    result = projector.process_domain_events(limit=50)

    assert result == {
        "processed": 1,
        "ops_refreshes": 0,
        "home_refreshes": 2,
        "failed": 0,
    }
    assert calls["ops"] == []
    assert calls["home"] == [(7, True), (9, True)]
    assert calls["processed"] == [["1682349000022-0"]]


def test_process_domain_events_queues_post_acquisition_processing_when_artist_is_idle(
    monkeypatch,
):
    from crate import projector

    calls = {"ops": [], "home": []}
    queued: list[tuple[str, bool]] = []
    processed: list[list[str]] = []

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000030-0",
                "event_type": "library.acquisition.completed",
                "scope": "library.acquisition",
                "subject_key": "Terror",
                "payload_json": {
                    "task_id": "abc123",
                    "artist": "Terror",
                    "album": "Pain Into Power",
                    "entity_type": "album",
                },
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "has_inflight_acquisition_for_artist",
        lambda artist_name, exclude_task_id=None: False,
    )
    monkeypatch.setattr(
        projector,
        "queue_process_new_content_if_needed",
        lambda artist_name, force=False: (
            queued.append((artist_name, force)) or "task123"
        ),
    )
    monkeypatch.setattr(
        projector,
        "get_cached_ops_snapshot",
        lambda fresh=False: calls["ops"].append(fresh) or {"status": {}},
    )
    monkeypatch.setattr(
        projector,
        "get_cached_home_discovery",
        lambda user_id, fresh=False: calls["home"].append((user_id, fresh)) or {},
    )
    monkeypatch.setattr(projector, "list_recent_home_user_ids", lambda **_: [7])
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: processed.append(event_ids),
    )

    result = projector.process_domain_events(limit=10)

    assert result == {
        "processed": 1,
        "ops_refreshes": 1,
        "home_refreshes": 1,
        "failed": 0,
    }
    assert queued == [("Terror", True)]
    assert calls["ops"] == [True]
    assert calls["home"] == [(7, True)]
    assert processed == [["1682349000030-0"]]


def test_process_domain_events_skips_post_acquisition_processing_when_artist_still_busy(
    monkeypatch,
):
    from crate import projector

    queued: list[tuple[str, bool]] = []
    processed: list[list[str]] = []

    monkeypatch.setattr(
        projector,
        "list_domain_events",
        lambda limit, unprocessed_only=True: [
            {
                "id": "1682349000031-0",
                "event_type": "library.acquisition.completed",
                "scope": "library.acquisition",
                "subject_key": "Terror",
                "payload_json": {
                    "task_id": "abc123",
                    "artist": "Terror",
                    "album": "Pain Into Power",
                    "entity_type": "album",
                },
            },
        ],
    )
    monkeypatch.setattr(
        projector,
        "has_inflight_acquisition_for_artist",
        lambda artist_name, exclude_task_id=None: True,
    )
    monkeypatch.setattr(
        projector,
        "queue_process_new_content_if_needed",
        lambda artist_name, force=False: (
            queued.append((artist_name, force)) or "task123"
        ),
    )
    monkeypatch.setattr(
        projector, "get_cached_ops_snapshot", lambda fresh=False: {"status": {}}
    )
    monkeypatch.setattr(
        projector, "get_cached_home_discovery", lambda user_id, fresh=False: {}
    )
    monkeypatch.setattr(
        projector,
        "mark_domain_events_processed",
        lambda event_ids: processed.append(event_ids),
    )

    result = projector.process_domain_events(limit=10)

    assert result == {
        "processed": 0,
        "ops_refreshes": 0,
        "home_refreshes": 0,
        "failed": 0,
    }
    assert queued == []
    assert processed == []


def test_genre_snapshot_projection_clears_explore_after_the_refresh(monkeypatch):
    """B3: Explore caches are dropped once the genre snapshot is current."""
    from crate import projector
    from crate.api import cache_events
    from crate.db.jobs import global_catalog_genres

    calls: list[object] = []
    monkeypatch.setattr(
        global_catalog_genres,
        "refresh_global_catalog_genre_snapshots",
        lambda: calls.append("refresh"),
    )
    monkeypatch.setattr(
        cache_events,
        "broadcast_committed_invalidation",
        lambda *scopes: calls.append(scopes),
    )
    monkeypatch.setattr(
        cache_events,
        "broadcast_invalidation",
        lambda *_scopes: calls.append("outbox"),
    )

    assert projector._execute_projection_action(("global-catalog-genres", None)) == (
        0,
        0,
    )

    # Refresh first, then one clear, and no new outbox event (no ops/home loop).
    assert calls == ["refresh", ("global_catalog",)]
    from crate.db.cache_invalidation import cache_prefixes_for_scopes

    assert "listen:explore_page:" in cache_prefixes_for_scopes(["global_catalog"])


def test_genre_snapshot_projection_does_not_clear_when_the_refresh_fails(monkeypatch):
    import pytest

    from crate import projector
    from crate.api import cache_events
    from crate.db.jobs import global_catalog_genres

    def _fail():
        raise RuntimeError("statement timeout")

    monkeypatch.setattr(
        global_catalog_genres, "refresh_global_catalog_genre_snapshots", _fail
    )
    monkeypatch.setattr(
        cache_events,
        "broadcast_committed_invalidation",
        lambda *_scopes: pytest.fail("the old snapshot is still current"),
    )
    with pytest.raises(RuntimeError):
        projector._execute_projection_action(("global-catalog-genres", None))


def test_genre_snapshot_broadcast_never_fails_the_projection(monkeypatch):
    from crate import projector
    from crate.api import cache_events
    from crate.db.jobs import global_catalog_genres

    def _down(*_scopes):
        raise ConnectionError("redis down")

    monkeypatch.setattr(
        global_catalog_genres, "refresh_global_catalog_genre_snapshots", lambda: None
    )
    monkeypatch.setattr(cache_events, "broadcast_committed_invalidation", _down)
    assert projector._execute_projection_action(("global-catalog-genres", None)) == (
        0,
        0,
    )


def test_genre_snapshot_invalidation_does_not_requeue_the_genre_projection():
    """The clear must not loop back into another genre refresh."""
    from crate import projector

    actions, _ = projector._projection_actions(
        {
            "event_type": "ui.invalidate",
            "scope": "ui.invalidate",
            "subject_key": "global_catalog",
            "payload_json": {"scope": "global_catalog"},
        }
    )
    assert ("global-catalog-genres", None) not in actions
