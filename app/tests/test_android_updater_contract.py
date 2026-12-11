from pathlib import Path

import yaml


ROOT = Path(__file__).parents[2]
ANDROID = ROOT / "app/listen/android/app/src/main"
WORKFLOW = ROOT / ".github/workflows/build-android.yml"
PLUGIN = ANDROID / "java/app/cratemusic/crate/CrateAppUpdatePlugin.java"
MANIFEST_ASSET = "android-latest.json"


def _steps() -> list[dict]:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    return [step for job in jobs.values() for step in job.get("steps", [])]


def test_plugin_reads_the_manifest_the_release_publishes() -> None:
    assert (
        f"https://github.com/thecrateapp/crate/releases/latest/download/{MANIFEST_ASSET}"
        in PLUGIN.read_text()
    )


def test_release_publishes_the_manifest_after_naming_the_apk() -> None:
    steps = _steps()
    names = [step.get("name") for step in steps]
    manifest = steps[names.index("Write the in-app update manifest")]
    release = steps[names.index("Attach signed Android artifacts to GitHub Release")]

    assert names.index("Prepare published release artifacts") < names.index(
        "Write the in-app update manifest"
    )
    assert manifest["if"] == "startsWith(github.ref, 'refs/tags/v')"
    assert "android-update-manifest.mjs" in manifest["run"]
    assert "steps.rename.outputs.apk_dest" in manifest["run"]
    assert MANIFEST_ASSET in release["with"]["files"]


def test_app_may_ask_to_install_and_registers_the_plugin() -> None:
    manifest = (ANDROID / "AndroidManifest.xml").read_text()
    activity = (ANDROID / "java/app/cratemusic/crate/MainActivity.java").read_text()

    assert "android.permission.REQUEST_INSTALL_PACKAGES" in manifest
    assert "registerPlugin(CrateAppUpdatePlugin.class)" in activity


def test_downloaded_apk_is_handed_over_through_the_existing_file_provider() -> None:
    manifest = (ANDROID / "AndroidManifest.xml").read_text()
    paths = (ANDROID / "res/xml/file_paths.xml").read_text()
    plugin = PLUGIN.read_text()

    assert "${applicationId}.fileprovider" in manifest
    assert 'getPackageName() + ".fileprovider"' in plugin
    assert "<cache-path" in paths
    assert '"app-update"' in plugin


def test_mobile_contract_tests_cover_the_update_driver() -> None:
    contracts = next(
        step["run"] for step in _steps() if step.get("name") == "Test mobile contracts"
    )

    assert "src/lib/app-update.test.ts" in contracts
    assert "src/lib/android-update-driver.test.ts" in contracts
