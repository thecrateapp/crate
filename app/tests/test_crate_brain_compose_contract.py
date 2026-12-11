"""crate-brain as a Crate service: it is opt-in, read-only for the catalog and never required."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.compose_yaml import load_compose

ROOT = Path(__file__).resolve().parents[2]
BRAIN_SERVICES = ("crate-brain", "crate-brain-activator")
LOOPBACK_PORT = re.compile(r"^127\.0\.0\.1:\$\{[A-Z_]+:-\d+\}:\d+$")

PROD_FILES = [
    "docker-compose.yaml",
    "docker-compose.home.yaml",
    "app/installer/internal/assets/files/docker-compose.home.yaml",
]
FILES = ["docker-compose.dev.yaml", *PROD_FILES]
IMAGE_REF = re.compile(
    r"^\$\{CRATE_BRAIN_IMAGE:-ghcr\.io/[^/]+/crate-brain:[0-9a-f]{40}@sha256:[0-9a-f]{64}\}$"
)
ALL_COMPOSE_FILES = [
    "docker-compose.yaml",
    "docker-compose.dev.yaml",
    "docker-compose.home.yaml",
    "app/installer/internal/assets/files/docker-compose.home.yaml",
]


def _services(filename: str) -> dict:
    return load_compose((ROOT / filename).read_text())["services"]


def _brain(filename: str) -> dict:
    services = _services(filename)
    present = {name: services[name] for name in BRAIN_SERVICES if name in services}
    assert "crate-brain" in present, f"{filename} declares no crate-brain service"
    return present


@pytest.mark.parametrize("filename", FILES)
def test_brain_services_are_behind_the_brain_profile(filename):
    for name, service in _brain(filename).items():
        assert service.get("profiles") == ["brain"], name


@pytest.mark.parametrize("filename", FILES)
def test_catalog_is_mounted_read_only_by_the_api(filename):
    volumes = _brain(filename)["crate-brain"]["volumes"]
    # The source may hold `:-` defaults, so match the destination at the end.
    catalog = [v for v in volumes if re.search(r":/catalog(:|$)", v)]

    assert len(catalog) == 1
    assert catalog[0].endswith(":/catalog:ro")


def test_brain_publishes_no_port_or_only_loopback_in_dev():
    ports = _brain("docker-compose.dev.yaml")["crate-brain"].get("ports", [])

    assert ports, "the dev catalog is probed from the host on loopback"
    for port in ports:
        assert LOOPBACK_PORT.match(port), port


def test_brain_image_is_local_and_never_pulled_in_dev():
    service = _brain("docker-compose.dev.yaml")["crate-brain"]

    assert service["image"] == "${CRATE_BRAIN_IMAGE:-crate-brain:local}"
    assert service["pull_policy"] == "never"


def test_dev_brain_has_no_activator_and_no_catalog_write():
    # The rehearsal catalog is static, and a writer could prune its files.
    assert "crate-brain-activator" not in _services("docker-compose.dev.yaml")


@pytest.mark.parametrize("filename", ALL_COMPOSE_FILES)
def test_no_service_depends_on_crate_brain(filename):
    for name, service in _services(filename).items():
        depends = service.get("depends_on", {})
        assert not set(depends) & set(BRAIN_SERVICES), name


@pytest.mark.parametrize("filename", ALL_COMPOSE_FILES)
def test_brain_url_has_no_default(filename):
    # An empty URL keeps the feature off. A default would queue a sweep on
    # every install that does not run the service, and each artist would end in
    # `error`.
    assert not re.search(r"CRATE_BRAIN_URL:-[^}]", (ROOT / filename).read_text())
    assert "CRATE_BRAIN_URL:?" not in (ROOT / filename).read_text()


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs the docker CLI")
def test_dev_compose_renders_without_any_brain_variable():
    env = {k: v for k, v in os.environ.items() if not k.startswith("CRATE_BRAIN_")}
    env.pop("COMPOSE_PROFILES", None)
    result = subprocess.run(
        ["docker", "compose", "-f", "docker-compose.dev.yaml", "config", "-q"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


# What the production files require before they render at all, on top of the
# defaults of `.env.example`. Dummy values: nothing here starts a container.
REQUIRED_ENV = {
    "DATA_DIR": "/data",
    "MEDIA_DIR": "/media",
    "MUSIC_DIR": "/music",
    "DOWNLOADS_DIR": "/downloads",
    "DOMAIN": "example.test",
    "TZ": "UTC",
    "PUID": "1000",
    "PGID": "1000",
    "REDIS_PASSWORD": "redis",
    "JWT_SECRET": "jwt",
    "CRATE_INSTANCE_NAME": "test",
    "CRATE_PUBLIC_API_BASE_URL": "https://api.example.test",
    "CRATE_FEDERATION_SUBJECT_SECRET": "subject",
    "CRATE_FEDERATION_CURSOR_SECRET": "cursor",
    "CRATE_READPLANE_SERVICE_TOKEN": "readplane",
}


def _services_rendered(filename: str, tmp_path: Path, profiles: str) -> set[str]:
    env_file = tmp_path / "env"
    lines = (ROOT / ".env.example").read_text().splitlines()
    env_file.write_text(
        "\n".join(lines + [f"{k}={v}" for k, v in REQUIRED_ENV.items()])
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("CRATE_BRAIN_") and k != "COMPOSE_PROFILES"
    }
    result = subprocess.run(
        ["docker", "compose", "--env-file", str(env_file), "-f", filename]
        + ([] if not profiles else ["--profile", profiles])
        + ["config", "--services"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return set(result.stdout.split())


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs the docker CLI")
@pytest.mark.parametrize("filename", PROD_FILES)
def test_production_brain_runs_only_with_its_profile(filename, tmp_path):
    assert not set(BRAIN_SERVICES) & _services_rendered(filename, tmp_path, "")
    assert set(BRAIN_SERVICES) <= _services_rendered(filename, tmp_path, "brain")


@pytest.mark.parametrize("filename", PROD_FILES)
def test_production_brain_publishes_no_port(filename):
    # The API has no authentication, so it is reachable only on the `crate` network.
    for name, service in _brain(filename).items():
        assert "ports" not in service, name
        assert service["networks"] == ["crate"], name
        assert service["labels"]["traefik.enable"] in (False, "false"), name


@pytest.mark.parametrize("filename", PROD_FILES)
def test_production_brain_image_is_pinned_by_digest(filename):
    for name, service in _brain(filename).items():
        assert IMAGE_REF.match(service["image"]), (name, service["image"])
        assert "build" not in service, name


@pytest.mark.parametrize("filename", PROD_FILES)
def test_production_brain_is_locked_down(filename):
    api = _brain(filename)["crate-brain"]

    assert api["read_only"] is True
    assert api["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in api["security_opt"]
    assert api["user"] == "${PUID:-1000}:${PGID:-1000}"
    assert {"mem_limit", "cpus", "pids_limit"} <= set(api)
    assert api["healthcheck"]["start_period"] == "30s"


@pytest.mark.parametrize("filename", PROD_FILES)
def test_only_the_activator_can_write_the_catalog(filename):
    services = _brain(filename)
    activator = services["crate-brain-activator"]

    writable = [v for v in activator["volumes"] if re.search(r":/catalog$", v)]
    assert len(writable) == 1
    assert activator["image"] == services["crate-brain"]["image"]
    assert activator["user"] == (
        "${CRATE_BRAIN_UID:-${PUID:-1000}}:${CRATE_BRAIN_GID:-${PGID:-1000}}"
    )
    assert "--health-url" in activator["command"]
    assert "http://crate-brain:8077/v1/health" in activator["command"]
    assert activator["read_only"] is True


@pytest.mark.parametrize("filename", PROD_FILES)
def test_both_services_share_the_default_catalog_directory(filename):
    services = _brain(filename)
    sources = {
        re.sub(r":(ro)?$", "", v.rsplit(":/catalog", 1)[0])
        for s in services.values()
        for v in s["volumes"]
        if ":/catalog" in v
    }

    assert sources == {"${CRATE_BRAIN_CATALOG_DIR:-${DATA_DIR}/crate-brain/catalog}"}
