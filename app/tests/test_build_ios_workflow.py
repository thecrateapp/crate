import re
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github/workflows/build-ios.yml"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text())


def _step(job: dict, name: str) -> dict:
    return next(step for step in job["steps"] if step.get("name") == name)


def test_every_action_is_pinned_to_a_commit_with_its_version() -> None:
    uses = re.findall(r"uses:\s*(\S+)(.*)", WORKFLOW_PATH.read_text())

    assert uses
    for action, comment in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action
        assert re.fullmatch(r"\s*# v\d+\.\d+\.\d+", comment), action


def test_permissions_are_read_only_except_for_the_release_upload() -> None:
    workflow = _workflow()

    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["simulator"]["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["sidestore-ipa"]["permissions"] == {"contents": "write"}


def test_cocoapods_is_the_version_that_wrote_the_lockfile() -> None:
    lock = (ROOT / "app/listen/ios/App/Podfile.lock").read_text()
    locked = re.search(r"^COCOAPODS: (\S+)$", lock, re.MULTILINE).group(1)

    for job in _workflow()["jobs"].values():
        assert job["env"]["COCOAPODS_VERSION"] == locked
        install = _step(job, "Install CocoaPods")
        assert (
            install["run"]
            == 'gem install cocoapods -v "$COCOAPODS_VERSION" --no-document'
        )
        pods = _step(job, "Install locked iOS dependencies")
        assert pods["run"] == 'pod "_${COCOAPODS_VERSION}_" install --deployment'


def test_ios_release_uploads_native_debug_symbols_without_blocking_it() -> None:
    job = _workflow()["jobs"]["sidestore-ipa"]
    names = [step.get("name") for step in job["steps"]]
    upload = _step(job, "Upload iOS native debug symbols")

    assert upload["if"] == "startsWith(github.ref, 'refs/tags/v')"
    assert upload["env"]["SENTRY_AUTH_TOKEN"] == "${{ secrets.SENTRY_AUTH_TOKEN }}"
    assert upload["env"]["SENTRY_ORG"] == "ninja-development"
    assert upload["env"]["SENTRY_PROJECT"] == "crate-listen"
    assert 'if [ -z "$SENTRY_AUTH_TOKEN" ]' in upload["run"]
    assert "sentry-cli debug-files upload" in upload["run"]
    assert "--include-sources" not in upload["run"]
    assert "$RUNNER_TEMP/Crate.xcarchive/dSYMs" in upload["run"]
    assert "::warning" in upload["run"]
    assert "continue-on-error" not in upload
    assert names.index("Archive an unsigned device build") < names.index(
        "Upload iOS native debug symbols"
    )
    assert "SENTRY_AUTH_TOKEN" not in job.get("env", {})
