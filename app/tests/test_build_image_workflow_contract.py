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
