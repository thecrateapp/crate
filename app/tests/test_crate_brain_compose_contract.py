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

# Production and home join in with the services of task C2.
FILES = ["docker-compose.dev.yaml"]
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
@pytest.mark.parametrize("filename", FILES)
def test_compose_renders_without_any_brain_variable(filename):
    env = {k: v for k, v in os.environ.items() if not k.startswith("CRATE_BRAIN_")}
    env.pop("COMPOSE_PROFILES", None)
    result = subprocess.run(
        ["docker", "compose", "-f", filename, "config", "-q"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
