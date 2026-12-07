"""Metrics of Crate's use of the catalog service (``catalog_brain.*``).

Recorded through the metric catalogue (``crate.metrics.record``), never by hand:

- the client records each request it sends to the sweep's two endpoints (``health``
  and ``artists_batch``) with its outcome, which is the error code and never the
  URL, plus how long it took;
- a sweep records, per lookup state, how many artists it moved and how many Crate
  holds now, how old the catalog it swept is, and when it ended.

Recording is best effort: a failure here is logged at debug level and never reaches
the client's caller or the sweep.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger(__name__)

STATES = ("found", "not_found", "mismatch", "pending", "error")
Sample = tuple[str, float, dict[str, str]]
_VERSION_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:-\d+)?$")


def _record(name: str, value: float, tags: dict[str, str] | None = None) -> None:
    try:
        from crate.metrics import record

        record(name, value, tags)
    except Exception:
        log.debug("Cannot record %s", name, exc_info=True)


@contextmanager
def observed_request(endpoint: str) -> Iterator[None]:
    """Count and time one request; its outcome is ``ok`` or the error's code."""
    started = time.monotonic()
    outcome = "ok"
    try:
        yield
    except Exception as error:
        outcome = str(getattr(error, "code", "other"))
        raise
    finally:
        _record(
            "catalog_brain.requests", 1.0, {"endpoint": endpoint, "outcome": outcome}
        )
        _record(
            "catalog_brain.request.duration",
            (time.monotonic() - started) * 1000,
            {"endpoint": endpoint},
        )


def _catalog_age_seconds(version: str, now: datetime) -> float | None:
    found = _VERSION_DATE.match(version)
    if found is None:
        return None
    try:
        published = datetime.strptime(found.group(1), "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return None
    return max((now - published).total_seconds(), 0.0)


def sweep_samples(
    summary: Mapping[str, Any],
    states: Mapping[str, int],
    *,
    version: str,
    now: datetime,
) -> list[Sample]:
    """The values to record after a sweep, from rows already read."""
    samples: list[Sample] = []
    for state in STATES:
        count = int(summary.get(state, 0) or 0)
        if count > 0:
            samples.append(
                ("catalog_brain.sweep.artists", float(count), {"state": state})
            )
    for state in STATES:
        held = float(states.get(state, 0))
        samples.append(("catalog_brain.artists", held, {"state": state}))
    age = _catalog_age_seconds(version, now)
    if age is not None:
        samples.append(("catalog_brain.catalog.age", age, {}))
    samples.append(("catalog_brain.last_sweep.timestamp", now.timestamp(), {}))
    return samples


def record_state_metrics(
    states: Mapping[str, int], *, version: str, now: datetime | None = None
) -> None:
    """The gauges that describe what Crate holds, without claiming a sweep ran.

    Gauges live in the container's own files and are gone after a restart, so a
    day on which nothing changed still has to put them back.
    """
    moment = now or datetime.now(UTC)
    for state in STATES:
        _record("catalog_brain.artists", float(states.get(state, 0)), {"state": state})
    age = _catalog_age_seconds(version, moment)
    if age is not None:
        _record("catalog_brain.catalog.age", age, {})


def record_sweep_metrics(
    summary: Mapping[str, Any],
    states: Mapping[str, int],
    *,
    version: str,
    now: datetime | None = None,
) -> list[Sample]:
    samples = sweep_samples(
        summary, states, version=version, now=now or datetime.now(UTC)
    )
    for name, value, tags in samples:
        _record(name, value, tags)
    return samples


__all__ = [
    "observed_request",
    "record_state_metrics",
    "record_sweep_metrics",
    "sweep_samples",
]
