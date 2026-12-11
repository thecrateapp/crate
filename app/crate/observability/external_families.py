"""Metric families Crate reads but does not record: ``crate_brain_*``.

They come from the catalog service's own metrics listener (``crate-brain``,
``METRIC_NAMES`` in its ``src/service/metrics.py``) and are scraped by the
``crate-brain`` job. This is a closed copy of that contract, so a recording rule
can read them: a name that is not here is a typo, or a contract change that has
to be made on both sides.

Names are as Prometheus exposes them: counters keep ``_total``; a histogram is
listed by its base name and read through ``_bucket``, ``_count`` and ``_sum``.
"""

from __future__ import annotations

EXTERNAL_FAMILIES: dict[str, str] = {
    "crate_brain_http_requests_total": "counter",
    "crate_brain_http_request_duration_seconds": "histogram",
    "crate_brain_batch_items": "histogram",
    "crate_brain_lookups_total": "counter",
    "crate_brain_batch_mismatches_total": "counter",
    "crate_brain_catalog_available": "gauge",
    "crate_brain_catalog_info": "gauge",
    "crate_brain_catalog_version_timestamp_seconds": "gauge",
    "crate_brain_catalog_loaded_timestamp_seconds": "gauge",
    "crate_brain_catalog_entities": "gauge",
    "crate_brain_activation_state": "gauge",
    "crate_brain_activation_timestamp_seconds": "gauge",
    "crate_brain_miss_log_bytes": "gauge",
    "crate_brain_miss_log_write_errors_total": "counter",
}

HISTOGRAM_SUFFIXES = ("_bucket", "_count", "_sum")


def external_series_names() -> frozenset[str]:
    """Every series name a rule may read from the external families."""
    names = set(EXTERNAL_FAMILIES)
    for name, kind in EXTERNAL_FAMILIES.items():
        if kind == "histogram":
            names.update(name + suffix for suffix in HISTOGRAM_SUFFIXES)
    return frozenset(names)


__all__ = ["EXTERNAL_FAMILIES", "external_series_names"]
