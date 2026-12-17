"""app/scripts/download_models.sh: mirror first, upstream second, pinned SHA-256 always.

The analysis image build runs this script. Zenodo has answered HTTP 403 to
GitHub-hosted runners, so the PANNs files come from Crate's ``build-assets``
release first; whichever host answers, only the pinned bytes are kept. The tests
run the real script against a local HTTP server and never touch the internet.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "download_models.sh"
CHECKPOINT = b"fake cnn14 checkpoint " * 64
LABELS = b"index,mid,display_name\n0,/m/09x0r,Speech\n"
CHECKPOINT_NAME = "Cnn14_mAP=0.431.pth"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Server:
    """Serves ``routes`` (path -> list of (status, body), one per request)."""

    def __init__(self) -> None:
        self.routes: dict[str, list[tuple[int, bytes]]] = {}
        self.redirects: dict[str, str] = {}
        self.requests: list[str] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.requests.append(self.path)
                if self.path in server.redirects:
                    self.send_response(302)
                    self.send_header("Location", server.redirects[self.path])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                answers = server.routes.get(self.path) or [(404, b"not found")]
                status, body = answers.pop(0) if len(answers) > 1 else answers[0]
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def url(self, path: str) -> str:
        return self.base + path


@pytest.fixture
def server() -> Iterator[_Server]:
    srv = _Server()
    thread = threading.Thread(target=srv.httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.httpd.shutdown()
        srv.httpd.server_close()


def _run(
    tmp_path: Path, server: _Server, **overrides: str
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ["PATH"],
        "PANNS_DIR": str(tmp_path / "panns"),
        "DOWNLOAD_RETRIES": "0",
        # The local server speaks http; production keeps redirects https-only.
        "DOWNLOAD_REDIRECT_PROTOCOLS": "=http,https",
        "PANNS_CHECKPOINT_URLS": f"{server.url('/mirror/cnn14.pth')} "
        f"{server.url('/zenodo/cnn14.pth?download=1')}",
        "PANNS_CHECKPOINT_SHA256": _sha256(CHECKPOINT),
        "PANNS_LABELS_URLS": f"{server.url('/mirror/labels.csv')} "
        f"{server.url('/upstream/labels.csv')}",
        "PANNS_LABELS_SHA256": _sha256(LABELS),
        **overrides,
    }
    return subprocess.run(
        ["bash", str(SCRIPT), str(tmp_path / "models")],
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )


def _serve_upstream_only(server: _Server, mirror_status: int) -> None:
    server.routes["/mirror/cnn14.pth"] = [(mirror_status, b"blocked")]
    server.routes["/zenodo/cnn14.pth?download=1"] = [(200, CHECKPOINT)]
    server.routes["/upstream/labels.csv"] = [(200, LABELS)]


def test_the_mirror_is_tried_first_and_upstream_is_not_contacted(
    tmp_path: Path, server: _Server
) -> None:
    server.routes["/mirror/cnn14.pth"] = [(200, CHECKPOINT)]
    server.routes["/mirror/labels.csv"] = [(200, LABELS)]

    result = _run(tmp_path, server)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "panns" / CHECKPOINT_NAME).read_bytes() == CHECKPOINT
    assert (tmp_path / "panns" / "class_labels_indices.csv").read_bytes() == LABELS
    assert server.requests == ["/mirror/cnn14.pth", "/mirror/labels.csv"]
    # CC BY attribution ships beside the other model licences.
    notice = (tmp_path / "models" / "panns.NOTICE").read_text()
    assert "10.5281/zenodo.3987831" in notice
    assert "CC BY 4.0" in notice


def test_a_refused_mirror_falls_back_upstream_and_names_url_and_status(
    tmp_path: Path, server: _Server
) -> None:
    _serve_upstream_only(server, mirror_status=403)

    result = _run(tmp_path, server)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "panns" / CHECKPOINT_NAME).read_bytes() == CHECKPOINT
    assert f"GET {server.url('/mirror/cnn14.pth')} failed: HTTP 403" in result.stderr
    assert f"GET {server.url('/mirror/labels.csv')} failed: HTTP 404" in result.stderr


def test_a_mismatching_download_is_discarded_and_the_next_source_used(
    tmp_path: Path, server: _Server
) -> None:
    server.routes["/mirror/cnn14.pth"] = [(200, b"tampered" * 64)]
    server.routes["/zenodo/cnn14.pth?download=1"] = [(200, CHECKPOINT)]
    server.routes["/mirror/labels.csv"] = [(200, LABELS)]

    result = _run(tmp_path, server)

    assert result.returncode == 0, result.stderr
    assert re.search(
        r"SHA-256 mismatch for Cnn14_mAP=0\.431\.pth from \S+/mirror/", result.stderr
    )
    assert (tmp_path / "panns" / CHECKPOINT_NAME).read_bytes() == CHECKPOINT
    assert not list((tmp_path / "panns").glob("*.part"))


def test_the_build_fails_when_no_source_serves_the_pinned_bytes(
    tmp_path: Path, server: _Server
) -> None:
    server.routes["/mirror/cnn14.pth"] = [(403, b"blocked")]
    server.routes["/zenodo/cnn14.pth?download=1"] = [(200, b"other bytes" * 64)]

    result = _run(tmp_path, server)

    assert result.returncode != 0
    assert "SHA-256 mismatch" in result.stderr
    assert f"no source served {CHECKPOINT_NAME}" in result.stderr
    assert not (tmp_path / "panns" / CHECKPOINT_NAME).exists()
    assert not list((tmp_path / "panns").glob("*.part"))


def test_a_verified_file_on_disk_is_kept_and_a_stale_one_replaced(
    tmp_path: Path, server: _Server
) -> None:
    panns = tmp_path / "panns"
    panns.mkdir()
    (panns / CHECKPOINT_NAME).write_bytes(CHECKPOINT)
    # Large enough to pass the old size check, but not the pinned bytes.
    (panns / "class_labels_indices.csv").write_bytes(b"stale" * 400)
    server.routes["/mirror/labels.csv"] = [(200, LABELS)]

    result = _run(tmp_path, server)

    assert result.returncode == 0, result.stderr
    assert server.requests == ["/mirror/labels.csv"]
    assert (panns / "class_labels_indices.csv").read_bytes() == LABELS


def test_transient_errors_are_retried(tmp_path: Path, server: _Server) -> None:
    server.routes["/mirror/cnn14.pth"] = [(503, b"busy"), (200, CHECKPOINT)]
    server.routes["/mirror/labels.csv"] = [(200, LABELS)]

    result = _run(tmp_path, server, DOWNLOAD_RETRIES="2")

    assert result.returncode == 0, result.stderr
    assert server.requests.count("/mirror/cnn14.pth") == 2


def test_essentia_download_failures_name_url_and_status(
    tmp_path: Path, server: _Server
) -> None:
    result = _run(
        tmp_path,
        server,
        CRATE_DOWNLOAD_ESSENTIA_MODELS="1",
        ESSENTIA_MODELS_URL=server.url("/essentia"),
    )

    assert result.returncode != 0
    url = server.url(
        "/essentia/feature-extractors/discogs-effnet/discogs-effnet-bs64-1.pb"
    )
    assert f"GET {url} failed: HTTP 404" in result.stderr


def test_the_defaults_pin_the_published_assets() -> None:
    script = SCRIPT.read_text()
    mirror = "https://github.com/thecrateapp/crate/releases/download/build-assets"

    assert f'BUILD_ASSETS_URL="{mirror}"' in script
    # The mirror comes first, the upstream host second, for both files.
    assert re.search(
        r'PANNS_CHECKPOINT_URLS="\$\{PANNS_CHECKPOINT_URLS:-\$BUILD_ASSETS_URL/'
        r"Cnn14_mAP-0\.431\.pth https://zenodo\.org/",
        script,
    )
    assert re.search(
        r'PANNS_LABELS_URLS="\$\{PANNS_LABELS_URLS:-\$BUILD_ASSETS_URL/'
        r"class_labels_indices\.csv https://storage\.googleapis\.com/",
        script,
    )
    # Published on the build-assets release; Zenodo lists MD5 541141fa2ee191a8...
    assert "0dc499e40e9761ef5ea061ffc77697697f277f6a960894903df3ada000e34b31" in script
    assert "cdd1049833c4b86127c2773ac0d14a2754b6a6d0d1798002ed5c66e699708429" in script


def test_redirects_are_followed_and_by_default_only_to_https(
    tmp_path: Path, server: _Server
) -> None:
    server.redirects["/mirror/cnn14.pth"] = server.url("/objects/cnn14.pth")
    server.routes["/objects/cnn14.pth"] = [(200, CHECKPOINT)]
    server.routes["/mirror/labels.csv"] = [(200, LABELS)]

    followed = _run(tmp_path / "widened", server)
    assert followed.returncode == 0, followed.stderr
    assert "/objects/cnn14.pth" in server.requests

    server.requests.clear()
    strict = _run(tmp_path / "strict", server, DOWNLOAD_REDIRECT_PROTOCOLS="=https")
    # The http redirect is refused, so the upstream fallback (404 here) is tried.
    assert strict.returncode != 0
    assert "/objects/cnn14.pth" not in server.requests
    assert f"GET {server.url('/mirror/cnn14.pth')} failed" in strict.stderr


def test_the_script_defaults_to_https_only_redirects() -> None:
    script = SCRIPT.read_text()
    assert (
        'DOWNLOAD_REDIRECT_PROTOCOLS="${DOWNLOAD_REDIRECT_PROTOCOLS:-=https}"' in script
    )
    assert '--proto-redir "$DOWNLOAD_REDIRECT_PROTOCOLS"' in script
