from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
OBSERVABILITY = ROOT / "deploy/observability"
RECORDED = re.compile(r"\bcrate:[a-z0-9_]+:[a-z0-9_]+\b")
FAMILY = re.compile(r"\bcrate_[a-z0-9_]+\b")
HISTOGRAM_SUFFIXES = ("_bucket", "_count", "_sum")


def _release():
    spec = importlib.util.spec_from_file_location(
        "_observability_packaging_release", ROOT / "scripts/observability_release.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rules():
    return yaml.safe_load((OBSERVABILITY / "recording-rules.yml").read_text())


def _recorded() -> set[str]:
    return {rule["record"] for group in _rules()["groups"] for rule in group["rules"]}


def _dashboards():
    return sorted((OBSERVABILITY / "grafana/dashboards").glob("app-*.json"))


def _expressions(path: Path) -> list[str]:
    panels = list(json.loads(path.read_text())["panels"])
    expressions = []
    while panels:
        panel = panels.pop()
        panels.extend(panel.get("panels", []))
        expressions.extend(target["expr"] for target in panel.get("targets", []))
    return expressions


def test_every_rule_and_dashboard_file_ships_in_the_monitoring_release():
    release = _release()
    bundled = set(release.BUNDLE_FILES)

    for name in ("recording-rules.yml", "alert-rules.yml", "prometheus.yml"):
        assert f"deploy/observability/{name}" in bundled
        assert release.MOUNTED_FILES[f"deploy/observability/{name}"] == (
            "crate-prometheus"
        )
    for path in (OBSERVABILITY / "grafana/dashboards").glob("*.json"):
        assert str(path.relative_to(ROOT)) in bundled, path.name
    assert "deploy/observability/recording-rules.test.yml" not in bundled
    assert "deploy/observability/alert-rules.test.yml" not in bundled


def test_application_dashboards_read_only_recorded_series_from_prometheus():
    recorded = _recorded()
    dashboards = _dashboards()
    assert {path.stem for path in dashboards} == {
        "app-overview",
        "app-playback",
        "app-workers",
        "app-brain",
        "app-telemetry",
    }
    used = set()
    for path in dashboards:
        dashboard = json.loads(path.read_text())
        assert dashboard["uid"] == f"crate-{path.stem}"
        assert dashboard["editable"] is False
        assert "shadow" in dashboard["tags"]
        for panel in dashboard["panels"]:
            assert panel["datasource"] == {
                "type": "prometheus",
                "uid": "crate-prometheus",
            }
            assert panel["fieldConfig"]["defaults"]["noValue"] == "No data"
            assert panel["description"], panel["title"]
        for expression in _expressions(path):
            assert "vector(0)" not in expression
            assert not FAMILY.search(expression), expression
            used |= set(RECORDED.findall(expression))
    assert used <= recorded, used - recorded


def test_every_recorded_series_has_a_reader_and_a_bounded_window():
    used = {
        name
        for path in _dashboards()
        for expression in _expressions(path)
        for name in RECORDED.findall(expression)
    }
    assert _recorded() <= used, _recorded() - used
    for group in _rules()["groups"]:
        assert group["interval"] in {"30s", "60s"}
        for rule in group["rules"]:
            assert "[" not in rule["expr"] or re.search(r"\[(2|5|15)m\]", rule["expr"])


def test_recording_rules_read_only_exported_families():
    from crate.observability.external_families import external_series_names
    from crate.observability.prometheus import EXPORTED_FAMILIES

    exported = {family.name for family in EXPORTED_FAMILIES.values()}
    counters = {
        family.name + "_total"
        for family in EXPORTED_FAMILIES.values()
        if family.kind == "counter"
    }
    histograms = {
        family.name + suffix
        for family in EXPORTED_FAMILIES.values()
        if family.kind == "histogram"
        for suffix in HISTOGRAM_SUFFIXES
    }
    known = exported | counters | histograms | external_series_names()
    for group in _rules()["groups"]:
        for rule in group["rules"]:
            unknown = set(FAMILY.findall(rule["expr"])) - known
            assert not unknown, (rule["record"], unknown)


def test_external_families_match_the_brain_contract():
    # Copy of METRIC_NAMES and their types in crate-brain's src/service/metrics.py.
    # Changing a name or type there means changing this copy and the rules at once.
    from crate.observability.external_families import EXTERNAL_FAMILIES

    assert EXTERNAL_FAMILIES == {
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


def test_external_series_names_add_histogram_suffixes_only():
    from crate.observability.external_families import external_series_names

    names = external_series_names()
    assert "crate_brain_http_request_duration_seconds_bucket" in names
    assert "crate_brain_http_requests_total" in names
    assert "crate_brain_http_requests_total_bucket" not in names


def test_rule_tests_cover_resets_missing_data_idle_traffic_and_lost_collectors():
    tests = yaml.safe_load((OBSERVABILITY / "recording-rules.test.yml").read_text())
    assert tests["rule_files"] == ["recording-rules.yml"]
    names = " ".join(case["name"] for case in tests["tests"])
    for scenario in ("reset", "no data", "idle traffic", "collector"):
        assert scenario in names, scenario


def test_check_script_runs_promtool_offline_and_ci_calls_it():
    script = (ROOT / "scripts/observability-check.sh").read_text()
    assert "--network none" in script
    assert "--read-only" in script
    for command in (
        "check config /etc/prometheus/prometheus.yml",
        "check rules /etc/prometheus/recording-rules.yml",
        "test rules /etc/prometheus/recording-rules.test.yml",
        "check rules /etc/prometheus/alert-rules.yml",
        "test rules /etc/prometheus/alert-rules.test.yml",
    ):
        assert f"promtool {command}" in script
    workflow = (ROOT / ".github/workflows/test-observability.yml").read_text()
    assert "scripts/observability-check.sh" in workflow


def _alert_rules():
    return yaml.safe_load((OBSERVABILITY / "alert-rules.yml").read_text())


def _crate_app_services() -> list[str]:
    config = yaml.safe_load((OBSERVABILITY / "prometheus.yml").read_text())
    [job] = [j for j in config["scrape_configs"] if j["job_name"] == "crate-app"]
    [discovery] = job["dns_sd_configs"]
    return list(discovery["names"])


def test_alert_rules_are_not_recording_rules():
    # metric_reference.py reads rule["record"] from every rule of recording-rules.yml.
    for group in _rules()["groups"]:
        assert all("alert" not in rule for rule in group["rules"])
    for group in _alert_rules()["groups"]:
        assert all("alert" in rule and "record" not in rule for rule in group["rules"])


def test_missing_collector_alert_lists_exactly_the_scraped_services():
    rules = {
        rule["alert"]: rule
        for group in _alert_rules()["groups"]
        for rule in group["rules"]
    }
    assert set(rules) == {"CrateAppCollectorDown", "CrateAppCollectorMissing"}
    expected = re.findall(
        r'"service", "([a-z-]+)", "", ""', rules["CrateAppCollectorMissing"]["expr"]
    )
    assert expected == _crate_app_services()


def test_availability_alerts_hold_before_firing_and_never_use_vector_zero():
    for group in _alert_rules()["groups"]:
        for rule in group["rules"]:
            assert rule["for"] == "10m", rule["alert"]
            assert rule["labels"]["severity"] == "critical"
            assert "vector(0)" not in rule["expr"], rule["alert"]
            assert 'job="crate-app"' in rule["expr"], rule["alert"]


def test_alert_rule_tests_cover_down_missing_and_short_gaps():
    tests = yaml.safe_load((OBSERVABILITY / "alert-rules.test.yml").read_text())
    assert tests["rule_files"] == ["alert-rules.yml"]
    series = {
        item["series"] for case in tests["tests"] for item in case["input_series"]
    }
    for service in _crate_app_services():
        assert f'up{{job="crate-app", service="{service}"}}' in series, service
    names = {
        (test["alertname"], bool(test["exp_alerts"]))
        for case in tests["tests"]
        for test in case["alert_rule_test"]
    }
    assert ("CrateAppCollectorDown", True) in names
    assert ("CrateAppCollectorMissing", True) in names
    assert ("CrateAppCollectorMissing", False) in names


def test_expected_collector_series_lists_exactly_the_scraped_services():
    [rule] = [
        rule
        for group in _rules()["groups"]
        for rule in group["rules"]
        if rule["record"] == "crate:scrape_up_expected:by_service"
    ]
    expected = re.findall(r'"service", "([a-z-]+)", "", ""', rule["expr"])
    assert expected == _crate_app_services()
    # A missing target reads 0, never nothing: only `vector(1) * 0` may stand in for it.
    assert rule["expr"].rstrip().endswith(") * 0")
    assert "vector(0)" not in rule["expr"]


def test_rule_tests_cover_a_vanished_target_and_losing_every_collector():
    tests = yaml.safe_load((OBSERVABILITY / "recording-rules.test.yml").read_text())
    cases = {case["name"]: case for case in tests["tests"]}
    names = " ".join(cases)
    assert "has vanished" in names and "losing every collector" in names
    for case in tests["tests"]:
        if "expected" not in " ".join(
            test["expr"] for test in case.get("promql_expr_test", [])
        ):
            continue
        scraped = {
            item["series"].split('service="')[1].split('"')[0]
            for item in case["input_series"]
        }
        assert scraped == set(_crate_app_services()), case["name"]
