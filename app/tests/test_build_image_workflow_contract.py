"""The reusable image workflow (.github/workflows/build-image.yml).

A failed build is retried once without the cache. The retry is a second
build-push-action step, so it must build exactly what the first one builds.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.compose_yaml import load_compose

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/build-image.yml"
CACHE_KEYS = {"cache-from", "cache-to", "no-cache"}


def _steps() -> dict[str, dict[str, Any]]:
    steps = load_compose(WORKFLOW.read_text())["jobs"]["build"]["steps"]
    return {step["id"]: step for step in steps if "id" in step}


def test_the_uncached_retry_builds_what_the_first_build_builds() -> None:
    steps = _steps()
    first, retry = steps["build"], steps["build-uncached"]

    assert first["uses"] == retry["uses"]
    same = {k: v for k, v in first["with"].items() if k not in CACHE_KEYS}
    assert same == {k: v for k, v in retry["with"].items() if k not in CACHE_KEYS}
    # Only the first attempt may read the cache, and it may not fail the job.
    assert first.get("continue-on-error") is True
    assert retry["if"] == "steps.build.outcome == 'failure'"
    # A failed retry must still fail the job.
    assert "continue-on-error" not in retry
    assert retry["with"]["no-cache"] is True
    assert "cache-from" not in retry["with"]
    assert "cache-from" in first["with"]


def test_only_main_exports_the_registry_cache() -> None:
    steps = _steps()

    for step in (steps["build"], steps["build-uncached"]):
        cache_to = step["with"]["cache-to"]
        assert cache_to.startswith("${{ github.ref == 'refs/heads/main' && ")
        assert cache_to.endswith(" || '' }}")
        assert "crate-buildcache:{2}-{3}" in cache_to
        assert "ignore-error=true" in cache_to
    assert (
        steps["build"]["with"]["cache-to"]
        == steps["build-uncached"]["with"]["cache-to"]
    )


def test_a_saved_by_retry_build_is_reported_and_keeps_the_retry_digest() -> None:
    steps = load_compose(WORKFLOW.read_text())["jobs"]["build"]["steps"]
    names = [step.get("id") or step.get("name") for step in steps]
    report = next(s for s in steps if s.get("name") == "Report the failed first build")
    keep = next(s for s in steps if s.get("name") == "Keep the digest")

    # The report runs between the failed build and the retry.
    assert (
        names.index("build")
        < names.index(report["name"])
        < names.index("build-uncached")
    )
    assert report["if"] == "steps.build.outcome == 'failure'"
    # The retry runs only if this step succeeds, so nothing in it may fail.
    assert "continue-on-error" not in report
    assert "docker buildx prune --all --force || true" in report["run"]
    assert "::warning::" in report["run"]
    assert "GITHUB_STEP_SUMMARY" in report["run"]
    # build-push-action sets the digest before it rethrows, so a failed first
    # build's digest must not win over the retry's.
    assert keep["env"]["DIGEST"] == (
        "${{ steps.build.outcome == 'success' && steps.build.outputs.digest"
        " || steps.build-uncached.outputs.digest }}"
    )
