"""Contract tests for the Tasks API router."""

from unittest.mock import call, patch

import pytest


class TestListTasks:
    """GET /api/tasks — list background tasks."""

    def test_list_tasks_returns_all(self, test_app):
        snapshot = {
            "history": [
                {
                    "id": "t1",
                    "type": "scan",
                    "status": "completed",
                    "progress": "",
                    "error": None,
                    "result": {"issues": 5},
                    "params": {"only": "naming"},
                    "priority": 2,
                    "pool": "default",
                    "created_at": "2024-01-01T00:00:00",
                    "started_at": "2024-01-01T00:00:01",
                    "updated_at": "2024-01-01T00:01:00",
                },
                {
                    "id": "t2",
                    "type": "library_sync",
                    "status": "running",
                    "progress": "",
                    "error": None,
                    "result": None,
                    "params": {},
                    "priority": 1,
                    "pool": "fast",
                    "created_at": "2024-01-02T00:00:00",
                    "updated_at": "2024-01-02T00:00:30",
                },
            ]
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/tasks")

        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert data[0]["id"] == "t1"
        assert data[1]["id"] == "t2"

    def test_list_tasks_filter_by_status_completed(self, test_app):
        snapshot = {
            "history": [
                {
                    "id": "t1",
                    "type": "scan",
                    "status": "completed",
                    "progress": "",
                    "result": None,
                },
                {
                    "id": "t2",
                    "type": "sync",
                    "status": "failed",
                    "progress": "",
                    "result": None,
                },
                {
                    "id": "t3",
                    "type": "import",
                    "status": "cancelled",
                    "progress": "",
                    "result": None,
                },
            ]
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/tasks?status=completed")

        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["id"] == "t1"

    def test_list_tasks_filter_by_status_running(self, test_app):
        snapshot = {
            "history": [
                {"id": "t1", "type": "scan", "status": "running"},
                {"id": "t2", "type": "sync", "status": "delegated"},
                {"id": "t3", "type": "import", "status": "completing"},
                {"id": "t4", "type": "other", "status": "completed"},
            ]
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/tasks?status=running")

        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 3
        statuses = {t["status"] for t in data}
        assert statuses == {"running", "delegated", "completing"}

    def test_list_tasks_filter_by_status_no_match(self, test_app):
        snapshot = {"history": [{"id": "t1", "type": "scan", "status": "completed"}]}
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/tasks?status=running")

        assert resp.status_code == 200
        assert resp.json() == []

    def test_list_tasks_requires_auth(self, test_app):
        with patch(
            "crate.api.tasks._require_auth", side_effect=Exception("unauthorized")
        ):
            with pytest.raises(Exception, match="unauthorized"):
                test_app.get("/api/tasks")

    def test_list_tasks_returns_task_fields(self, test_app):
        snapshot = {
            "history": [
                {
                    "id": "t1",
                    "type": "scan",
                    "status": "completed",
                    "progress": "",
                    "error": "something went wrong",
                    "result": {"key": "value"},
                    "params": {"only": "naming"},
                    "priority": 3,
                    "pool": "heavy",
                    "created_at": "2024-01-01T00:00:00",
                    "started_at": "2024-01-01T00:00:01",
                    "updated_at": "2024-01-01T00:01:00",
                },
            ]
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/tasks")

        assert resp.status_code == 200
        task = resp.json()[0]
        assert task["id"] == "t1"
        assert task["type"] == "scan"
        assert task["status"] == "completed"
        assert task["error"] == "something went wrong"
        assert task["result"] == {"key": "value"}
        assert task["params"] == {"only": "naming"}
        assert task["priority"] == 3
        assert task["pool"] == "heavy"
        assert task["created_at"] == "2024-01-01T00:00:00"
        assert task["started_at"] == "2024-01-01T00:00:01"
        assert task["updated_at"] == "2024-01-01T00:01:00"

    def test_list_tasks_empty_history(self, test_app):
        snapshot = {"history": []}
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/tasks")

        assert resp.status_code == 200
        assert resp.json() == []


class TestAdminTasksSnapshot:
    """GET /api/admin/tasks-snapshot — canonical admin tasks snapshot."""

    def test_returns_snapshot_payload(self, test_app):
        snapshot = {
            "snapshot": {
                "scope": "ops:tasks",
                "subject_key": "surface:100",
                "version": 2,
                "stale": False,
                "generation_ms": 8,
            },
            "live": {
                "engine": "dramatiq",
                "running_tasks": [],
                "pending_tasks": [],
                "recent_tasks": [],
                "worker_slots": {"max": 3, "active": 0},
                "queue_breakdown": {
                    "running": {"fast": 0, "default": 0, "heavy": 0},
                    "pending": {"fast": 0, "default": 0, "heavy": 0},
                },
                "db_heavy_gate": {"active": 0, "pending": 0, "blocking": False},
            },
            "history": [
                {
                    "id": "t99",
                    "type": "scan",
                    "status": "running",
                    "progress": "",
                    "result": None,
                }
            ],
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/admin/tasks-snapshot")

        assert resp.status_code == 200
        data = resp.json()
        assert data["snapshot"]["scope"] == "ops:tasks"
        assert data["live"]["engine"] == "dramatiq"
        assert len(data["history"]) == 1
        assert data["history"][0]["id"] == "t99"

    def test_keeps_ai_lanes_and_their_oldest_task(self, test_app):
        lanes = {"fast": 0, "default": 0, "heavy": 0, "maintenance": 0, "playback": 0}
        snapshot = {
            "snapshot": {
                "scope": "ops:tasks",
                "subject_key": "surface:100",
                "version": 2,
                "stale": False,
                "generation_ms": 8,
            },
            "live": {
                "engine": "dramatiq",
                "running_tasks": [],
                "pending_tasks": [],
                "recent_tasks": [],
                "worker_slots": {"max": 3, "active": 0},
                "queue_breakdown": {
                    "running": {**lanes, "ai": 1, "ai_bulk": 0},
                    "pending": {**lanes, "ai": 4, "ai_bulk": 2},
                    "oldest_pending": {
                        "ai": {
                            "id": "t-ai",
                            "type": "research_artist_bio",
                            "created_at": "2026-11-04T10:00:00+00:00",
                        }
                    },
                },
                "db_heavy_gate": {"active": 0, "pending": 0, "blocking": False},
            },
            "history": [],
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/admin/tasks-snapshot")

        assert resp.status_code == 200
        breakdown = resp.json()["live"]["queue_breakdown"]
        assert breakdown["running"]["ai"] == 1
        assert breakdown["pending"]["ai"] == 4
        assert breakdown["pending"]["ai_bulk"] == 2
        assert breakdown["oldest_pending"]["ai"] == {
            "id": "t-ai",
            "type": "research_artist_bio",
            "created_at": "2026-11-04T10:00:00+00:00",
        }

    def test_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.get("/api/admin/tasks-snapshot")

    def test_accepts_limit_param(self, test_app):
        snapshot = {
            "snapshot": {
                "scope": "ops:tasks",
                "subject_key": "surface:50",
                "version": 1,
                "stale": False,
                "generation_ms": 8,
            },
            "live": {
                "worker_slots": {"max": 3, "active": 0},
            },
            "history": [
                {"id": "a", "type": "scan", "status": "completed"},
                {"id": "b", "type": "sync", "status": "running"},
            ],
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/admin/tasks-snapshot?limit=50")
            assert resp.status_code == 200

    def test_accepts_fresh_param(self, test_app):
        snapshot = {
            "snapshot": {
                "scope": "ops:tasks",
                "subject_key": "surface:100",
                "version": 1,
                "stale": False,
                "generation_ms": 8,
            },
            "live": {
                "worker_slots": {"max": 3, "active": 0},
            },
            "history": [],
        }
        with patch("crate.api.tasks.get_cached_tasks_surface", return_value=snapshot):
            resp = test_app.get("/api/admin/tasks-snapshot?fresh=true")
            assert resp.status_code == 200


class TestGetTaskDetail:
    """GET /api/tasks/{task_id} — get a single task."""

    def test_returns_task(self, test_app):
        mock_task = {
            "id": "t1",
            "type": "scan",
            "status": "running",
            "progress": '{"scanner": "naming", "done": 42}',
            "error": None,
            "result": None,
            "params": {},
            "created_at": "2024-01-01T00:00:00",
            "updated_at": "2024-01-01T00:01:00",
        }
        with patch("crate.api.tasks.get_task", return_value=mock_task):
            resp = test_app.get("/api/tasks/t1")

        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == "t1"
        assert data["type"] == "scan"
        assert data["status"] == "running"
        assert data["progress"] == {"scanner": "naming", "done": 42}

    def test_progress_plain_string(self, test_app):
        mock_task = {
            "id": "t1",
            "type": "scan",
            "status": "running",
            "progress": "scanning files...",
            "error": None,
            "result": None,
            "params": {},
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with patch("crate.api.tasks.get_task", return_value=mock_task):
            resp = test_app.get("/api/tasks/t1")

        assert resp.status_code == 200
        assert resp.json()["progress"] == "scanning files..."

    def test_progress_none(self, test_app):
        mock_task = {
            "id": "t1",
            "type": "scan",
            "status": "pending",
            "progress": None,
            "error": None,
            "result": None,
            "params": {},
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with patch("crate.api.tasks.get_task", return_value=mock_task):
            resp = test_app.get("/api/tasks/t1")

        assert resp.status_code == 200
        assert resp.json()["progress"] is None

    def test_task_not_found(self, test_app):
        with patch("crate.api.tasks.get_task", return_value=None):
            resp = test_app.get("/api/tasks/nonexistent")

        assert resp.status_code == 404
        assert resp.json()["error"] == "Task not found"

    def test_requires_auth(self, test_app):
        with patch(
            "crate.api.tasks._require_auth", side_effect=Exception("unauthorized")
        ):
            with pytest.raises(Exception, match="unauthorized"):
                test_app.get("/api/tasks/t1")


class TestCancelTask:
    """POST /api/tasks/{task_id}/cancel — cancel a task."""

    def test_cancels_pending_task(self, test_app):
        mock_task = {
            "id": "t1",
            "type": "scan",
            "status": "pending",
            "progress": "",
            "error": None,
            "result": None,
            "params": {},
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with (
            patch("crate.api.tasks.get_task", return_value=mock_task),
            patch(
                "crate.db.repositories.task_control.request_cancellation",
                return_value={
                    "status": "cancelled",
                    "cancellation_requested": True,
                    "request_state": "cancelled",
                },
            ) as mock_cancel,
            patch("crate.api.tasks.cancel_media_worker_job"),
        ):
            resp = test_app.post("/api/tasks/t1/cancel")

        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "cancelled"
        assert data["id"] == "t1"
        assert data["cancellation_requested"] is True
        assert data["request_state"] == "cancelled"
        mock_cancel.assert_called_once_with("t1", actor_user_id=1)

    def test_cancels_running_task(self, test_app):
        mock_task = {
            "id": "t2",
            "type": "scan",
            "status": "running",
            "progress": "",
            "error": None,
            "result": None,
            "params": {},
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with (
            patch("crate.api.tasks.get_task", return_value=mock_task),
            patch(
                "crate.db.repositories.task_control.request_cancellation",
                return_value={
                    "status": "running",
                    "cancellation_requested": True,
                    "request_state": "requested",
                },
            ) as mock_cancel,
            patch("crate.api.tasks.cancel_media_worker_job"),
        ):
            resp = test_app.post("/api/tasks/t2/cancel")

        assert resp.status_code == 200
        assert resp.json()["status"] == "running"
        assert resp.json()["request_state"] == "requested"
        mock_cancel.assert_called_once_with("t2", actor_user_id=1)

    def test_rejects_completed_task(self, test_app):
        mock_task = {
            "id": "t3",
            "type": "scan",
            "status": "completed",
            "progress": "",
            "error": None,
            "result": None,
            "params": {},
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with (
            patch("crate.api.tasks.get_task", return_value=mock_task),
            patch(
                "crate.db.repositories.task_control.request_cancellation"
            ) as mock_cancel,
        ):
            resp = test_app.post("/api/tasks/t3/cancel")

        assert resp.status_code == 400
        assert "Cannot cancel" in resp.json()["error"]
        mock_cancel.assert_not_called()

    def test_rejects_cancelled_task(self, test_app):
        mock_task = {
            "id": "t4",
            "type": "scan",
            "status": "cancelled",
            "progress": "",
            "error": None,
            "result": None,
            "params": {},
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with (
            patch("crate.api.tasks.get_task", return_value=mock_task),
            patch(
                "crate.db.repositories.task_control.request_cancellation"
            ) as mock_cancel,
        ):
            resp = test_app.post("/api/tasks/t4/cancel")

        assert resp.status_code == 400
        mock_cancel.assert_not_called()

    def test_task_not_found(self, test_app):
        with (
            patch("crate.api.tasks.get_task", return_value=None),
            patch(
                "crate.db.repositories.task_control.request_cancellation"
            ) as mock_cancel,
        ):
            resp = test_app.post("/api/tasks/nonexistent/cancel")

        assert resp.status_code == 404
        assert resp.json()["error"] == "Task not found"
        mock_cancel.assert_not_called()

    def test_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/tasks/t1/cancel")


class TestTaskEnqueue:
    """POST /api/tasks/sync-library, /api/tasks/backfill-*, etc."""

    def test_enqueue_sync_library(self, test_app):
        with (
            patch("crate.api.tasks.list_tasks", return_value=[]),
            patch("crate.api.tasks.create_task", return_value="sync123"),
        ):
            resp = test_app.post("/api/tasks/sync-library")

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "sync123"
        assert resp.json()["status"] == "started"

    def test_enqueue_sync_library_already_running(self, test_app):
        with patch("crate.api.tasks.list_tasks", side_effect=[[{"id": "x"}], []]):
            resp = test_app.post("/api/tasks/sync-library")

        assert resp.status_code == 409

    def test_enqueue_sync_library_already_pending(self, test_app):
        with patch("crate.api.tasks.list_tasks", side_effect=[[], [{"id": "p"}]]):
            resp = test_app.post("/api/tasks/sync-library")

        assert resp.status_code == 409

    def test_enqueue_backfill_fingerprints(self, test_app):
        with (
            patch("crate.api.tasks.list_tasks", return_value=[]),
            patch("crate.api.tasks.create_task", return_value="fp123"),
        ):
            resp = test_app.post("/api/tasks/backfill-track-fingerprints")

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "fp123"

    def test_enqueue_backfill_fingerprints_already_running(self, test_app):
        with patch("crate.api.tasks.list_tasks", side_effect=[[{"id": "x"}], []]):
            resp = test_app.post("/api/tasks/backfill-track-fingerprints")

        assert resp.status_code == 409

    def test_enqueue_backfill_similarities(self, test_app):
        with (
            patch("crate.api.tasks.list_tasks", return_value=[]),
            patch("crate.api.tasks.create_task", return_value="sim123"),
        ):
            resp = test_app.post("/api/tasks/backfill-similarities")

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "sim123"

    def test_enqueue_sync_shows(self, test_app):
        with (
            patch("crate.api.tasks.list_tasks", return_value=[]),
            patch("crate.api.tasks.create_task", return_value="shows123"),
        ):
            resp = test_app.post("/api/tasks/sync-shows")

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "shows123"

    def test_enqueue_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/tasks/sync-library")


class TestTaskCleanByStatus:
    """POST /api/tasks/clean/{status} — delete tasks by status."""

    def test_clean_completed(self, test_app):
        with patch(
            "crate.api.tasks.delete_tasks_by_status", return_value=5
        ) as mock_del:
            resp = test_app.post("/api/tasks/clean/completed")

        assert resp.status_code == 200
        data = resp.json()
        assert data["deleted"] == 5
        assert data["status"] == "completed"
        mock_del.assert_called_once_with("completed")

    def test_clean_cancelled(self, test_app):
        with patch(
            "crate.api.tasks.delete_tasks_by_status", return_value=3
        ) as mock_del:
            resp = test_app.post("/api/tasks/clean/cancelled")

        assert resp.status_code == 200
        assert resp.json()["deleted"] == 3
        mock_del.assert_called_once_with("cancelled")

    def test_clean_failed(self, test_app):
        with patch(
            "crate.api.tasks.delete_tasks_by_status", return_value=2
        ) as mock_del:
            resp = test_app.post("/api/tasks/clean/failed")

        assert resp.status_code == 200
        assert resp.json()["deleted"] == 2
        mock_del.assert_called_once_with("failed")

    def test_clean_invalid_status(self, test_app):
        resp = test_app.post("/api/tasks/clean/pending")

        assert resp.status_code == 400
        assert "Status must be one of" in resp.json()["detail"]

    def test_clean_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/tasks/clean/completed")


class TestTaskCleanup:
    """POST /api/tasks/cleanup — delete old finished tasks."""

    def test_cleanup_default_days(self, test_app):
        with (
            patch(
                "crate.api.tasks.delete_old_finished_tasks", return_value=10
            ) as mock_del,
        ):
            resp = test_app.post("/api/tasks/cleanup")

        assert resp.status_code == 200
        assert resp.json()["deleted"] == 10
        mock_del.assert_called_once()

    def test_cleanup_custom_days(self, test_app):
        with (
            patch(
                "crate.api.tasks.delete_old_finished_tasks", return_value=3
            ) as mock_del,
        ):
            resp = test_app.post("/api/tasks/cleanup", json={"older_than_days": 30})

        assert resp.status_code == 200
        assert resp.json()["deleted"] == 3
        mock_del.assert_called_once()

    def test_cleanup_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/tasks/cleanup")


class TestTaskRetry:
    """POST /api/tasks/retry — retry a failed task."""

    _DRIVER = {
        "id": "t-driver",
        "type": "soulseek_discography",
        "status": "failed",
        "progress": "",
        "params": {"batch_id": "00000000-0000-4000-8000-000000000001"},
        "error": None,
        "result": None,
        "created_at": "2024-01-01",
        "updated_at": "2024-01-01",
    }

    def test_retry_of_discography_driver_resumes_the_batch(self, test_app):
        # A clone would not own the batch and would skip: resume it instead.
        with (
            patch("crate.api.tasks.get_task", return_value=self._DRIVER),
            patch("crate.api.tasks.create_task") as mock_create,
            patch(
                "crate.api.tasks.resume_discography_batch",
                return_value=("t-resumed", False),
            ) as mock_resume,
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-driver"})

        assert resp.status_code == 200
        assert resp.json() == {"task_id": "t-resumed", "original_id": "t-driver"}
        mock_resume.assert_called_once_with(
            "00000000-0000-4000-8000-000000000001", actor_user_id=1
        )
        mock_create.assert_not_called()

    def test_retry_of_discography_driver_returns_409_when_batch_cannot_resume(
        self, test_app
    ):
        from crate.db.repositories.soulseek_discography import (
            DiscographyBatchConflict,
        )

        with (
            patch("crate.api.tasks.get_task", return_value=self._DRIVER),
            patch(
                "crate.api.tasks.resume_discography_batch",
                side_effect=DiscographyBatchConflict("batch b-1 is done"),
            ),
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-driver"})

        assert resp.status_code == 409
        assert resp.json()["detail"] == "batch b-1 is done"

    def test_retry_of_discography_driver_requires_acquisition_manager(self, test_app):
        # A task operator without acquisition rights must not resume a batch, and
        # the retry never falls back to cloning the driver.
        with (
            patch("crate.api.tasks.get_task", return_value=self._DRIVER),
            patch(
                "crate.api.permissions.has_capability",
                side_effect=lambda user, capability: capability == "ops.tasks.manage",
            ),
            patch("crate.api.tasks.create_task") as mock_create,
            patch("crate.api.tasks.resume_discography_batch") as mock_resume,
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-driver"})

        assert resp.status_code == 403
        mock_resume.assert_not_called()
        mock_create.assert_not_called()

    def test_retry_of_discography_driver_with_task_and_acquisition_rights_resumes(
        self, test_app
    ):
        granted = {"ops.tasks.manage", "library.import.manage"}
        with (
            patch("crate.api.tasks.get_task", return_value=self._DRIVER),
            patch(
                "crate.api.permissions.has_capability",
                side_effect=lambda user, capability: capability in granted,
            ),
            patch(
                "crate.api.tasks.resume_discography_batch",
                return_value=("t-resumed", True),
            ) as mock_resume,
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-driver"})

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "t-resumed"
        mock_resume.assert_called_once()

    def test_retry_of_discography_driver_without_a_valid_batch_id_returns_404(
        self, test_app
    ):
        driver = {**self._DRIVER, "params": {"batch_id": "not-a-uuid"}}
        with (
            patch("crate.api.tasks.get_task", return_value=driver),
            patch("crate.api.tasks.resume_discography_batch") as mock_resume,
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-driver"})

        assert resp.status_code == 404
        mock_resume.assert_not_called()

    def test_retry_of_discography_driver_returns_404_for_a_missing_batch(
        self, test_app
    ):
        from crate.db.repositories.soulseek_discography import (
            DiscographyBatchNotFound,
        )

        with (
            patch("crate.api.tasks.get_task", return_value=self._DRIVER),
            patch(
                "crate.api.tasks.resume_discography_batch",
                side_effect=DiscographyBatchNotFound("b-1"),
            ),
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-driver"})

        assert resp.status_code == 404

    def test_retry_success(self, test_app):
        mock_task = {
            "id": "t-fail",
            "type": "scan",
            "status": "failed",
            "progress": "",
            "params": {"only": "naming"},
            "error": "something broke",
            "result": None,
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with (
            patch("crate.api.tasks.get_task", return_value=mock_task),
            patch("crate.api.tasks.create_task", return_value="t-retry") as mock_create,
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-fail"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["task_id"] == "t-retry"
        assert data["original_id"] == "t-fail"
        mock_create.assert_called_once_with(
            "scan",
            {"only": "naming"},
            origin="admin",
            actor_user_id=1,
            retry_of="t-fail",
        )

    def test_retry_with_string_params(self, test_app):
        mock_task = {
            "id": "t-fail",
            "type": "enrich",
            "status": "failed",
            "progress": "",
            "params": '{"artist": "Tool"}',
            "error": None,
            "result": None,
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
        }
        with (
            patch("crate.api.tasks.get_task", return_value=mock_task),
            patch("crate.api.tasks.create_task", return_value="t-retry") as mock_create,
        ):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "t-fail"})

        assert resp.status_code == 200
        mock_create.assert_called_once_with(
            "enrich",
            {"artist": "Tool"},
            origin="admin",
            actor_user_id=1,
            retry_of="t-fail",
        )

    def test_retry_no_task_id(self, test_app):
        resp = test_app.post("/api/tasks/retry", json={"task_id": ""})

        assert resp.status_code == 400
        assert resp.json()["error"] == "task_id required"

    def test_retry_task_not_found(self, test_app):
        with patch("crate.api.tasks.get_task", return_value=None):
            resp = test_app.post("/api/tasks/retry", json={"task_id": "nope"})

        assert resp.status_code == 404
        assert resp.json()["error"] == "Task not found"

    def test_retry_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/tasks/retry", json={"task_id": "t1"})


class TestWorkerCancelAll:
    """POST /api/worker/cancel-all — cancel all pending and running tasks."""

    def test_cancel_all(self, test_app):
        running = [{"id": "r1", "type": "scan"}]
        pending = [{"id": "p1", "type": "sync"}, {"id": "p2", "type": "import"}]
        with (
            patch("crate.api.tasks.list_tasks", side_effect=[running, pending]),
            patch(
                "crate.db.repositories.task_control.request_cancellation",
                side_effect=lambda identifier: {
                    "task_id": identifier,
                    "status": "running" if identifier == "r1" else "cancelled",
                    "request_state": "cancellation_requested"
                    if identifier == "r1"
                    else "cancelled",
                    "cancellation_requested": True,
                    "affected_children": 0,
                },
            ) as mock_cancel,
            patch("crate.api.tasks.cancel_media_worker_job") as mock_cancel_job,
        ):
            resp = test_app.post("/api/worker/cancel-all")

        assert resp.status_code == 200
        assert resp.json()["cancelled"] == 3
        assert mock_cancel.call_args_list == [call("r1"), call("p1"), call("p2")]
        assert mock_cancel_job.call_count == 3

    def test_cancel_all_none(self, test_app):
        with (
            patch("crate.api.tasks.list_tasks", return_value=[]),
            patch(
                "crate.db.repositories.task_control.request_cancellation"
            ) as mock_cancel,
        ):
            resp = test_app.post("/api/worker/cancel-all")

        assert resp.status_code == 200
        assert resp.json()["cancelled"] == 0
        mock_cancel.assert_not_called()

    def test_cancel_all_continues_when_a_child_is_finalizing(
        self, pg_db, test_app, monkeypatch
    ):
        from crate.db.queries.tasks import get_task
        from crate.db.repositories.tasks import create_task, start_task, update_task

        monkeypatch.setattr(
            "crate.db.repositories.tasks_shared.publish_tasks_surface_signal",
            lambda: None,
        )
        parent = create_task("compute_analytics", dispatch=False)
        child = create_task("compute_analytics", parent_task_id=parent, dispatch=False)
        other = create_task("quality_check", dispatch=False)
        assert start_task(parent) is not None
        update_task(child, status="completing")
        with patch("crate.api.tasks.cancel_media_worker_job"):
            response = test_app.post("/api/worker/cancel-all")

        assert response.status_code == 200
        data = response.json()
        assert data["cancelled"] == 1
        assert data["skipped"] == 2
        outcomes = {item["task_id"]: item for item in data["items"]}
        assert outcomes[parent]["error_code"] == "STATE_CONFLICT"
        assert outcomes[parent]["request_state"] == "rejected"
        assert outcomes[child]["error_code"] == "STATE_CONFLICT"
        assert outcomes[other]["request_state"] == "cancelled"
        assert get_task(parent)["cancellation_requested_at"] is None
        assert get_task(child)["status"] == "completing"
        assert get_task(other)["status"] == "cancelled"

    @pytest.mark.parametrize("code", ["NOT_FOUND", "STATE_CONFLICT", "LIMIT_EXCEEDED"])
    def test_cancel_all_reports_rejected_items_and_continues(self, test_app, code):
        from crate.agent_diagnostics import DiagnosticError

        with (
            patch(
                "crate.api.tasks.list_tasks",
                side_effect=[[{"id": "blocked"}], [{"id": "accepted"}]],
            ),
            patch(
                "crate.db.repositories.task_control.request_cancellation",
                side_effect=[
                    DiagnosticError(code, "Cancellation cannot be accepted"),
                    {
                        "task_id": "accepted",
                        "status": "running",
                        "cancellation_requested": True,
                        "request_state": "cancellation_requested",
                        "affected_children": 0,
                    },
                ],
            ),
            patch("crate.api.tasks.cancel_media_worker_job"),
        ):
            response = test_app.post("/api/worker/cancel-all")

        assert response.status_code == 200
        data = response.json()
        assert data["cancelled"] == 1 and data["skipped"] == 1
        assert data["items"][0]["error_code"] == code
        assert data["items"][1]["status"] == "running"
        assert data["items"][1]["cancellation_requested"] is True

    def test_cancel_all_does_not_count_a_terminal_race_as_a_new_request(self, test_app):
        with (
            patch("crate.api.tasks.list_tasks", side_effect=[[{"id": "done"}], []]),
            patch(
                "crate.db.repositories.task_control.request_cancellation",
                return_value={
                    "task_id": "done",
                    "status": "completed",
                    "request_state": "already_terminal",
                    "cancellation_requested": False,
                    "affected_children": 0,
                },
            ),
            patch("crate.api.tasks.cancel_media_worker_job"),
        ):
            response = test_app.post("/api/worker/cancel-all")

        assert response.status_code == 200
        assert response.json()["cancelled"] == 0
        assert response.json()["skipped"] == 1
        assert response.json()["items"][0]["request_state"] == "already_terminal"

    def test_cancel_all_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/worker/cancel-all")


class TestWorkerSlots:
    """POST /api/worker/slots — update worker slot limits."""

    def test_set_slots(self, pg_db, test_app):
        from crate.db.repositories.runtime_policy import read_runtime_policy_state

        resp = test_app.post("/api/worker/slots", json={"slots": 5})

        assert resp.status_code == 200
        data = resp.json()
        assert data["max_slots"] == 5
        assert data["min_slots"] == 1
        assert read_runtime_policy_state()["policy"]["max_running"] == 5

    def test_set_slots_out_of_range(self, test_app):
        resp = test_app.post("/api/worker/slots", json={"slots": 0})

        assert resp.status_code == 422

    def test_set_slots_too_high(self, test_app):
        resp = test_app.post("/api/worker/slots", json={"slots": 65})

        assert resp.status_code == 422

    def test_set_min_slots_out_of_range(self, test_app):
        resp = test_app.post("/api/worker/slots", json={"min_slots": 100})

        assert resp.status_code == 422

    def test_set_slots_returns_defaults_when_not_set(self, pg_db, test_app):
        from crate.db.repositories.runtime_policy import read_runtime_policy_state

        state = read_runtime_policy_state()
        resp = test_app.post("/api/worker/slots", json={})

        assert resp.status_code == 200
        assert resp.json()["max_slots"] == state["policy"]["max_running"]
        assert resp.json()["min_slots"] == 1
        assert (
            read_runtime_policy_state()["configured_revision"]
            == state["configured_revision"]
        )

    def test_set_slots_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/worker/slots", json={"slots": 5})


class TestWorkerRestart:
    """POST /api/worker/restart — restart worker container."""

    def test_restart_success(self, test_app):
        with patch("crate.api.tasks.restart_container", return_value=True):
            resp = test_app.post("/api/worker/restart")

        assert resp.status_code == 200
        assert resp.json()["status"] == "restarting"

    def test_restart_failure(self, test_app):
        with patch("crate.api.tasks.restart_container", return_value=False):
            resp = test_app.post("/api/worker/restart")

        assert resp.status_code == 500
        assert resp.json()["error"] == "Restart failed"

    def test_restart_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/worker/restart")


class TestWorkerSchedules:
    """GET /api/worker/schedules, POST /api/worker/schedules."""

    def test_get_schedules(self, pg_db, test_app):
        resp = test_app.get("/api/worker/schedules")

        assert resp.status_code == 200
        data = resp.json()
        assert "library_pipeline" in data
        assert data["library_pipeline"]["interval_seconds"] == 86400
        assert data["library_pipeline"]["enabled"] is True

    def test_get_schedules_disabled(self, pg_db, test_app):
        from crate.db.repositories.runtime_policy import (
            read_schedules_state,
            update_schedules,
        )

        update_schedules(
            {"compute_analytics": 0},
            expected_revision=read_schedules_state()["revision"],
        )
        resp = test_app.get("/api/worker/schedules")

        assert resp.status_code == 200
        assert resp.json()["compute_analytics"]["enabled"] is False
        assert resp.json()["compute_analytics"]["interval_human"] == "disabled"

    def test_update_schedules(self, pg_db, test_app):
        resp = test_app.post(
            "/api/worker/schedules",
            json={"library_pipeline": 3600, "sync_shows": 7200},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["schedules"]["library_pipeline"] == 3600
        assert data["schedules"]["sync_shows"] == 7200
        assert data["schedules"]["enrich_artists"] == 86400

    def test_update_schedules_requires_admin(self, test_app):
        with patch(
            "crate.api.tasks.require_permission", side_effect=Exception("forbidden")
        ):
            with pytest.raises(Exception, match="forbidden"):
                test_app.post("/api/worker/schedules", json={})


class TestWorkerStatus:
    """GET /api/worker/status — worker status."""

    def test_returns_snapshot_data(self, test_app):
        with (
            patch(
                "crate.db.ops_snapshot.get_cached_ops_snapshot",
                return_value={
                    "live": {
                        "engine": "dramatiq",
                        "running_tasks": [
                            {"id": "r1", "type": "scan", "pool": "default"}
                        ],
                        "pending_tasks": [
                            {"id": "p1", "type": "sync", "pool": "default"}
                        ],
                    }
                },
            ),
        ):
            resp = test_app.get("/api/worker/status")

        assert resp.status_code == 200
        data = resp.json()
        assert data["engine"] == "dramatiq"
        assert data["running"] == 1
        assert data["pending"] == 1

    def test_falls_back_to_list_tasks(self, test_app):
        running = [{"id": "r1", "type": "scan", "pool": "default"}]
        pending = [{"id": "p1", "type": "sync", "pool": "default"}]
        with (
            patch(
                "crate.db.ops_snapshot.get_cached_ops_snapshot",
                side_effect=Exception("no snapshot"),
            ),
            patch("crate.api.tasks.list_tasks", side_effect=[running, pending]),
            patch("crate.api.tasks.get_cache", return_value={}),
        ):
            resp = test_app.get("/api/worker/status")

        assert resp.status_code == 200
        data = resp.json()
        assert data["running"] == 1
        assert data["pending"] == 1

    def test_requires_auth(self, test_app):
        with patch(
            "crate.api.tasks._require_auth", side_effect=Exception("unauthorized")
        ):
            with pytest.raises(Exception, match="unauthorized"):
                test_app.get("/api/worker/status")


class TestTaskCatalogAndScheduleRun:
    def test_catalog_lists_every_type_and_manual_action(self, test_app):
        resp = test_app.get("/api/admin/task-catalog")

        assert resp.status_code == 200
        data = resp.json()
        types = {item["type"]: item for item in data["types"]}
        assert types["repair_duplicate_tracks"]["label"] == "Duplicate Track Cleanup"
        assert types["repair_duplicate_tracks"]["category"] == "library"
        assert data["categories"]["library"] == "Library"
        action = next(a for a in data["actions"] if a["id"] == "sync-lyrics")
        assert action["path"] == "/api/manage/sync-lyrics"
        assert action["body"] == {"limit": 1000}
        assert action["task_label"] == "Lyrics Sync"

    def test_schedules_include_catalog_labels(self, pg_db, test_app):
        resp = test_app.get("/api/worker/schedules")

        assert resp.json()["repair_duplicate_tracks"]["label"] == (
            "Duplicate Track Cleanup"
        )

    @pytest.mark.parametrize(
        ("task_id", "status"), [("task-1", "queued"), (None, "already_queued")]
    )
    def test_run_schedule_now(self, test_app, task_id, status):
        with (
            patch(
                "crate.api.tasks.guarded_run_schedule",
                return_value={"task_id": task_id, "status": status},
            ) as enqueue,
        ):
            resp = test_app.post("/api/worker/schedules/repair_duplicate_tracks/run")

        assert resp.status_code == 200
        assert resp.json() == {
            "task_type": "repair_duplicate_tracks",
            "task_id": task_id,
            "status": status,
            "reason": None,
            "retry_after": None,
        }
        assert enqueue.call_args.args == ("repair_duplicate_tracks",)
        assert enqueue.call_args.kwargs["origin"] == "admin"
        assert enqueue.call_args.kwargs["actor_user_id"] == 1

    def test_run_schedule_now_rejects_unknown_schedules(self, test_app):
        with (
            patch("crate.api.tasks.guarded_run_schedule") as enqueue,
        ):
            resp = test_app.post("/api/worker/schedules/wipe_library/run")

        assert resp.status_code == 404
        enqueue.assert_not_called()
