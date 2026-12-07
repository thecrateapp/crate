from __future__ import annotations

import socketserver
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from crate import docker_ctl
from tests.compose_yaml import load_compose


class _Responder(socketserver.StreamRequestHandler):
    responses: list[bytes] = []

    def handle(self):
        self.rfile.readline()
        while self.rfile.readline() not in (b"\r\n", b""):
            pass
        self.wfile.write(self.responses.pop(0))


@pytest.fixture
def docker_socket(monkeypatch):
    directory = tempfile.mkdtemp(dir="/tmp")
    path = str(Path(directory) / "d.sock")
    server = socketserver.UnixStreamServer(path, _Responder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(docker_ctl, "DOCKER_SOCKET", path)
    yield _Responder.responses
    server.shutdown()
    server.server_close()


def _http(status: str, body: str = "") -> bytes:
    return (f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n\r\n{body}").encode()


def test_call_returns_the_real_status_and_body(docker_socket):
    docker_socket.extend(
        [_http("204 No Content"), _http("404 Not Found", '{"message":"x"}')]
    )

    assert docker_ctl._call("POST", "/containers/a/restart") == (204, None)
    assert docker_ctl._call("POST", "/containers/b/restart") == (404, {"message": "x"})


def test_call_raises_when_docker_is_unreachable(monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(docker_ctl, "DOCKER_SOCKET", "/tmp/crate-missing-docker.sock")

    with pytest.raises(docker_ctl.DockerUnavailableError):
        docker_ctl._call("GET", "/containers/json")


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (204, "done"),
        (304, "unchanged"),
        (404, "not_found"),
        (409, "failed"),
        (500, "failed"),
    ],
)
def test_container_actions_report_their_actual_outcome(monkeypatch, status, expected):
    monkeypatch.setattr(docker_ctl, "_call", lambda *_args, **_kwargs: (status, None))

    assert docker_ctl.container_action("traefik", "restart") == expected


def test_legacy_actions_no_longer_report_success_when_docker_is_down(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise docker_ctl.DockerUnavailableError("socket closed")

    monkeypatch.setattr(docker_ctl, "_call", unavailable)

    assert docker_ctl.restart_container("crate-worker") is False
    assert docker_ctl.stop_container("traefik") is False
    assert docker_ctl.start_container("traefik") is False


def _container(name, project, service, *, state="running", status="Up 3 hours"):
    return {
        "Id": f"{name:0<64}"[:64],
        "Names": [f"/{name}"],
        "Image": f"ghcr.io/crate/{service}:1",
        "State": state,
        "Status": status,
        "Labels": {
            "com.docker.compose.project": project,
            "com.docker.compose.service": service,
        },
    }


@pytest.fixture
def inventory_docker(monkeypatch):
    from crate import stack_inventory

    rows = [
        _container("crate-api", "crate", "crate-api", status="Up 2 hours (healthy)"),
        _container("traefik", "crate", "traefik"),
        _container(
            "crate-worker", "crate", "crate-worker", status="Up 1 hour (unhealthy)"
        ),
        _container("crate-prometheus", "crate", "crate-prometheus"),
        _container(
            "crate-observability-crate-grafana-1",
            "crate-observability",
            "crate-grafana",
            status="Up 5 minutes (health: starting)",
        ),
        _container("nginx", "crate-observability", "nginx"),
        _container("nginx-other", "someone-else", "nginx"),
    ]
    monkeypatch.setattr(docker_ctl, "_call", lambda *_args, **_kwargs: (200, rows))
    monkeypatch.setattr(docker_ctl, "application_project", lambda: "crate")
    monkeypatch.setenv("CRATE_OBSERVABILITY_PROJECT", "crate-observability")
    monkeypatch.setenv("CRATE_HOST_ID", "crate-production")
    monkeypatch.setenv("CRATE_HOST_NAME", "Crate production")
    return stack_inventory


def test_inventory_lists_both_deployments_with_scoped_identities(inventory_docker):
    inventory = inventory_docker.build_inventory()
    services = {service["id"]: service for service in inventory["services"]}

    assert inventory["availability"] == "available"
    assert inventory["host"] == {"id": "crate-production", "name": "Crate production"}
    assert [stack["id"] for stack in inventory["stacks"]] == [
        "application",
        "observability",
    ]
    assert "someone-else/nginx" not in services
    assert services["crate/crate-api"]["stack_id"] == "application"
    assert services["crate-observability/nginx"]["stack_id"] == "observability"
    assert services["crate/crate-prometheus"]["stack_id"] == "observability"
    assert services["crate/crate-api"]["container_id"] == "crate-api".ljust(64, "0")


def test_inventory_reports_healthcheck_state_separately_from_runtime(inventory_docker):
    services = {
        service["id"]: service
        for service in inventory_docker.build_inventory()["services"]
    }

    assert services["crate/crate-api"]["health"] == "healthy"
    assert services["crate/crate-worker"]["health"] == "unhealthy"
    assert services["crate-observability/crate-grafana"]["health"] == "starting"
    assert services["crate/traefik"]["health"] == "none"
    assert services["crate/crate-worker"]["runtime_state"] == "running"


def test_inventory_keeps_existing_action_authorization(inventory_docker):
    services = {
        service["id"]: service
        for service in inventory_docker.build_inventory()["services"]
    }

    assert services["crate/traefik"]["actions"] == ["restart", "stop", "start"]
    assert services["crate/crate-api"]["actions"] == []
    assert services["crate-observability/nginx"]["actions"] == []


def test_inventory_fails_closed_when_docker_cannot_list(monkeypatch):
    from crate import stack_inventory

    monkeypatch.setattr(
        docker_ctl, "_call", lambda *_args, **_kwargs: (500, {"message": "x"})
    )
    monkeypatch.setattr(docker_ctl, "application_project", lambda: "crate")

    with pytest.raises(docker_ctl.DockerUnavailableError):
        stack_inventory.build_inventory()


def test_stack_surface_serves_unavailable_inventory_instead_of_healthy_empty(
    monkeypatch,
):
    from crate.db import admin_stack_surface

    def failing_build(**kwargs):
        raise docker_ctl.DockerUnavailableError("socket closed")

    monkeypatch.setattr(admin_stack_surface, "get_or_build_ui_snapshot", failing_build)

    payload = admin_stack_surface.get_cached_stack_surface()

    assert payload["inventory"]["availability"] == "unavailable"
    assert payload["inventory"]["services"] == []
    assert payload["stack"]["available"] is False


@pytest.fixture
def action_docker(monkeypatch):
    from crate.api import stack

    calls = []
    state = {"project": "crate", "outcome": "done", "unavailable": False}

    def container_project(name):
        if state["unavailable"]:
            raise docker_ctl.DockerUnavailableError("socket closed")
        return state["project"]

    def container_action(name, action):
        calls.append((name, action))
        return state["outcome"]

    monkeypatch.setattr(stack, "container_project", container_project)
    monkeypatch.setattr(stack, "container_action", container_action)
    monkeypatch.setattr(stack, "application_project", lambda: "crate")
    monkeypatch.setattr(stack, "publish_stack_surface_signal", lambda: None)
    return state, calls


@pytest.mark.parametrize(
    ("outcome", "status", "body_status"),
    [("done", 200, "restarting"), ("unchanged", 200, "unchanged")],
)
def test_actions_report_done_or_unchanged(
    test_app, action_docker, outcome, status, body_status
):
    state, calls = action_docker
    state["outcome"] = outcome

    response = test_app.post("/api/stack/container/traefik/restart")

    assert response.status_code == status
    assert response.json() == {"status": body_status, "name": "traefik"}
    assert calls == [("traefik", "restart")]


def test_actions_refuse_containers_outside_this_deployment(test_app, action_docker):
    state, calls = action_docker
    state["project"] = "someone-else"

    response = test_app.post("/api/stack/container/nginx/stop")

    assert response.status_code == 403
    assert calls == []


def test_actions_keep_the_existing_allowlist(test_app, action_docker):
    _state, calls = action_docker

    response = test_app.post("/api/stack/container/crate-api/restart")

    assert response.status_code == 403
    assert calls == []


@pytest.mark.parametrize(
    ("setup", "status"),
    [("missing", 404), ("unavailable", 503), ("failed", 500)],
)
def test_actions_distinguish_missing_unreachable_and_failed(
    test_app, action_docker, setup, status
):
    state, _calls = action_docker
    if setup == "missing":
        state["project"] = None
    elif setup == "unavailable":
        state["unavailable"] = True
    else:
        state["outcome"] = "failed"

    response = test_app.post("/api/stack/container/traefik/start")

    assert response.status_code == status


def test_snapshot_response_keeps_the_inventory(test_app, monkeypatch):
    from crate.api import stack

    payload = {
        "snapshot": {
            "scope": "ops:stack",
            "subject_key": "global",
            "version": 1,
            "built_at": "2026-11-01T12:00:00+00:00",
            "stale_after": "2026-11-01T12:00:30+00:00",
            "stale": False,
            "generation_ms": 3,
        },
        "stack": {"available": True, "total": 0, "running": 0, "containers": []},
        "inventory": {
            "schema_version": 1,
            "availability": "available",
            "reason": None,
            "host": {"id": "h", "name": "Host"},
            "stacks": [
                {"id": "application", "kind": "application", "project": "crate"}
            ],
            "services": [
                {
                    "id": "crate/traefik",
                    "stack_id": "application",
                    "service": "traefik",
                    "project": "crate",
                    "container_id": "a" * 64,
                    "container_name": "traefik",
                    "image": "traefik:v3",
                    "runtime_state": "running",
                    "health": "none",
                    "status": "Up 1 hour",
                    "actions": ["restart", "stop", "start"],
                }
            ],
        },
    }
    monkeypatch.setattr(stack, "get_cached_stack_surface", lambda fresh=False: payload)

    response = test_app.get("/api/admin/stack-snapshot")

    assert response.status_code == 200
    assert response.json()["inventory"]["services"][0]["id"] == "crate/traefik"


def test_inventory_links_grafana_only_when_configured(inventory_docker, monkeypatch):
    monkeypatch.delenv("CRATE_GRAFANA_URL", raising=False)
    assert inventory_docker.build_inventory()["links"] == {"grafana": None}

    monkeypatch.setenv("CRATE_GRAFANA_URL", "https://grafana.example/")
    assert inventory_docker.build_inventory()["links"] == {
        "grafana": "https://grafana.example"
    }


def _brain_inventory(*services):
    return {
        "services": [
            {"id": f"crate/{name}", "service": name, "project": "crate"}
            for name in services
        ]
    }


def _store_catalog_state(rows):
    """Store ``(status, catalog_version, checked_at)`` rows for as many artists."""
    from sqlalchemy import text

    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        for number, (status, version, checked_at) in enumerate(rows, 1):
            artist_id = session.execute(
                text(
                    "INSERT INTO library_artists (name, slug) "
                    "VALUES (:name, :slug) RETURNING id"
                ),
                {"name": f"Artist {number}", "slug": f"artist-{number}"},
            ).scalar_one()
            session.execute(
                text(
                    "INSERT INTO library_artist_catalog_state "
                    "(artist_id, status, catalog_version, checked_at) "
                    "VALUES (:id, :status, :version, :checked_at)"
                ),
                {
                    "id": artist_id,
                    "status": status,
                    "version": version,
                    "checked_at": checked_at,
                },
            )


def _facts(inventory, service="crate-brain"):
    entry = next(item for item in inventory["services"] if item["service"] == service)
    return {fact["label"]: fact for fact in entry.get("facts", [])}


NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def test_brain_facts_come_from_stored_state_without_http(pg_db, monkeypatch):
    import httpx

    from crate import stack_inventory
    from crate.db.queries.catalog_brain_stack import brain_stack_facts

    def no_http(*_args, **_kwargs):
        raise AssertionError("the stack snapshot must not call crate-brain")

    monkeypatch.setattr(httpx.Client, "send", no_http)
    _store_catalog_state(
        [
            ("found", "2026-11-01", datetime(2026, 11, 2, 9, 0, tzinfo=UTC)),
            ("found", "2026-12-04-2", datetime(2026, 12, 5, 8, 30, tzinfo=UTC)),
            ("pending", None, datetime(2026, 12, 1, 8, 0, tzinfo=UTC)),
            ("error", "2026-12-04-2", datetime(2026, 12, 4, 8, 0, tzinfo=UTC)),
        ]
    )
    inventory = _brain_inventory("crate-brain", "crate-api")

    stack_inventory.attach_brain_facts(inventory, brain_stack_facts, now=NOW)

    facts = _facts(inventory)
    assert facts["Catalog version"]["value"] == "2026-12-04-2"
    assert facts["Catalog age"] == {
        "label": "Catalog age",
        "value": "2 days",
        "tone": "neutral",
    }
    assert facts["Last sweep"]["value"] == "2026-12-05 08:30 UTC"
    assert facts["Pending"]["value"] == "1"
    assert facts["Errors"] == {"label": "Errors", "value": "1", "tone": "warning"}
    assert "facts" not in inventory["services"][1]


def test_brain_facts_are_none_before_any_sweep(pg_db):
    from crate.db.queries.catalog_brain_stack import brain_stack_facts

    assert brain_stack_facts() is None


def test_brain_facts_absent_when_service_not_deployed():
    from crate import stack_inventory

    def never(*_args, **_kwargs):
        raise AssertionError("no query for a service that is not deployed")

    inventory = _brain_inventory("crate-api", "crate-worker")

    stack_inventory.attach_brain_facts(inventory, never, now=NOW)

    assert all("facts" not in service for service in inventory["services"])


@pytest.mark.parametrize(
    ("version", "age", "tone"),
    [
        ("2026-10-23", "44 days", "neutral"),
        ("2026-10-22", "45 days", "neutral"),
        ("2026-10-21", "46 days", "warning"),
    ],
)
def test_a_catalog_older_than_45_days_is_marked_as_a_warning(version, age, tone):
    from crate import stack_inventory

    inventory = _brain_inventory("crate-brain")
    facts = {
        "catalog_version": version,
        "last_checked_at": datetime(2026, 12, 5, tzinfo=UTC),
        "by_status": {"pending": 0, "error": 0},
    }

    stack_inventory.attach_brain_facts(inventory, lambda: facts, now=NOW)

    assert _facts(inventory)["Catalog age"] == {
        "label": "Catalog age",
        "value": age,
        "tone": tone,
    }
    assert _facts(inventory)["Errors"]["tone"] == "neutral"


def test_a_version_without_a_date_has_no_age():
    from crate import stack_inventory

    inventory = _brain_inventory("crate-brain")
    facts = {
        "catalog_version": "first",
        "last_checked_at": None,
        "by_status": {"pending": 2, "error": 0},
    }

    stack_inventory.attach_brain_facts(inventory, lambda: facts, now=NOW)

    assert set(_facts(inventory)) == {"Catalog version", "Pending", "Errors"}


def test_unreadable_state_leaves_the_inventory_without_facts(caplog):
    from crate import stack_inventory

    def broken():
        raise RuntimeError("database is down")

    inventory = _brain_inventory("crate-brain")

    stack_inventory.attach_brain_facts(inventory, broken, now=NOW)

    assert "facts" not in inventory["services"][0]
    assert "crate-brain" in caplog.text


def test_stack_surface_attaches_the_brain_facts(pg_db, monkeypatch):
    from crate.db import admin_stack_surface

    _store_catalog_state(
        [("found", "2026-12-04", datetime(2026, 12, 5, 8, 0, tzinfo=UTC))]
    )
    monkeypatch.setattr(admin_stack_surface, "is_available", lambda: True)
    monkeypatch.setattr(admin_stack_surface, "list_containers", lambda **_kw: [])
    monkeypatch.setattr(
        admin_stack_surface,
        "build_inventory",
        lambda: _brain_inventory("crate-brain", "crate-api"),
    )

    payload = admin_stack_surface.build_stack_surface_payload()

    assert _facts(payload["inventory"])["Catalog version"]["value"] == "2026-12-04"


def test_the_stack_response_carries_the_service_facts(test_app, monkeypatch):
    from crate.api import stack

    payload = {
        "snapshot": {
            "scope": "ops:stack",
            "subject_key": "global",
            "version": 1,
            "built_at": "2026-11-01T12:00:00+00:00",
            "stale_after": "2026-11-01T12:00:30+00:00",
            "stale": False,
            "generation_ms": 3,
        },
        "stack": {"available": True, "total": 0, "running": 0, "containers": []},
        "inventory": {
            "schema_version": 1,
            "availability": "available",
            "reason": None,
            "host": {"id": "h", "name": "Host"},
            "stacks": [
                {"id": "application", "kind": "application", "project": "crate"}
            ],
            "services": [
                {
                    "id": "crate/crate-brain",
                    "stack_id": "application",
                    "service": "crate-brain",
                    "project": "crate",
                    "container_id": "b" * 64,
                    "container_name": "crate-brain",
                    "image": "crate-brain:local",
                    "runtime_state": "running",
                    "health": "healthy",
                    "status": "Up 1 hour (healthy)",
                    "actions": [],
                    "facts": [
                        {"label": "Errors", "value": "3", "tone": "warning"},
                    ],
                },
                {
                    "id": "crate/traefik",
                    "stack_id": "application",
                    "service": "traefik",
                    "project": "crate",
                    "container_id": "a" * 64,
                    "container_name": "traefik",
                    "image": "traefik:v3",
                    "runtime_state": "running",
                    "health": "none",
                    "status": "Up 1 hour",
                    "actions": [],
                },
            ],
        },
    }
    monkeypatch.setattr(stack, "get_cached_stack_surface", lambda fresh=False: payload)

    services = test_app.get("/api/admin/stack-snapshot").json()["inventory"]["services"]

    assert services[0]["facts"] == [
        {"label": "Errors", "value": "3", "tone": "warning"}
    ]
    assert services[1]["facts"] == []


def test_daemon_name_reads_the_docker_host_and_tolerates_failures(monkeypatch):
    monkeypatch.setattr(
        docker_ctl, "_call", lambda method, path: (200, {"Name": " crate-prod "})
    )
    assert docker_ctl.daemon_name() == "crate-prod"

    monkeypatch.setattr(docker_ctl, "_call", lambda method, path: (500, {}))
    assert docker_ctl.daemon_name() is None

    def unreachable(method, path):
        raise docker_ctl.DockerUnavailableError("down")

    monkeypatch.setattr(docker_ctl, "_call", unreachable)
    assert docker_ctl.daemon_name() is None


def test_host_identity_prefers_configuration_then_the_docker_host(monkeypatch):
    from crate import stack_inventory

    monkeypatch.delenv("CRATE_HOST_ID", raising=False)
    monkeypatch.delenv("CRATE_HOST_NAME", raising=False)
    monkeypatch.setattr(docker_ctl, "daemon_name", lambda: "crate-prod")
    monkeypatch.setattr(stack_inventory.socket, "gethostname", lambda: "6012e7fdcdb6")
    assert stack_inventory.host_identity() == {"id": "crate-prod", "name": "crate-prod"}

    monkeypatch.setattr(docker_ctl, "daemon_name", lambda: None)
    assert stack_inventory.host_identity()["id"] == "6012e7fdcdb6"

    monkeypatch.setenv("CRATE_HOST_ID", "hetzner-1")
    monkeypatch.setenv("CRATE_HOST_NAME", "Crate production")
    assert stack_inventory.host_identity() == {
        "id": "hetzner-1",
        "name": "Crate production",
    }


@pytest.mark.parametrize(
    "compose",
    [
        "docker-compose.yaml",
        "docker-compose.home.yaml",
        "app/installer/internal/assets/files/docker-compose.home.yaml",
    ],
)
def test_the_api_receives_the_stack_map_settings(compose):

    root = Path(__file__).resolve().parents[2]
    environment = load_compose((root / compose).read_text())["services"]["crate-api"][
        "environment"
    ]
    names = (
        set(environment)
        if isinstance(environment, dict)
        else {item.split("=", 1)[0] for item in environment}
    )
    assert {
        "CRATE_HOST_ID",
        "CRATE_HOST_NAME",
        "CRATE_GRAFANA_URL",
        "CRATE_OBSERVABILITY_PROJECT",
    } <= names
