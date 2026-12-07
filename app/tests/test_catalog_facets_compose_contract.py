"""Catalog facets (crate-brain): which services receive the catalog URL and token."""

from pathlib import Path

import pytest

from tests.compose_yaml import load_compose

ROOT = Path(__file__).resolve().parents[2]
URL_AND_TIMEOUT = ("CRATE_BRAIN_URL", "CRATE_BRAIN_TIMEOUT_SECONDS")
TOKEN = "CRATE_BRAIN_TOKEN"
FILES = [
    ("docker-compose.yaml", "crate-"),
    ("docker-compose.dev.yaml", ""),
    ("docker-compose.home.yaml", "crate-"),
    ("app/installer/internal/assets/files/docker-compose.home.yaml", "crate-"),
]


def _environment(services, name):
    service = services[name]
    parent = service.get("extends", {}).get("service")
    inherited = _environment(services, parent) if parent else {}
    environment = service.get("environment", {})
    if isinstance(environment, list):
        environment = dict(entry.split("=", 1) for entry in environment)
    return {**inherited, **environment}


@pytest.mark.parametrize("filename,prefix", FILES)
def test_api_gets_the_catalog_url_but_never_the_token(filename, prefix):
    services = load_compose((ROOT / filename).read_text())["services"]
    environment = _environment(services, prefix + "api")

    for variable in URL_AND_TIMEOUT:
        assert environment.get(variable) == "${" + variable + ":-}", variable
    assert TOKEN not in environment


@pytest.mark.parametrize("filename,prefix", FILES)
def test_catalog_workers_get_the_url_and_the_token(filename, prefix):
    services = load_compose((ROOT / filename).read_text())["services"]

    for name in ("worker", "maintenance-worker"):
        environment = _environment(services, prefix + name)
        for variable in (*URL_AND_TIMEOUT, TOKEN):
            assert environment.get(variable) == "${" + variable + ":-}", (
                name,
                variable,
            )
