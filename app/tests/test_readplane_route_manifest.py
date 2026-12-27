import json
from pathlib import Path

import pytest
from tests.compose_yaml import load_compose


ROOT = Path(__file__).resolve().parents[2]


def _manifest() -> dict:
    return json.loads((ROOT / "deploy/readplane/routes.json").read_text())


def test_route_manifest_covers_interactive_sse_and_stream_reads():
    manifest = _manifest()
    routes = manifest["routes"]

    assert all(route["methods"] in (["GET"], ["GET", "HEAD"]) for route in routes)
    by_name = {route["name"]: route for route in routes}
    for name in ("artists", "albums", "tracks"):
        assert by_name[name]["methods"] == ["GET", "HEAD"]
    by_class = {
        route_class: {
            route.get("path") or route.get("path_prefix")
            for route in routes
            if route["class"] == route_class
        }
        for route_class in ("interactive", "sse", "stream")
    }

    assert "/api/catalog/" in by_class["interactive"]
    assert "/api/me/home/" in by_class["interactive"]
    assert "/api/me/stats/dashboard" in by_class["interactive"]
    assert "/api/search" in by_class["interactive"]
    assert "/api/cache/events" in by_class["sse"]
    assert "/api/me/home/discovery-stream" in by_class["sse"]
    assert "/api/catalog/search-stream" in by_class["sse"]
    assert "/api/federation/remote/streams/" in by_class["stream"]
    assert "/api/tracks/" in by_class["stream"]


def test_listen_readplane_upstream_re_resolves_recreated_containers():
    # A recreated crate-api or crate-readplane gets a new IP. Without `resolve`
    # nginx keeps the address it looked up at startup and Listen gets 502s.
    nginx = (ROOT / "app/listen/nginx.conf").read_text()
    upstream = nginx.split("upstream crate_readplane_backend {", 1)[1].split("}", 1)[0]

    assert "zone crate_readplane_backend " in upstream
    assert "resolver 127.0.0.11 valid=10s;" in upstream
    servers = [
        line.strip()
        for line in upstream.splitlines()
        if line.strip().startswith("server ")
    ]
    assert servers == [
        "server crate-readplane:8686 max_fails=2 fail_timeout=5s resolve;",
        "server crate-api:8585 backup resolve;",
    ]


def test_listen_proxy_uses_bounded_route_specific_readplane_locations():
    nginx = (ROOT / "app/listen/nginx.conf").read_text()

    assert "map $request_method $read_backend" in nginx
    method_map = nginx.split("map $request_method $read_backend", 1)[1].split("}", 1)[0]
    assert "GET http://crate_readplane_backend;" in method_map
    assert "HEAD http://crate_readplane_backend;" in method_map
    assert "default http://crate-api:8585;" in method_map
    assert "upstream crate_readplane_backend" in nginx
    assert "server crate-api:8585 backup resolve;" in nginx
    assert "location = /api/cache/events" in nginx
    assert "location = /api/me/home/discovery-stream" in nginx
    search_stream = nginx.split("location = /api/catalog/search-stream {", 1)[1].split(
        "}", 2
    )[1]
    assert "proxy_pass $read_backend;" in search_stream
    assert "proxy_buffering off;" in search_stream
    assert "location ^~ /api/catalog/" in nginx
    assert "location = /api/me/stats/dashboard" in nginx
    assert "location ^~ /api/federation/remote/streams/" in nginx
    assert "proxy_connect_timeout 1s;" in nginx
    assert "proxy_read_timeout 15s;" in nginx
    assert "proxy_read_timeout 86400s;" not in nginx
    assert nginx.count("proxy_pass $read_backend;") >= 6
    assert "error_page 418 = @api_mutation;" in nginx
    mutation_proxy = nginx.split("location @api_mutation {", 1)[1].split("}", 1)[0]
    assert "proxy_pass $api_backend;" in mutation_proxy
    assert "proxy_read_timeout 30s;" in mutation_proxy

    generic_api = nginx.split("location /api/ {", 1)[1].split("}", 1)[0]
    assert "proxy_pass $api_backend;" in generic_api
    assert "proxy_buffering off" not in generic_api
    assert "proxy_read_timeout 30s;" in generic_api


def test_api_domain_routes_readplane_classes_with_explicit_priority():
    compose = load_compose((ROOT / "docker-compose.yaml").read_text())
    labels = compose["services"]["crate-readplane"]["labels"]

    for router in ("interactive", "sse", "stream"):
        rule = labels[f"traefik.http.routers.crate-readplane-{router}.rule"]
        assert "Host(`api.${DOMAIN}`)" in rule
        assert "Method(`GET`" in rule
        assert labels[f"traefik.http.routers.crate-readplane-{router}.priority"] >= 100

    assert (
        "PathPrefix(`/api/me/home/`)"
        in labels["traefik.http.routers.crate-readplane-interactive.rule"]
    )
    assert (
        "Path(`/api/me/stats/dashboard`)"
        in labels["traefik.http.routers.crate-readplane-interactive.rule"]
    )
    assert (
        "Path(`/api/cache/events`)"
        in labels["traefik.http.routers.crate-readplane-sse.rule"]
    )
    assert (
        "PathPrefix(`/api/federation/remote/streams/`)"
        in labels["traefik.http.routers.crate-readplane-stream.rule"]
    )


def test_traefik_v3_method_matchers_keep_get_and_head_routers_enabled():
    for compose_name in ("docker-compose.yaml", "docker-compose.home.yaml"):
        compose = load_compose((ROOT / compose_name).read_text())
        labels = compose["services"]["crate-readplane"]["labels"]

        for router_name in ("interactive", "stream"):
            rule = labels[f"traefik.http.routers.crate-readplane-{router_name}.rule"]
            assert "Method(`GET`, `HEAD`)" not in rule
            assert "(Method(`GET`) || Method(`HEAD`))" in rule


_DECKS_PATHS = (
    "/api/decks/containers",
    "/api/decks/containers/playlist/1/tracks",
    "/api/decks/cues/query",
    "/api/decks/cues/0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
    "/api/decks/corrections/query",
    "/api/decks/corrections/0b6f2c1e-5d6a-4c1b-9a51-2f0c8a3c9e10",
)


# AA3: the device browse, search and queue API validates native device tokens
# in FastAPI; the read plane has no handler for /api/me/device, so a session JWT
# there must reach FastAPI too.
_DEVICE_PATHS = (
    "/api/me/device/browse/root",
    "/api/me/device/browse/playlist:1",
    "/api/me/device/search",
    "/api/me/device/queue",
)


@pytest.mark.parametrize(
    "fastapi_paths", [_DECKS_PATHS, _DEVICE_PATHS], ids=["decks", "device"]
)
def test_fastapi_only_routes_stay_off_the_readplane(fastapi_paths):
    # S3 checks audio files and session auth in FastAPI; the read plane has no
    # handler for /api/decks, so no edge may route it there.
    import fnmatch
    import re

    def matched(pattern_matches) -> list[str]:
        return [path for path in fastapi_paths if pattern_matches(path)]

    for route in _manifest()["routes"]:
        exact, prefix = route.get("path"), route.get("path_prefix")
        assert not matched(lambda p: p == exact or (prefix and p.startswith(prefix)))

    for compose_name in ("docker-compose.yaml", "docker-compose.home.yaml"):
        compose = load_compose((ROOT / compose_name).read_text())
        labels = compose["services"]["crate-readplane"]["labels"]
        for key, rule in labels.items():
            if not key.endswith(".rule"):
                continue
            for kind, value in re.findall(r"(PathPrefix|Path)\(`([^`]+)`\)", rule):
                assert not matched(
                    lambda p: (
                        p.startswith(value) if kind == "PathPrefix" else p == value
                    )
                ), (compose_name, key, value)

    nginx = (ROOT / "app/listen/nginx.conf").read_text()
    for modifier, value in re.findall(r"location\s+(=|\^~|~)\s+(\S+)\s*\{", nginx):
        if modifier == "~":
            assert not matched(lambda p: re.search(value, p)), value
        elif modifier == "^~":
            assert not matched(lambda p: p.startswith(value)), value
        else:
            assert not matched(lambda p: p == value), value

    caddy = (ROOT / "data/caddy/Caddyfile.readplane.dev").read_text()
    readplane_block = caddy.split("@readplane_listen {", 1)[1].split("}", 1)[0]
    for line in readplane_block.splitlines():
        if line.strip().startswith("path "):
            for pattern in line.split()[1:]:
                assert not matched(lambda p: fnmatch.fnmatchcase(p, pattern)), pattern

    server = (ROOT / "app/readplane/internal/routes/server.go").read_text()
    assert '"/api/decks' not in server
    assert '"/api/me/device' not in server
