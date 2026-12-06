import base64
import json
from pathlib import Path

import yaml


ROOT = Path(__file__).parents[2]
DESKTOP = ROOT / "app/listen-desktop"
CONFIG = DESKTOP / "src-tauri/tauri.conf.json"
CAPABILITIES = DESKTOP / "src-tauri/capabilities/default.json"
WORKFLOW = ROOT / ".github/workflows/build-desktop.yml"
MANIFEST_URL = (
    "https://github.com/thecrateapp/crate/releases/latest/download/latest.json"
)
TAG_ONLY = "startsWith(github.ref, 'refs/tags/v')"


def _updater_config() -> dict:
    return json.loads(CONFIG.read_text())["plugins"]["updater"]


def _jobs() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]


def test_updater_trusts_a_minisign_public_key() -> None:
    pubkey = _updater_config()["pubkey"]

    decoded = base64.b64decode(pubkey).decode()

    assert decoded.startswith("untrusted comment: minisign public key")


def test_updater_reads_the_manifest_of_the_latest_release() -> None:
    assert _updater_config()["endpoints"] == [MANIFEST_URL]


def test_base_config_does_not_force_updater_artifacts() -> None:
    # createUpdaterArtifacts makes `tauri build` fail without the signing key,
    # so tauri-cli.mjs only turns it on when TAURI_SIGNING_PRIVATE_KEY is set.
    bundle = json.loads(CONFIG.read_text())["bundle"]

    assert "createUpdaterArtifacts" not in bundle


def test_main_window_may_update_and_restart_but_not_exit_through_the_process_plugin() -> (
    None
):
    permissions = json.loads(CAPABILITIES.read_text())["permissions"]

    assert "updater:default" in permissions
    assert "process:allow-restart" in permissions
    assert "process:default" not in permissions
    assert "process:allow-exit" not in permissions


def test_signing_key_is_only_exposed_to_tag_builds() -> None:
    steps = _jobs()["build-desktop"]["steps"]
    builds = [
        step
        for step in steps
        if step.get("name") in {"Build macOS tester bundles", "Build desktop bundles"}
    ]

    assert len(builds) == 2
    for step in builds:
        for name in (
            "TAURI_SIGNING_PRIVATE_KEY",
            "TAURI_SIGNING_PRIVATE_KEY_PASSWORD",
        ):
            value = step["env"][name]
            assert TAG_ONLY in value, (step["name"], name)
            assert f"secrets.{name}" in value, (step["name"], name)


def test_manifest_is_published_after_every_platform_uploaded_its_bundle() -> None:
    job = _jobs()["updater-manifest"]
    script = "\n".join(step.get("run", "") for step in job["steps"])

    assert job["needs"] == "build-desktop"
    assert job["if"] == TAG_ONLY
    assert "updater-manifest.mjs" in script
    assert "gh release upload" in script
    assert "latest.json" in script
