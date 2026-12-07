"""Admin API of the Crate Brain integration: status, connection and its test.

Runs against PostgreSQL (`pg_db`) through the FastAPI client. The catalog
service is an `httpx.MockTransport`; nothing leaves the process.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from crate.catalog_brain.client import BrainClient
from crate.db.tx import read_scope
from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

BASE = "/api/admin/brain"
VERSION = "2026-12-05"
METADATA = "library.metadata.write"
SETTINGS = "settings.manage"
HEALTH = {
    "catalog_version": VERSION,
    "artists": 2_400_000,
    "with_genres": 800_000,
    "albums": 3_100_000,
    "tracks": 9_000_000,
    "missing_sources": [],
}
COVERAGE = {
    "artists": 2_400_000,
    "with_genres": 800_000,
    "albums": 3_100_000,
    "tracks": 9_000_000,
}
CAPABILITY_KEYS = ["artist_facets", "albums", "tracks", "sonic_peers"]


class FakeCatalog:
    """The catalog service; records every request it sees."""

    def __init__(self, health: dict[str, Any] | None = None) -> None:
        self.health = dict(HEALTH if health is None else health)
        self.status = 200
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/elsewhere/v1/health":
            return httpx.Response(200, json=self.health)
        if self.status in (301, 302, 307):
            return httpx.Response(
                self.status,
                headers={
                    "Location": f"{request.url.scheme}://brain.test/elsewhere/v1/health"
                },
            )
        if self.status != 200:
            return httpx.Response(self.status, text="synthetic body /srv/secret")
        return httpx.Response(200, json=self.health)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


@pytest.fixture
def api(pg_db, test_app, monkeypatch):
    """Client whose user holds the capabilities in `api.caps`; no catalog env."""
    caps = {METADATA, SETTINGS}

    async def resolve_user(self, request):
        with read_scope() as session:
            uid = session.execute(text("SELECT min(id) FROM users")).scalar_one()
        return {"id": uid, "role": "user", "username": "brain-admin"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", resolve_user)
    monkeypatch.setattr(
        "crate.api.permissions.has_capability",
        lambda user, cap: bool(user) and cap in caps,
    )
    for name in ("CRATE_BRAIN_URL", "CRATE_BRAIN_TIMEOUT_SECONDS", "CRATE_BRAIN_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    test_app.caps = caps
    return test_app


@pytest.fixture
def catalog(api, monkeypatch) -> FakeCatalog:
    """Every BrainClient the API builds talks to this fake."""
    from crate.catalog_brain import client as client_module

    fake = FakeCatalog()
    real = BrainClient

    class Faked(real):  # type: ignore[misc, valid-type]
        def __init__(self, base_url: str, **kwargs: Any) -> None:
            kwargs["transport"] = fake.transport()
            super().__init__(base_url, **kwargs)

    monkeypatch.setattr(client_module, "BrainClient", Faked)
    from crate.api import brain as module

    monkeypatch.setattr(module, "BrainClient", Faked)
    return fake


def _no_network(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise AssertionError("the catalog was asked")

    monkeypatch.setattr(BrainClient, "_call", refuse)


def _setting(key: str) -> str | None:
    from crate.db.cache_settings import get_setting

    return get_setting(key)


def _audit_rows() -> list[dict]:
    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT action, target_type, target_name, details_json "
                "FROM audit_log WHERE action LIKE 'catalog_brain%' ORDER BY id"
            )
        ).mappings()
        return [dict(row) for row in rows]


# --- status ------------------------------------------------------------------


def test_status_when_not_configured_asks_nothing(api, monkeypatch):
    _no_network(monkeypatch)

    response = api.get(f"{BASE}/status")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "configured": False,
        "reachable": False,
        "catalog_version": None,
        "coverage": None,
        "source": None,
        "capabilities": body["capabilities"],
    }
    assert [item["key"] for item in body["capabilities"]] == CAPABILITY_KEYS
    states = {item["key"]: item["state"] for item in body["capabilities"]}
    assert states == {
        "artist_facets": "not_configured",
        "albums": "not_integrated",
        "tracks": "not_integrated",
        "sonic_peers": "not_integrated",
    }


def test_status_reports_version_coverage_source_and_capabilities(
    api, catalog, monkeypatch
):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://crate-brain:8077")

    body = api.get(f"{BASE}/status").json()

    assert body["configured"] is True
    assert body["reachable"] is True
    assert body["catalog_version"] == VERSION
    assert body["coverage"] == COVERAGE
    assert body["source"] == "environment"
    capabilities = {item["key"]: item for item in body["capabilities"]}
    assert capabilities["artist_facets"]["state"] == "active"
    assert capabilities["artist_facets"]["label"] == "Artist facets"
    assert all(
        capabilities[key]["state"] == "not_integrated"
        for key in ("albums", "tracks", "sonic_peers")
    )
    assert all(item["detail"] for item in body["capabilities"])
    # Never the URL or the token.
    assert "crate-brain:8077" not in str(body)
    assert len(catalog.requests) == 1


def test_status_reads_the_url_setting(api, catalog):
    from crate.db.cache_settings import set_setting

    set_setting("catalog_brain_url", "http://from-setting.test")

    body = api.get(f"{BASE}/status").json()

    assert body["source"] == "setting"
    assert body["reachable"] is True
    assert str(catalog.requests[0].url) == "http://from-setting.test/v1/health"


def test_status_without_coverage_fields(api, catalog, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://crate-brain:8077")
    catalog.health = {"catalog_version": VERSION}

    body = api.get(f"{BASE}/status").json()

    assert body["reachable"] is True
    assert body["coverage"] is None


def test_status_when_the_catalog_is_unreachable(api, catalog, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://crate-brain:8077")
    catalog.status = 503

    body = api.get(f"{BASE}/status").json()

    assert body["configured"] is True
    assert body["reachable"] is False
    assert body["catalog_version"] is None
    assert body["coverage"] is None
    assert "secret" not in str(body)


def test_status_asks_for_a_short_timeout(api, monkeypatch):
    from crate.api import brain as module

    asked: dict[str, Any] = {}

    def fake_client(**kwargs):
        asked.update(kwargs)

    monkeypatch.setattr(module, "brain_client", fake_client)

    assert api.get(f"{BASE}/status").status_code == 200
    assert 0 < asked["timeout"] <= 5


def test_a_malformed_catalog_url_is_reported_not_raised(api, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://x:abc")

    status = api.get(f"{BASE}/status")

    assert status.status_code == 200, status.text
    assert status.json()["configured"] is True
    assert status.json()["reachable"] is False


# --- connection --------------------------------------------------------------


def test_connection_when_nothing_is_configured(api):
    body = api.get(f"{BASE}/connection").json()

    assert body == {
        "url": None,
        "timeout_seconds": 15.0,
        "source": None,
        "timeout_source": None,
        "editable": True,
    }


def test_connection_from_the_environment_is_read_only(api, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://crate-brain:8077")
    monkeypatch.setenv("CRATE_BRAIN_TOKEN", "synthetic-token")

    response = api.get(f"{BASE}/connection")

    assert response.status_code == 200
    assert response.json() == {
        "url": "http://crate-brain:8077",
        "timeout_seconds": 15.0,
        "source": "environment",
        "timeout_source": None,
        "editable": False,
    }
    assert "synthetic-token" not in response.text


def test_connection_masks_credentials_found_in_a_stored_url(api):
    from crate.db.cache_settings import set_setting

    set_setting("catalog_brain_url", "http://user:secret@brain.test:8077/?token=abc")

    response = api.get(f"{BASE}/connection")

    assert response.json()["url"] == "http://brain.test:8077/"
    assert "secret" not in response.text
    assert "abc" not in response.text


def test_save_validates_normalises_and_audits(api):
    from crate.db.cache_settings import set_setting

    # A URL stored before validation existed; the audit only shows it masked.
    set_setting("catalog_brain_url", "http://user:secret@old.test:8077/x?token=abc")

    response = api.put(
        f"{BASE}/connection",
        json={"url": " http://Crate-Brain:8077/ ", "timeout_seconds": 7.5},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "url": "http://crate-brain:8077",
        "timeout_seconds": 7.5,
        "source": "setting",
        "timeout_source": "setting",
        "editable": True,
    }
    assert _setting("catalog_brain_url") == "http://crate-brain:8077"
    assert float(_setting("catalog_brain_timeout_seconds") or 0) == 7.5
    rows = _audit_rows()
    assert [row["action"] for row in rows] == ["catalog_brain_connection_updated"]
    assert rows[0]["target_type"] == "setting"
    assert rows[0]["target_name"] == "catalog_brain"
    details = rows[0]["details_json"]
    if isinstance(details, str):
        details = json.loads(details)
    assert details == {
        "url": {"before": "http://old.test:8077/x", "after": "http://crate-brain:8077"},
        "timeout": {"before": None, "after": 7.5},
    }
    assert "secret" not in json.dumps(details)
    assert "abc" not in json.dumps(details)


def test_save_changes_only_the_given_fields(api):
    api.put(f"{BASE}/connection", json={"url": "http://a.test", "timeout_seconds": 5})

    response = api.put(f"{BASE}/connection", json={"timeout_seconds": 9})

    assert response.json()["url"] == "http://a.test"
    assert response.json()["timeout_seconds"] == 9.0


@pytest.mark.parametrize("cleared", [None, "", "   "])
def test_save_clears_the_url(api, cleared):
    api.put(f"{BASE}/connection", json={"url": "http://a.test", "timeout_seconds": 5})

    response = api.put(
        f"{BASE}/connection", json={"url": cleared, "timeout_seconds": None}
    )

    assert response.status_code == 200, response.text
    assert response.json()["url"] is None
    assert response.json()["source"] is None
    assert response.json()["timeout_seconds"] == 15.0
    assert not _setting("catalog_brain_url")
    assert api.get(f"{BASE}/status").json()["configured"] is False


@pytest.mark.parametrize(
    "body",
    [
        {"url": "ftp://crate-brain"},
        {"url": "http://user:secret@crate-brain:8077"},
        {"url": "http://crate-brain:8077/?q=1"},
        {"url": "http://169.254.169.254"},
        {"url": "http://" + "a" * 2100},
        {"url": 42},
        {"timeout_seconds": 0},
        {"timeout_seconds": 61},
        {"timeout_seconds": "soon"},
        {"token": "synthetic-token"},
    ],
)
def test_save_rejects_invalid_values_without_echoing_them(api, body):
    response = api.put(f"{BASE}/connection", json=body)

    assert response.status_code == 422
    assert "secret" not in response.text
    assert "synthetic-token" not in response.text
    assert not _setting("catalog_brain_url")
    assert not _setting("catalog_brain_timeout_seconds")
    assert _audit_rows() == []


@pytest.mark.parametrize(
    "body", [{"url": "http://a.test"}, {"timeout_seconds": 5}, {"url": None}]
)
def test_the_environment_wins_over_a_save(api, monkeypatch, body):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://crate-brain:8077")

    response = api.put(f"{BASE}/connection", json=body)

    assert response.status_code == 409
    assert "CRATE_BRAIN_URL" in response.json()["detail"]
    assert not _setting("catalog_brain_url")
    assert not _setting("catalog_brain_timeout_seconds")


def test_a_timeout_from_the_environment_cannot_be_saved(api, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_TIMEOUT_SECONDS", "20")

    refused = api.put(f"{BASE}/connection", json={"timeout_seconds": 5})
    url_only = api.put(f"{BASE}/connection", json={"url": "http://a.test"})

    assert refused.status_code == 409
    assert "CRATE_BRAIN_TIMEOUT_SECONDS" in refused.json()["detail"]
    assert url_only.status_code == 200, url_only.text
    assert url_only.json()["timeout_seconds"] == 20.0
    assert url_only.json()["timeout_source"] == "environment"


# --- connection test ---------------------------------------------------------


def test_testing_a_typed_url(api, catalog, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_TOKEN", "synthetic-token")

    response = api.post(
        f"{BASE}/connection/test", json={"url": "http://other-brain.test:8077/"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reachable"] is True
    assert body["catalog_version"] == VERSION
    assert body["coverage"] == COVERAGE
    assert body["error_code"] is None
    assert isinstance(body["latency_ms"], int) and body["latency_ms"] >= 0
    [request] = catalog.requests
    assert str(request.url) == "http://other-brain.test:8077/v1/health"
    # The token never goes to an address the admin typed.
    assert "authorization" not in request.headers
    # Testing saves nothing.
    assert not _setting("catalog_brain_url")


def test_testing_the_configured_url_sends_its_token(api, catalog, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://crate-brain:8077")
    monkeypatch.setenv("CRATE_BRAIN_TOKEN", "synthetic-token")

    response = api.post(f"{BASE}/connection/test")
    typed_same = api.post(
        f"{BASE}/connection/test", json={"url": "http://crate-brain:8077/"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["reachable"] is True
    assert typed_same.json()["reachable"] is True
    assert [request.headers.get("authorization") for request in catalog.requests] == [
        "Bearer synthetic-token",
        "Bearer synthetic-token",
    ]


def test_testing_when_nothing_is_configured_is_409(api, monkeypatch):
    _no_network(monkeypatch)

    response = api.post(f"{BASE}/connection/test", json={})

    assert response.status_code == 409


@pytest.mark.parametrize("status", [503, 404])
def test_testing_an_unreachable_catalog(api, catalog, status):
    catalog.status = status

    body = api.post(
        f"{BASE}/connection/test", json={"url": "http://other-brain.test"}
    ).json()

    assert body["reachable"] is False
    assert body["catalog_version"] is None
    assert body["coverage"] is None
    assert body["error_code"] == "http_status"
    assert "secret" not in str(body)


def test_testing_a_dead_host(api, catalog, monkeypatch):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("synthetic refusal /srv/secret", request=request)

    monkeypatch.setattr(catalog, "handler", refuse)

    body = api.post(
        f"{BASE}/connection/test", json={"url": "http://other-brain.test"}
    ).json()

    assert body["reachable"] is False
    assert body["error_code"] == "connection"
    assert "secret" not in str(body)


@pytest.mark.parametrize("status", [301, 302, 307])
def test_testing_never_follows_a_redirect(api, catalog, status):
    catalog.status = status

    body = api.post(
        f"{BASE}/connection/test", json={"url": "http://other-brain.test"}
    ).json()

    assert body["reachable"] is False
    assert body["error_code"] == "http_status"
    assert [request.url.path for request in catalog.requests] == ["/v1/health"]


@pytest.mark.parametrize(
    "url",
    [
        "ftp://crate-brain",
        "http://user:secret@crate-brain",
        "http://169.254.169.254",
        "http://metadata.google.internal",
        "http://2852039166",
        "http://0xa9fea9fe",
        "http://[64:ff9b::a9fe:a9fe]",
        "http://0251.0376.0251.0376",
        "http://169。254。169。254",
        "http://metadata。google。internal",
    ],
)
def test_testing_an_invalid_url_asks_nothing(api, monkeypatch, url):
    _no_network(monkeypatch)

    response = api.post(f"{BASE}/connection/test", json={"url": url})

    assert response.status_code == 422
    assert "secret" not in response.text


def test_testing_uses_a_short_timeout(api, catalog, monkeypatch):
    from crate.api import brain as module

    seen: list[float] = []
    real_init = module.BrainClient.__init__

    def spy(self, base_url, **kwargs):
        seen.append(kwargs["timeout"])
        real_init(self, base_url, **kwargs)

    monkeypatch.setattr(module.BrainClient, "__init__", spy)

    api.post(f"{BASE}/connection/test", json={"url": "http://other-brain.test"})

    assert seen and 0 < seen[0] <= 5


class _Drip(httpx.SyncByteStream):
    """A health answer sent one byte at a time, each within the read timeout."""

    def __iter__(self):
        yield b'{"catalog_version": "2026-12-05", "pad": "'
        for _ in range(100):
            time.sleep(0.1)
            yield b"x"
        yield b'"}'


def test_probes_cut_a_dripping_answer_at_the_deadline(api, catalog):
    from crate.db.cache_settings import set_setting

    set_setting("catalog_brain_url", "http://brain.test")
    set_setting("catalog_brain_timeout_seconds", "1")
    catalog.handler = lambda request: httpx.Response(200, stream=_Drip())

    for method, path in (("POST", "/connection/test"), ("GET", "/status")):
        started = time.monotonic()
        response = api.request(
            method, f"{BASE}{path}", json={} if method == "POST" else None
        )

        assert response.status_code == 200, response.text
        assert response.json()["reachable"] is False
        # Ten seconds of drip, cut at the one-second deadline; the margin absorbs a
        # loaded CI runner while still proving the answer was not read to the end.
        assert time.monotonic() - started < 5
    assert response.json()["catalog_version"] is None


def test_probes_refuse_an_oversized_health_answer(api, catalog):
    from crate.db.cache_settings import set_setting

    set_setting("catalog_brain_url", "http://brain.test")
    catalog.health["pad"] = "x" * (64 * 1024)

    tested = api.post(f"{BASE}/connection/test", json={})
    status = api.get(f"{BASE}/status")

    assert tested.json()["reachable"] is False
    assert tested.json()["error_code"] == "too_large"
    assert status.json()["reachable"] is False
    assert status.json()["coverage"] is None


# --- permissions ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body", "capability"),
    [
        ("GET", "/status", None, METADATA),
        ("GET", "/connection", None, SETTINGS),
        ("PUT", "/connection", {"url": "http://a.test"}, SETTINGS),
        ("POST", "/connection/test", {"url": "http://a.test"}, SETTINGS),
    ],
)
def test_each_route_needs_its_capability(
    api, monkeypatch, method, path, body, capability
):
    _no_network(monkeypatch)
    other = SETTINGS if capability == METADATA else METADATA
    api.caps.clear()
    api.caps.add(other)

    response = api.request(method, f"{BASE}{path}", json=body)

    assert response.status_code == 403
    assert not _setting("catalog_brain_url")

    api.caps.add(capability)
    allowed = api.request(method, f"{BASE}{path}", json=body)
    assert allowed.status_code != 403
