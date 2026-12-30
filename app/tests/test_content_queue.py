"""process_new_content runs on the content lane, in pools of its own."""

import sys
from pathlib import Path

import dramatiq
import pytest
from dramatiq.brokers.stub import StubBroker
from tests.compose_yaml import load_compose

from crate import worker
from crate.content_queue import (
    CONTENT_QUEUE,
    CONTENT_WORKER_PROCESSES_ENV,
    content_processes,
)

ROOT = Path(__file__).resolve().parents[2]

# Short user-initiated work that must keep the default processes.
DEFAULT_LANE_TASKS = (
    "tidal_download",
    "agent_tidal_download",
    "soulseek_download",
    "materialize_artwork_variants",
    "import_queue_item",
    "library_upload",
)


def _queues(command):
    return command[command.index("--queues") + 1 :]


def _option(command, name):
    return command[command.index(name) + 1]


@pytest.fixture(autouse=True)
def _default_pool_sizes(monkeypatch):
    for name in (
        CONTENT_WORKER_PROCESSES_ENV,
        "CRATE_AI_WORKER_THREADS",
        "CRATE_AI_BULK_WORKER_THREADS",
    ):
        monkeypatch.delenv(name, raising=False)


# ── Routing ───────────────────────────────────────────────────────


def test_process_new_content_is_routed_to_the_content_lane():
    from crate.actors import TASK_POOL_CONFIG, get_actor, get_queue_for_task

    assert TASK_POOL_CONFIG["process_new_content"].queue == CONTENT_QUEUE
    assert get_queue_for_task("process_new_content") == CONTENT_QUEUE
    assert get_actor("process_new_content").queue_name == CONTENT_QUEUE


def test_downloads_and_artwork_stay_on_default():
    from crate.actors import TASK_POOL_CONFIG

    for task_type in DEFAULT_LANE_TASKS:
        assert TASK_POOL_CONFIG[task_type].queue == "default", task_type


def test_only_process_new_content_uses_the_content_lane():
    from crate.actors import TASK_POOL_CONFIG

    assert {
        task_type
        for task_type, config in TASK_POOL_CONFIG.items()
        if config.queue == CONTENT_QUEUE
    } == {"process_new_content"}


def test_messages_left_on_default_still_run_after_the_move():
    """Dramatiq resolves the actor by name: a message sent to default before the
    deploy still runs on a default consumer once the actor lives on content."""
    broker = StubBroker()
    broker.emit_after("process_boot")
    ran = []

    @dramatiq.actor(broker=broker, queue_name="default", actor_name="stay")
    def stay():
        pass

    @dramatiq.actor(broker=broker, queue_name=CONTENT_QUEUE, actor_name="moved")
    def moved(task_id):
        ran.append(task_id)

    legacy = dramatiq.Message(
        queue_name="default",
        actor_name="moved",
        args=("task-1",),
        kwargs={},
        options={},
    )
    broker.enqueue(legacy)

    consumer = dramatiq.Worker(broker, queues={"default"}, worker_timeout=50)
    consumer.start()
    try:
        broker.join("default", timeout=5000)
        consumer.join()
    finally:
        consumer.stop()

    assert ran == ["task-1"]


def test_new_sends_go_to_the_content_lane(monkeypatch):
    from crate import actors

    sent = []
    actor = actors.get_actor("process_new_content")
    monkeypatch.setattr(
        actor.broker, "enqueue", lambda message, **_kw: sent.append(message)
    )

    actors.dispatch_to_dramatiq("process_new_content", "task-2")

    assert [message.queue_name for message in sent] == [CONTENT_QUEUE]


# ── Launcher ──────────────────────────────────────────────────────


def test_crate_worker_runs_the_content_lane_in_its_own_pool():
    commands = worker._dramatiq_commands(
        ["default", "fast", CONTENT_QUEUE, "ai", "ai_bulk"], 3
    )

    assert [_queues(command) for command in commands] == [
        ["default", "fast"],
        ["default", "fast"],
        ["default", "fast"],
        [CONTENT_QUEUE],
        ["ai"],
        ["ai_bulk"],
    ]
    content = commands[3]
    assert content[:4] == [sys.executable, "-m", "dramatiq", "crate.actors"]
    assert (_option(content, "--processes"), _option(content, "--threads")) == (
        "1",
        "1",
    )


def test_content_pool_count_follows_environment(monkeypatch):
    monkeypatch.setenv(CONTENT_WORKER_PROCESSES_ENV, "2")

    commands = worker._dramatiq_commands(["default", CONTENT_QUEUE], 2)

    assert [_queues(command) for command in commands] == [
        ["default"],
        ["default"],
        [CONTENT_QUEUE],
        [CONTENT_QUEUE],
    ]


@pytest.mark.parametrize(
    "raw,expected", [("0", 1), ("-3", 1), ("many", 1), ("", 1), ("3", 3), ("99", 8)]
)
def test_content_pool_count_stays_bounded(monkeypatch, raw, expected):
    monkeypatch.setenv(CONTENT_WORKER_PROCESSES_ENV, raw)

    assert content_processes() == expected


def test_workers_without_the_content_lane_start_no_content_pool(monkeypatch):
    """crate-fast-worker inherits the variable but only consumes fast."""
    monkeypatch.setenv(CONTENT_WORKER_PROCESSES_ENV, "3")

    commands = worker._dramatiq_commands(["fast"], 2)

    assert [_queues(command) for command in commands] == [["fast"], ["fast"]]


def test_a_content_only_worker_starts_only_content_pools():
    commands = worker._dramatiq_commands([CONTENT_QUEUE], 4)

    assert [_queues(command) for command in commands] == [[CONTENT_QUEUE]]


def test_content_pools_take_a_message_only_when_their_thread_is_free():
    (command,) = worker._dramatiq_commands([CONTENT_QUEUE], 1)
    (general,) = worker._dramatiq_commands(["default"], 1)

    assert worker._pool_environment(command)["dramatiq_queue_prefetch"] == "1"
    assert worker._pool_environment(general) is None


def test_default_worker_queues_include_the_content_lane():
    assert CONTENT_QUEUE in worker._normalise_queues(None)


def test_cli_default_queues_include_the_content_lane(monkeypatch):
    import crate.__main__ as cli

    captured = {}
    monkeypatch.delenv("CRATE_WORKER_QUEUES", raising=False)
    monkeypatch.setattr(cli, "load_config", lambda: {})
    monkeypatch.setattr(worker, "run_worker", captured.update)
    monkeypatch.setattr("sys.argv", ["crate", "worker"])
    cli.main()

    assert CONTENT_QUEUE in worker._normalise_queues(captured["worker_queues"])


def test_worker_slots_count_content_pools_only_where_consumed(monkeypatch):
    for name in (
        "FAST_WORKER_PROCESSES",
        "MAINTENANCE_WORKER_PROCESSES",
        "ANALYSIS_WORKER_PROCESSES",
        "PLAYBACK_WORKER_PROCESSES",
    ):
        monkeypatch.setenv(name, "0")
    monkeypatch.setenv(CONTENT_WORKER_PROCESSES_ENV, "2")

    assert (
        worker._configured_worker_slots(
            {"worker_processes": 3, "worker_queues": "default,fast,content"}
        )
        == 5
    )
    assert (
        worker._configured_worker_slots(
            {"worker_processes": 3, "worker_queues": "default,fast"}
        )
        == 3
    )


# ── Catalogs ──────────────────────────────────────────────────────


def test_queue_catalogs_list_the_content_lane():
    from crate.api.schemas.analytics import WorkerPoolBreakdownResponse
    from crate.db import ops_runtime_views
    from crate.db.queries import tasks as task_queries
    from crate.observability.metric_catalog_data import LABEL_VALUES

    assert CONTENT_QUEUE in task_queries.QUEUE_POOLS
    assert CONTENT_QUEUE in ops_runtime_views.DEFAULT_QUEUE_BREAKDOWN["running"]
    assert CONTENT_QUEUE in WorkerPoolBreakdownResponse.model_fields
    assert CONTENT_QUEUE in LABEL_VALUES["queue"]


def test_queue_breakdown_counts_content_tasks():
    import inspect

    from crate.db.queries import tasks as task_queries

    source = inspect.getsource(task_queries)
    assert "'content', COUNT(*) FILTER (\n" in source
    assert "WHERE status = 'pending' AND pool = 'content'" in source


# ── Compose, readiness and install manifest ───────────────────────


def _environment(services, name):
    service = services[name]
    parent = service.get("extends", {}).get("service")
    inherited = _environment(services, parent) if parent else {}
    environment = service.get("environment", {})
    if isinstance(environment, list):
        environment = dict(entry.split("=", 1) for entry in environment)
    return {**inherited, **environment}


def _worker_queues(service) -> set[str]:
    command = service.get("command")
    if not isinstance(command, list) or command[:1] != ["worker"]:
        return set()
    if "--queues" not in command:
        return set()
    return set(command[command.index("--queues") + 1].split(","))


def _music_is_read_only(service) -> bool:
    return any(
        str(volume).split(":")[1:2] == ["/music"] and str(volume).endswith(":ro")
        for volume in service.get("volumes") or []
    )


@pytest.mark.parametrize(
    "filename,consumers",
    [
        ("docker-compose.yaml", {"crate-worker"}),
        ("docker-compose.dev.yaml", {"worker"}),
        ("docker-compose.home.yaml", {"crate-worker"}),
        (
            "app/installer/internal/assets/files/docker-compose.home.yaml",
            {"crate-worker"},
        ),
        ("docker-compose.federation-dev.yaml", {"node-a-worker", "node-b-worker"}),
    ],
)
def test_crate_worker_consumes_the_content_lane_with_music_writable(
    filename, consumers
):
    services = load_compose((ROOT / filename).read_text())["services"]
    found = {
        name
        for name, service in services.items()
        if CONTENT_QUEUE in _worker_queues(service)
    }
    assert found == consumers
    for name in consumers:
        assert not _music_is_read_only(services[name]), name
        environment = _environment(services, name)
        assert (
            environment[CONTENT_WORKER_PROCESSES_ENV]
            == "${" + CONTENT_WORKER_PROCESSES_ENV + ":-1}"
        )


@pytest.mark.parametrize(
    "filename",
    [
        "deploy/operator/compose.operator.yaml",
        "app/installer/internal/assets/files/compose.operator.yaml",
    ],
)
def test_crate_worker_health_requires_a_content_consumer(filename):
    services = load_compose((ROOT / filename).read_text())["services"]
    queues = services["crate-worker"]["environment"]["CRATE_READINESS_QUEUES"]
    assert CONTENT_QUEUE in queues.split(",")
    for name, service in services.items():
        if name == "crate-worker":
            continue
        environment = service.get("environment") or {}
        other = str(environment.get("CRATE_READINESS_QUEUES", "")).split(",")
        assert CONTENT_QUEUE not in other, name


@pytest.mark.parametrize(
    "filename",
    [
        "deploy/install/integrations.yaml",
        "app/installer/internal/assets/files/integrations.yaml",
    ],
)
def test_install_manifest_declares_content_pool_tuning(filename):
    manifest = load_compose((ROOT / filename).read_text())
    assert CONTENT_WORKER_PROCESSES_ENV in manifest["tuning"]
