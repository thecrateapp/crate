from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.compose_yaml import load_compose


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("operation", ["cmd_up", "cmd_rollback"])
def test_application_update_keeps_legacy_monitoring_sentinel(tmp_path, operation):
    sentinel = tmp_path / "monitoring-running"
    sentinel.write_text("existing monitoring container\n")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake = fake_bin / "docker"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, sys\n"
        "with open(os.environ['DOCKER_TEST_LOG'], 'a') as output:\n"
        "    output.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if '--remove-orphans' in sys.argv:\n"
        "    pathlib.Path(os.environ['MONITORING_SENTINEL']).unlink(missing_ok=True)\n"
    )
    fake.chmod(0o755)
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / "changed_services").write_text("crate-api\n")
    (tmp_path / ".deploy").mkdir()
    log = tmp_path / "docker.jsonl"
    shell = (
        "log() { :; }\nrecord_agent_deployment() { :; }\n"
        "cmd_verify() { :; }\ncompose_has_service() { return 0; }\n"
        "refresh_running_brain() { :; }\n"
        "COMPOSE=(docker compose --project-name crate)\n"
        'dc() { "${COMPOSE[@]}" "$@"; }\n'
        + _shell_function(operation)
        + f"\n{operation}\n"
    )

    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", shell],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "BACKUP_DIR": str(backup),
            "DEPLOY_ID": "fixture",
            "DOCKER_TEST_LOG": str(log),
            "MONITORING_SENTINEL": str(sentinel),
        },
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr
    assert sentinel.is_file(), "An application update retired the monitoring sentinel"
    commands = [json.loads(line) for line in log.read_text().splitlines()]
    starts = [command for command in commands if "up" in command]
    assert len(starts) == 1
    assert starts[0][-1] == "crate-api"
    assert "--remove-orphans" not in starts[0]


def test_rollback_skips_and_removes_services_the_restored_compose_lacks(tmp_path):
    """A release that adds a service fails verify: the restored compose has no such
    service, so rollback must not ask compose to start it, and must retire its container."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake = fake_bin / "docker"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "with open(os.environ['DOCKER_TEST_LOG'], 'a') as output:\n"
        "    output.write(json.dumps(sys.argv[1:]) + '\\n')\n"
    )
    fake.chmod(0o755)
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / "changed_services").write_text("crate-api\ncrate-ryoku-site\n")
    (tmp_path / ".deploy").mkdir()
    log = tmp_path / "docker.jsonl"
    shell = (
        "log() { :; }\nrecord_agent_deployment() { :; }\ncmd_verify() { :; }\n"
        'compose_has_service() { [[ "$1" == crate-api ]]; }\n'
        "COMPOSE=(docker compose --project-name crate)\n"
        'dc() { "${COMPOSE[@]}" "$@"; }\n'
        + _shell_function("cmd_rollback")
        + "\ncmd_rollback\n"
    )

    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", shell],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "BACKUP_DIR": str(backup),
            "DEPLOY_ID": "fixture",
            "DOCKER_TEST_LOG": str(log),
        },
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr
    commands = [json.loads(line) for line in log.read_text().splitlines()]
    starts = [command for command in commands if "up" in command]
    assert len(starts) == 1
    assert starts[0][-1] == "crate-api"
    assert "crate-ryoku-site" not in starts[0]
    assert ["rm", "-f", "crate-ryoku-site"] in commands


def test_state_rollback_never_implicitly_retires_other_project_services():
    assert "--remove-orphans" not in _shell_function("cmd_state_rollback")


@pytest.mark.parametrize(
    ("base_services", "overlay_included"),
    [
        ("crate-agent\ncrate-api\n", False),
        ("crate-api\n", True),
    ],
)
def test_remote_deploy_selects_legacy_operator_overlay_only_when_needed(
    tmp_path: Path, base_services: str, overlay_included: bool
) -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    compose_setup = script[
        script.index("COMPOSE=(docker compose") : script.index("PROJECT_SERVICES=(")
    ]
    overlay = tmp_path / ".deploy/crate-operator.compose.yaml"
    overlay.parent.mkdir()
    overlay.write_text("services: {}\n")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "$1" == ps ]] && exit 0\n'
        'printf \'%s\' "$*" > "$FAKE_DOCKER_ARGS"\n'
        "printf '%s\\n' \"$FAKE_COMPOSE_SERVICES\"\n"
    )
    docker.chmod(0o755)
    args_file = tmp_path / "docker-args"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_COMPOSE_SERVICES": base_services,
        "FAKE_DOCKER_ARGS": str(args_file),
    }
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            compose_setup + "printf '%s\\n' \"${COMPOSE[@]}\"\n",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )

    assert (".deploy/crate-operator.compose.yaml" in result.stdout) is overlay_included
    docker_args = args_file.read_text()
    assert "--profile agent" in docker_args
    assert "config --services" in docker_args


def _compose_setup() -> str:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    return script[
        script.index("COMPOSE=(docker compose") : script.index("PROJECT_SERVICES=(")
    ]


def _shell_function(name: str) -> str:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    start = script.index(f"{name}() {{")
    return script[start : script.index("\n}\n", start) + 3]


def _deployment_snapshot_fixture(tmp_path: Path) -> tuple[Path, list[str]]:
    root = tmp_path / "snapshots"
    root.mkdir()
    names = [
        "v9-ancient",
        "v8-ancient",
        "zzz-older",
        "release-old",
        "v3-backup",
        "v2-backup",
        "aaa-recent",
        "bbb-most-recent",
    ]
    for index, name in enumerate(names, 1):
        directory = root / name
        directory.mkdir()
        (directory / "payload").write_text(name)
        timestamp = 1_700_000_000 + index * 100
        os.utime(directory, (timestamp, timestamp))
    return root, names


def _run_snapshot_cleanup(root: Path, current: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            "log() { :; }\n"
            "cleanup_legacy_cache_layout() { :; }\n"
            "prune_unused_images() { :; }\n"
            + _shell_function("cmd_cleanup")
            + "\ncmd_cleanup\n",
        ],
        cwd=root.parent,
        env={
            "PATH": os.environ["PATH"],
            "BACKUP_ROOT": str(root),
            "BACKUP_DIR": str(root / current),
            "DEPLOY_ID": current,
        },
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.mark.parametrize("current_timestamp", [1_700_000_050, 1_700_000_900])
def test_cleanup_keeps_the_current_custom_snapshot_and_four_latest_by_age(
    tmp_path: Path, current_timestamp: int
) -> None:
    root, _names = _deployment_snapshot_fixture(tmp_path)
    current = root / "c0-custom-id"
    current.mkdir()
    (current / "payload").write_text("current snapshot")
    os.utime(current, (current_timestamp, current_timestamp))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "payload").write_text("external data")
    link = root / "unrelated-symlink"
    link.symlink_to(outside, target_is_directory=True)

    result = _run_snapshot_cleanup(root, current.name)

    assert result.returncode == 0, result.stderr
    assert link.is_symlink()
    assert (outside / "payload").read_text() == "external data"
    expected = {
        "c0-custom-id",
        "v3-backup",
        "v2-backup",
        "aaa-recent",
        "bbb-most-recent",
    }
    assert {
        path.name for path in root.iterdir() if path.is_dir() and not path.is_symlink()
    } == expected
    assert (current / "payload").read_text() == "current snapshot"
    for name in expected - {current.name}:
        assert (root / name / "payload").read_text() == name


@pytest.mark.parametrize("current_state", ["missing", "symlink"])
def test_cleanup_never_prunes_without_a_real_current_snapshot(
    tmp_path: Path, current_state: str
) -> None:
    root, names = _deployment_snapshot_fixture(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "payload").write_text("external data")
    if current_state == "symlink":
        (root / "c0-current").symlink_to(outside, target_is_directory=True)

    _run_snapshot_cleanup(root, "c0-current")

    assert {path.name for path in root.iterdir() if not path.is_symlink()} == set(names)
    for name in names:
        assert (root / name / "payload").read_text() == name
    assert (outside / "payload").read_text() == "external data"
    if current_state == "symlink":
        assert (root / "c0-current").is_symlink()


def _fake_docker(tmp_path: Path) -> tuple[dict, Path]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\n\' "$*" >> "$FAKE_DOCKER_LOG"\n'
        'if [[ "$1" == ps ]]; then\n'
        "  for name in $FAKE_RUNNING; do\n"
        '    [[ "$*" == *"name=^${name}\\$"* ]] && echo "id-${name}"\n'
        "  done\n"
        "  exit 0\n"
        "fi\n"
        'if [[ "$*" == *" ps -q --status running "* ]]; then\n'
        "  for name in $FAKE_RUNNING; do\n"
        '    [[ "${@: -1}" == "$name" ]] && echo "id-${name}"\n'
        "  done\n"
        "  exit 0\n"
        "fi\n"
        'if [[ "$*" == *"config --services"* ]]; then echo crate-agent; fi\n'
    )
    docker.chmod(0o755)
    log = tmp_path / "docker.log"
    log.write_text("")
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_DOCKER_LOG": str(log),
    }
    return env, log


@pytest.mark.parametrize(
    ("running", "overlay_file", "expected"),
    [
        ("crate-api", True, None),
        ("crate-operator", True, "deploy/operator/compose.operator.yaml"),
    ],
)
def test_remote_deploy_keeps_the_operator_overlay_while_it_runs(
    tmp_path: Path, running: str, overlay_file: bool, expected: str | None
) -> None:
    if overlay_file:
        overlay = tmp_path / "deploy/operator/compose.operator.yaml"
        overlay.parent.mkdir(parents=True)
        overlay.write_text("services: {}\n")
    env, _log = _fake_docker(tmp_path)
    env["FAKE_RUNNING"] = running
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            _compose_setup()
            + "printf '%s\\n' \"${COMPOSE[@]}\"\nprintf 'overlay=%s\\n' \"$OPERATOR_OVERLAY\"\n",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    lines = result.stdout.splitlines()
    if expected is None:
        assert "overlay=" in lines
        assert not any("compose.operator.yaml" in line for line in lines[:-1])
    else:
        assert lines.count(expected) == 1
        assert f"overlay={expected}" in lines


def test_remote_deploy_refuses_a_running_operator_without_its_overlay(
    tmp_path: Path,
) -> None:
    env, _log = _fake_docker(tmp_path)
    env["FAKE_RUNNING"] = "crate-operator"
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", _compose_setup()],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 1
    assert "compose.operator.yaml is missing" in result.stderr


@pytest.mark.parametrize(
    ("principals", "overlay_file", "expected"),
    [
        # Stopped Operator, principals still in .env: the overlay stays.
        ("principal-a,principal-b", True, "deploy/operator/compose.operator.yaml"),
        # Configured but the Operator files are not on this host: nothing to apply.
        ("principal-a,principal-b", False, None),
        # An empty value is not a configured Operator.
        ("", True, None),
        ('""', True, None),
    ],
)
def test_remote_deploy_keeps_the_operator_overlay_while_the_operator_is_stopped(
    tmp_path: Path, principals: str, overlay_file: bool, expected: str | None
) -> None:
    (tmp_path / ".env").write_text(f"CRATE_OPERATOR_PRINCIPAL_IDS={principals}\n")
    if overlay_file:
        overlay = tmp_path / "deploy/operator/compose.operator.yaml"
        overlay.parent.mkdir(parents=True)
        overlay.write_text("services: {}\n")
    env, _log = _fake_docker(tmp_path)
    env["FAKE_RUNNING"] = "crate-api"
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            _compose_setup() + "printf 'overlay=%s\\n' \"$OPERATOR_OVERLAY\"\n",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    assert f"overlay={expected or ''}" in result.stdout.splitlines()


def _inspect_docker(tmp_path: Path) -> dict:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(exist_ok=True)
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "$1" == inspect ]]; then\n'
        '  service="${@: -1}"\n'
        '  var="FAKE_FILES_${service//-/_}"\n'
        '  [[ -v "$var" ]] || exit 1\n'
        "  printf '%s\\n' \"${!var}\"\n"
        "  exit 0\n"
        "fi\n"
        'if [[ "$1" == exec ]]; then exit "${FAKE_EXEC_RC:-0}"; fi\n'
    )
    docker.chmod(0o755)
    return {**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}"}


def _script_array(name: str) -> str:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    start = script.index(f"{name}=(")
    return script[start : script.index("\n", start) + 1]


OPERATOR_DEPLOY_OVERLAY = ".deploy/crate-operator.compose.yaml"
BASE_FILES = "/srv/docker-compose.yaml,/srv/docker-compose.project.yaml"


def _overlay_drift(
    tmp_path: Path, selected: list[str], operator: str = "", **files: str
) -> list[str]:
    env = _inspect_docker(tmp_path)
    for service, config in files.items():
        env[f"FAKE_FILES_{service}"] = config
    compose = " ".join(f"-f {path}" for path in selected)
    script = (
        f"COMPOSE=(docker compose {compose})\n"
        f'OPERATOR_OVERLAY="{operator}"\n'
        + _script_array("OPERATOR_IDENTITY_SERVICES")
        + _script_array("APP_METRICS_SERVICES")
        + _shell_function("overlay_is_selected")
        + _shell_function("services_missing_overlay")
        + _shell_function("overlay_drift_services")
        + "overlay_drift_services\n"
    )
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.split()


def test_deploy_recreates_identity_services_created_without_the_operator_overlay(
    tmp_path: Path,
) -> None:
    drifted = _overlay_drift(
        tmp_path,
        [OPERATOR_DEPLOY_OVERLAY],
        OPERATOR_DEPLOY_OVERLAY,
        crate_api=BASE_FILES,
        crate_worker=f"{BASE_FILES},/srv/{OPERATOR_DEPLOY_OVERLAY}",
        crate_maintenance_worker=BASE_FILES,
        # crate-fast-worker is not running: docker inspect fails and it is skipped.
    )
    assert drifted == ["crate-api", "crate-maintenance-worker"]


def test_deploy_leaves_identity_services_alone_without_an_operator_overlay(
    tmp_path: Path,
) -> None:
    assert _overlay_drift(tmp_path, [], crate_api=BASE_FILES) == []


def test_deploy_recreates_services_created_without_the_metrics_overlays(
    tmp_path: Path,
) -> None:
    drifted = _overlay_drift(
        tmp_path,
        [PROJECTOR_OVERLAY, APP_METRICS_OVERLAY],
        crate_api=BASE_FILES,
        crate_worker=f"{BASE_FILES},/srv/{APP_METRICS_OVERLAY}",
        crate_readplane=BASE_FILES,
        crate_projector=BASE_FILES,
    )
    assert sorted(set(drifted)) == [
        "crate-api",
        "crate-projector",
        "crate-readplane",
    ]


def test_deploy_does_not_chase_a_metrics_overlay_it_is_not_applying(
    tmp_path: Path,
) -> None:
    # The metrics network is gone, so only the projector overlay is selected:
    # recreating crate-api could not put the metrics overlay back.
    assert _overlay_drift(tmp_path, [PROJECTOR_OVERLAY], crate_api=BASE_FILES) == []


def test_deploy_warns_when_a_named_monitoring_network_is_missing(
    tmp_path: Path,
) -> None:
    (tmp_path / APP_METRICS_OVERLAY).parent.mkdir(parents=True)
    (tmp_path / APP_METRICS_OVERLAY).write_text("services: {}\n")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(exist_ok=True)
    docker = fake_bin / "docker"
    docker.write_text("#!/usr/bin/env bash\nexit 1\n")
    docker.chmod(0o755)
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    selection = script[
        script.index("env_file_value() {") : script.index("compose_has_service() {")
    ]

    def run(env_file: str) -> subprocess.CompletedProcess:
        (tmp_path / ".env").write_text(env_file)
        return subprocess.run(
            [
                "bash",
                "-euo",
                "pipefail",
                "-c",
                "COMPOSE=(docker compose)\n"
                + selection
                + "printf '%s\\n' \"${COMPOSE[@]}\"\n",
            ],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}"},
        )

    named = run("OBS_APP_METRICS_NETWORK=crate-observability_app-metrics\n")
    assert "crate-observability_app-metrics not found" in named.stderr
    assert "compose.app-metrics.yaml is not applied" in named.stderr
    assert APP_METRICS_OVERLAY not in named.stdout
    # Monitoring that was never installed here is not worth a warning.
    assert run("").stderr == ""


def test_deploy_verifies_that_the_api_serves_metrics_when_the_overlay_applies(
    tmp_path: Path,
) -> None:
    def run(selected: list[str], wait_rc: str) -> subprocess.CompletedProcess:
        compose = " ".join(f"-f {path}" for path in selected)
        script = (
            "log() { :; }\n"
            'wait_for_container_http_url() { echo "waited: $*"; return "$FAKE_WAIT_RC"; }\n'
            f"COMPOSE=(docker compose {compose})\n"
            + _shell_function("overlay_is_selected")
            + _shell_function("verify_metrics_endpoint")
            + "verify_metrics_endpoint\n"
        )
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env={**os.environ, "FAKE_WAIT_RC": wait_rc},
        )

    applied = run([APP_METRICS_OVERLAY], "0")
    assert applied.returncode == 0
    assert "waited: crate-api http://127.0.0.1:9200/metrics" in applied.stdout
    assert run([APP_METRICS_OVERLAY], "1").returncode == 1
    skipped = run([], "1")
    assert skipped.returncode == 0 and skipped.stdout == ""


def test_deploy_verifies_that_the_api_can_read_the_telegram_callback_key(
    tmp_path: Path,
) -> None:
    def run(overlay: str, exec_rc: str) -> subprocess.CompletedProcess:
        env = _inspect_docker(tmp_path)
        env["FAKE_EXEC_RC"] = exec_rc
        script = (
            "log() { :; }\n"
            f'OPERATOR_OVERLAY="{overlay}"\n'
            + _shell_function("verify_operator_identity")
            + "verify_operator_identity\n"
        )
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env=env,
        )

    assert run(".deploy/crate-operator.compose.yaml", "0").returncode == 0
    assert run("", "1").returncode == 0, "nothing to verify without the overlay"
    failed = run(".deploy/crate-operator.compose.yaml", "1")
    assert failed.returncode == 1
    assert "callback key" in failed.stderr


def test_deploy_runs_the_overlay_checks_in_up_and_verify() -> None:
    assert "overlay_drift_services" in _shell_function("cmd_up")
    verify = _shell_function("cmd_verify")
    assert "verify_operator_identity" in verify
    assert "verify_metrics_endpoint" in verify


@pytest.mark.parametrize(
    ("running", "agent_image", "recreated"),
    [
        ("crate-agent", "img", [["--profile", "agent", "crate-agent"]]),
        (
            "crate-operator crate-operator-supervisor",
            "img",
            [
                [
                    "--profile",
                    "crate-operator",
                    "crate-operator",
                    "crate-operator-supervisor",
                ]
            ],
        ),
        (
            "crate-operator crate-operator-supervisor crate-infra-relay",
            "img",
            [
                [
                    "--profile",
                    "crate-operator",
                    "crate-operator",
                    "crate-operator-supervisor",
                    "crate-infra-relay",
                ]
            ],
        ),
        (
            "crate-operator crate-provenance crate-provenance-docker",
            "img",
            [
                [
                    "--profile",
                    "crate-operator",
                    "crate-operator",
                    "crate-provenance",
                    "crate-provenance-docker",
                ]
            ],
        ),
        ("crate-operator", "", []),
        ("crate-api", "img", []),
    ],
)
def test_deploy_recreates_running_agent_or_operator_on_the_release_image(
    tmp_path: Path, running: str, agent_image: str, recreated: list
) -> None:
    (tmp_path / ".env").write_text(f"CRATE_AGENT_IMAGE={agent_image}\n")
    env, log = _fake_docker(tmp_path)
    env["FAKE_RUNNING"] = running
    operator = "crate-operator" in running.split()
    script = (
        "COMPOSE=(docker compose -f docker-compose.yaml)\n"
        f"OPERATOR_OVERLAY={'deploy/operator/compose.operator.yaml' if operator else ''}\n"
        + "\n".join(
            _shell_function(name)
            for name in (
                "log",
                "dc",
                "env_file_value",
                "env_value",
                "refresh_running_agent",
            )
        )
        + "\nrefresh_running_agent\n"
    )
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    ups = [
        line.split()
        for line in log.read_text().splitlines()
        if " up -d --no-build --no-deps " in line
    ]
    assert [
        [up[up.index("--profile")], up[up.index("--profile") + 1]]
        + up[up.index("--no-deps") + 1 :]
        for up in ups
    ] == recreated


BRAIN_BOTH = [["crate-brain", "crate-brain-activator"]]


@pytest.mark.parametrize(
    ("running", "profiles", "recreated"),
    [
        ("crate-api", "", []),
        ("crate-api", "agent", []),
        ("crate-brain", "", [["crate-brain"]]),
        ("crate-brain crate-brain-activator", "", BRAIN_BOTH),
        # The profile is on in .env but nothing runs yet: the deploy starts them.
        ("crate-api", "brain", BRAIN_BOTH),
        ("crate-api", "agent,brain", BRAIN_BOTH),
        ("crate-brain crate-brain-activator", "brain", BRAIN_BOTH),
    ],
)
def test_deploy_runs_the_catalog_where_its_profile_is_on_or_it_already_runs(
    tmp_path: Path, running: str, profiles: str, recreated: list
) -> None:
    (tmp_path / ".env").write_text(f"COMPOSE_PROFILES={profiles}\n")
    env, log = _fake_docker(tmp_path)
    env["FAKE_RUNNING"] = running
    script = (
        "COMPOSE=(docker compose -f docker-compose.yaml)\n"
        + "\n".join(
            _shell_function(name)
            for name in (
                "log",
                "dc",
                "env_file_value",
                "env_value",
                "brain_profile_is_on",
                "refresh_running_brain",
            )
        )
        + "\nrefresh_running_brain\n"
    )
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    ups = [
        line.split()
        for line in log.read_text().splitlines()
        if " up -d --no-build --no-deps " in line
    ]

    assert [up[up.index("--no-deps") + 1 :] for up in ups] == recreated
    assert all(up[up.index("--profile") + 1] == "brain" for up in ups)


def test_a_failed_catalog_refresh_never_fails_the_deploy(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "$*" == *" ps -q --status running "* ]]; then echo id; exit 0; fi\n'
        "exit 1\n"
    )
    docker.chmod(0o755)
    (tmp_path / ".env").write_text("COMPOSE_PROFILES=brain\n")
    script = (
        "COMPOSE=(docker compose -f docker-compose.yaml)\n"
        + "\n".join(
            _shell_function(name)
            for name in (
                "log",
                "dc",
                "env_file_value",
                "env_value",
                "brain_profile_is_on",
                "refresh_running_brain",
            )
        )
        + "\nrefresh_running_brain\n"
    )
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}"},
        check=False,
    )

    assert result.returncode == 0, result.stderr


def _brain_directories(tmp_path: Path, env_lines: list[str]) -> Path:
    (tmp_path / ".env").write_text("\n".join(env_lines) + "\n")
    script = (
        "\n".join(
            _shell_function(name)
            for name in (
                "env_file_value",
                "env_value",
                "brain_profile_is_on",
                "prepare_brain_directories",
            )
        )
        + "\nprepare_brain_directories\n"
    )
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    return tmp_path / "data/crate-brain"


def test_the_catalog_directories_exist_before_docker_can_create_them_as_root(
    tmp_path: Path,
) -> None:
    root = _brain_directories(
        tmp_path, [f"DATA_DIR={tmp_path}/data", "COMPOSE_PROFILES=agent,brain"]
    )

    # The activator moves files from incoming/ and writes status/.
    assert (root / "catalog/incoming").is_dir()
    assert (root / "catalog/status").is_dir()
    assert (root / "state").is_dir()


def test_a_custom_catalog_directory_is_prepared_where_it_points(tmp_path: Path) -> None:
    custom = tmp_path / "elsewhere"
    _brain_directories(
        tmp_path,
        [
            f"DATA_DIR={tmp_path}/data",
            "COMPOSE_PROFILES=brain",
            f"CRATE_BRAIN_CATALOG_DIR={custom}",
        ],
    )

    assert (custom / "incoming").is_dir()
    assert (custom / "status").is_dir()


def test_no_catalog_directory_is_created_when_the_profile_is_off(
    tmp_path: Path,
) -> None:
    root = _brain_directories(
        tmp_path, [f"DATA_DIR={tmp_path}/data", "COMPOSE_PROFILES=agent"]
    )

    assert not root.exists()


def test_preflight_prepares_the_catalog_directories() -> None:
    assert "prepare_brain_directories" in _shell_function("cmd_preflight")


def test_cmd_up_refreshes_the_catalog_before_it_may_return_early() -> None:
    body = _shell_function("cmd_up")

    assert body.index("refresh_running_brain") < body.index(
        "No application service changed"
    )


def _agent_tooling(deploy: str) -> list[str]:
    block = deploy[deploy.index("AGENT_TOOLING=(") :]
    return block[len("AGENT_TOOLING=(") : block.index(")")].split()


def test_deploy_ships_the_operator_overlay_and_agent_tooling() -> None:
    deploy = (ROOT / "scripts/deploy.sh").read_text()
    tooling = _agent_tooling(deploy)

    assert set(tooling) == {
        "Makefile",
        "scripts/agent_setup.py",
        "deploy/operator/compose.operator.yaml",
        "deploy/operator/config.operator.example.json",
        "deploy/operator/provenance-docker.haproxy.cfg",
    }
    for file in tooling:
        assert (ROOT / file).is_file(), file
    loop = (
        'for file in "${STACK_TOOLING[@]}" "${AGENT_TOOLING[@]}" '
        '"${MONITORING_OVERLAYS[@]}" "${BACKUP_TOOLING[@]}"; do'
    )
    payload = deploy[
        deploy.index("prepare_payload() {") : deploy.index("sync_config() {")
    ]
    assert payload.count(loop) == 2
    sync = deploy[deploy.index("sync_config() {") :]
    assert sync.index(loop) < sync.index("deploy-remote.sh")


def test_deploy_ships_the_docker_proxy_configuration() -> None:
    deploy = (ROOT / "scripts/deploy.sh").read_text()
    block = deploy[deploy.index("STACK_TOOLING=(") :]
    files = block[len("STACK_TOOLING=(") : block.index(")")].split()

    assert files == ["deploy/docker-proxy/haproxy.cfg"]
    assert (ROOT / files[0]).is_file()
    compose = (ROOT / "docker-compose.yaml").read_text()
    assert f"./{files[0]}:/usr/local/etc/haproxy/haproxy.cfg:ro" in compose


def test_deploy_ships_the_offsite_backup_build_context() -> None:
    deploy = (ROOT / "scripts/deploy.sh").read_text()
    block = deploy[deploy.index("BACKUP_TOOLING=(") :]
    files = block[len("BACKUP_TOOLING=(") : block.index(")")].split()

    assert files == [
        "deploy/backup-offsite/Dockerfile",
        "deploy/backup-offsite/offsite.sh",
    ]
    for file in files:
        assert (ROOT / file).is_file(), file
    dockerfile = (ROOT / "deploy/backup-offsite/Dockerfile").read_text()
    copied = {
        line.split()[1]
        for line in dockerfile.splitlines()
        if line.startswith("COPY ") and "--from" not in line
    }
    assert copied <= {Path(file).name for file in files}


def _before_upgrade(
    tmp_path: Path,
    *,
    running: bool = True,
    engine: str | None = None,
    cli_exit: int = 0,
    skip: str = "0",
) -> tuple[subprocess.CompletedProcess, list[list[str]]]:
    """Run cmd_backup_before_upgrade against a fake docker; return its calls."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(exist_ok=True)
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "with open(os.environ['DOCKER_TEST_LOG'], 'a') as log:\n"
        "    log.write(json.dumps(args) + '\\n')\n"
        "if args[0] == 'ps':\n"
        "    print('abc123' if os.environ['FAKE_RUNNING'] == '1' else '')\n"
        "elif args[:3] == ['exec', 'crate-maintenance-worker', 'printenv']:\n"
        "    value = os.environ.get('FAKE_ENGINE')\n"
        "    if value is None:\n"
        "        sys.exit(1)\n"
        "    print(value)\n"
        "elif 'before-upgrade' in args:\n"
        "    sys.exit(int(os.environ['FAKE_CLI_EXIT']))\n"
    )
    docker.chmod(0o755)
    log = tmp_path / "docker.jsonl"
    log.write_text("")
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "DOCKER_TEST_LOG": str(log),
        "FAKE_RUNNING": "1" if running else "0",
        "FAKE_CLI_EXIT": str(cli_exit),
        "DEPLOY_SKIP_BACKUP_BEFORE_UPGRADE": skip,
        "DEPLOY_BACKUP_TIMEOUT": "600",
    }
    if engine is not None:
        env["FAKE_ENGINE"] = engine
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            "log() { printf '%s\\n' \"$*\"; }\n"
            + _shell_function("cmd_backup_before_upgrade")
            + "\ncmd_backup_before_upgrade\n",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    return result, calls


def _ran_backup(calls: list[list[str]]) -> bool:
    return any("before-upgrade" in call for call in calls)


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"skip": "1"}, "DEPLOY_SKIP_BACKUP_BEFORE_UPGRADE=1"),
        ({"running": False}, "not running"),
        ({"engine": "false"}, "engine is off"),
        ({"engine": " OFF\n"}, "engine is off"),
        ({"engine": "0"}, "engine is off"),
    ],
)
def test_before_upgrade_backup_is_a_no_op_when_nothing_can_run(
    tmp_path: Path, options: dict, reason: str
) -> None:
    result, calls = _before_upgrade(tmp_path, **options)
    assert result.returncode == 0, result.stderr
    assert reason in result.stdout
    assert not _ran_backup(calls)


@pytest.mark.parametrize("engine", [None, "true", "1"])
def test_before_upgrade_backup_runs_and_waits_while_the_engine_is_on(
    tmp_path: Path, engine: str | None
) -> None:
    result, calls = _before_upgrade(tmp_path, engine=engine)
    assert result.returncode == 0, result.stderr
    assert calls[-1] == [
        "exec",
        "crate-maintenance-worker",
        "python",
        "-m",
        "crate.backups.cli",
        "before-upgrade",
        "--wait",
        "--timeout",
        "600",
    ]


def test_a_failed_before_upgrade_backup_stops_the_deploy(tmp_path: Path) -> None:
    result, calls = _before_upgrade(tmp_path, engine="true", cli_exit=1)
    assert result.returncode == 1
    assert _ran_backup(calls)


def test_deploy_backs_up_before_anything_changes() -> None:
    deploy = (ROOT / "scripts/deploy.sh").read_text()
    remote = (ROOT / "scripts/deploy-remote.sh").read_text()
    run = deploy[deploy.index("run_deploy() {") :]
    run = run[: run.index("\n}\n")]
    hook = run.index("remote_deploy backup-before-upgrade")
    assert run.index("remote_deploy release-preflight") < hook
    for later in (
        "remote_deploy backup\n",
        "trap rollback_on_error EXIT",
        "sync_config",
        "remote_deploy pull",
        "remote_deploy up",
    ):
        assert hook < run.index(later), later
    forwarded = deploy[deploy.index("remote_deploy() {") :]
    forwarded = forwarded[: forwarded.index("\n}\n")]
    assert "DEPLOY_SKIP_BACKUP_BEFORE_UPGRADE='$DEPLOY_SKIP_BACKUP_BEFORE_UPGRADE'" in (
        forwarded
    )
    assert "DEPLOY_BACKUP_TIMEOUT='$DEPLOY_BACKUP_TIMEOUT'" in forwarded
    assert "  backup-before-upgrade) host_guard cmd_backup_before_upgrade ;;" in remote


PROJECTOR_OVERLAY = "deploy/observability/compose.projector-prometheus.yaml"
TRAEFIK_OVERLAY = "deploy/observability/compose.traefik-metrics.yaml"
APP_METRICS_OVERLAY = "deploy/observability/compose.app-metrics.yaml"
SUPERVISOR_OVERLAY = "deploy/observability/compose.supervisor-prometheus.yaml"


def test_deploy_ships_the_monitoring_overlays() -> None:
    deploy = (ROOT / "scripts/deploy.sh").read_text()
    block = deploy[deploy.index("MONITORING_OVERLAYS=(") :]
    overlays = block[len("MONITORING_OVERLAYS=(") : block.index(")")].split()

    assert overlays == [
        PROJECTOR_OVERLAY,
        TRAEFIK_OVERLAY,
        APP_METRICS_OVERLAY,
        SUPERVISOR_OVERLAY,
    ]
    for file in overlays:
        assert (ROOT / file).is_file(), file


@pytest.mark.parametrize(
    ("env", "networks", "expected"),
    [
        ("", "", []),
        (
            "",
            "crate_prometheus-query crate_traefik-metrics crate_app-metrics",
            [PROJECTOR_OVERLAY, TRAEFIK_OVERLAY, APP_METRICS_OVERLAY],
        ),
        (
            "OBS_PROMETHEUS_QUERY_NETWORK=crate-observability_prometheus-query\n",
            "crate_prometheus-query crate-observability_traefik-metrics",
            [],
        ),
        (
            (
                "OBS_PROMETHEUS_QUERY_NETWORK=crate-observability_prometheus-query\n"
                "OBS_TRAEFIK_METRICS_NETWORK=crate-observability_traefik-metrics\n"
            ),
            "crate-observability_prometheus-query",
            [PROJECTOR_OVERLAY],
        ),
        (
            "OBS_APP_METRICS_NETWORK=crate-observability_app-metrics\n",
            "crate_app-metrics crate-observability_app-metrics",
            [APP_METRICS_OVERLAY],
        ),
    ],
)
def test_remote_deploy_keeps_monitoring_overlays_while_their_networks_exist(
    tmp_path: Path, env: str, networks: str, expected: list[str]
) -> None:
    for overlay in (PROJECTOR_OVERLAY, TRAEFIK_OVERLAY, APP_METRICS_OVERLAY):
        (tmp_path / overlay).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / overlay).write_text("services: {}\n")
    (tmp_path / ".env").write_text(env)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "$1 $2" == "network inspect" ]] || exit 2\n'
        'for name in $FAKE_NETWORKS; do [[ "$3" == "$name" ]] && exit 0; done\n'
        "exit 1\n"
    )
    docker.chmod(0o755)
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    selection = script[
        script.index("env_file_value() {") : script.index("compose_has_service() {")
    ]

    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            "COMPOSE=(docker compose)\n"
            + selection
            + "printf '%s\\n' \"${COMPOSE[@]}\"\n",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_NETWORKS": networks,
        },
    )

    appended = result.stdout.splitlines()[2:]
    assert appended == [part for file in expected for part in ("-f", file)]


@pytest.mark.parametrize(
    ("operator", "networks", "expected"),
    [
        ("", "crate_prometheus-query", [PROJECTOR_OVERLAY]),
        ("deploy/operator/compose.operator.yaml", "", []),
        (
            "deploy/operator/compose.operator.yaml",
            "crate_prometheus-query",
            [PROJECTOR_OVERLAY, SUPERVISOR_OVERLAY],
        ),
    ],
)
def test_supervisor_joins_prometheus_only_with_a_running_operator(
    tmp_path: Path, operator: str, networks: str, expected: list[str]
) -> None:
    for overlay in (PROJECTOR_OVERLAY, SUPERVISOR_OVERLAY):
        (tmp_path / overlay).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / overlay).write_text("services: {}\n")
    (tmp_path / ".env").write_text("")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "$1 $2" == "network inspect" ]] || exit 2\n'
        'for name in $FAKE_NETWORKS; do [[ "$3" == "$name" ]] && exit 0; done\n'
        "exit 1\n"
    )
    docker.chmod(0o755)
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    selection = script[
        script.index("env_file_value() {") : script.index("compose_has_service() {")
    ]

    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            f"COMPOSE=(docker compose)\nOPERATOR_OVERLAY={operator}\n"
            + selection
            + "printf '%s\\n' \"${COMPOSE[@]}\"\n",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_NETWORKS": networks,
        },
    )

    appended = result.stdout.splitlines()[2:]
    assert appended == [part for file in expected for part in ("-f", file)]


def _make_dry_run(target: str, *variables: str) -> str:
    result = subprocess.run(
        ["make", "--no-print-directory", "--dry-run", target, *variables],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def test_deploy_version_forwards_one_commit_to_the_release_script() -> None:
    output = _make_dry_run(
        "deploy",
        "VERSION=0123456789abcdef0123456789abcdef01234567",
    )

    assert "DEPLOY_VERSION='0123456789abcdef0123456789abcdef01234567'" in output
    assert "scripts/deploy.sh deploy" in output


def test_build_workflow_promotes_a_complete_manifest_after_selective_builds() -> None:
    workflow = (ROOT / ".github/workflows/build-images.yml").read_text()

    assert "concurrency:" in workflow
    assert "changes:" in workflow
    assert "promote-release:" in workflow
    assert "args=(detect --head" in workflow
    assert 'scripts/release_manifest.py "${args[@]}"' in workflow
    assert "scripts/release_manifest.py assemble" in workflow
    assert "crate-release-manifest:stable" in workflow
    assert "steps.build.outputs.digest" in workflow
    assert "needs: changes" in workflow
    assert "type=raw,value=latest" not in workflow
    assert "artifact-metadata: write" in workflow
    assert "Promote release manifest to stable" in workflow
    assert workflow.index("Attest release manifest") < workflow.index(
        "Promote release manifest to stable"
    )


def test_deploy_tooling_changes_skip_the_heavy_monitoring_matrix() -> None:
    workflows = ROOT / ".github/workflows"
    heavy = load_compose((workflows / "test-observability.yml").read_text())
    light = load_compose((workflows / "test-deploy-tooling.yml").read_text())
    tooling = {
        "scripts/deploy-remote.sh": "app/tests/test_deploy_release_commands.py",
        "scripts/application_orphans.py": "app/tests/test_application_orphans.py",
    }
    paths = {*tooling, *tooling.values()}

    for event in ("pull_request", "push"):
        assert not paths & set(heavy[True][event]["paths"])
        assert paths <= set(light[True][event]["paths"])
    heavy_runs = " ".join(
        step.get("run", "") for job in heavy["jobs"].values() for step in job["steps"]
    )
    light_runs = " ".join(
        step.get("run", "") for job in light["jobs"].values() for step in job["steps"]
    )
    assert not any(test in heavy_runs for test in tooling.values())
    assert all(test in light_runs for test in tooling.values())
    assert "docker" not in light_runs and "systemctl" not in light_runs


def test_deploy_extracts_release_manifest_for_production_platform() -> None:
    deploy_script = (ROOT / "scripts/deploy.sh").read_text()

    assert (
        'docker pull -q --platform "$DEPLOY_IMAGE_PLATFORM" "$manifest_image"'
        in deploy_script
    )
    assert (
        'docker create --platform "$DEPLOY_IMAGE_PLATFORM" "$manifest_image" true'
        in deploy_script
    )


def test_deploy_builds_candidate_from_the_remote_production_environment() -> None:
    deploy_script = (ROOT / "scripts/deploy.sh").read_text()

    assert 'scp "$REMOTE:$SERVER_PATH/.env" "$TMP_DIR/.env"' in deploy_script
    assert 'chmod 600 "$TMP_DIR/.env"' in deploy_script
    assert 'cp "$ROOT_DIR/.env" "$TMP_DIR/.env"' not in deploy_script
    assert 'test -f "$ROOT_DIR/.env"' not in deploy_script


@pytest.mark.parametrize(
    ("compose_name", "service_name", "image_variable"),
    [
        ("docker-compose.yaml", "crate-api", "CRATE_API_IMAGE"),
        ("docker-compose.yaml", "crate-readplane", "CRATE_READPLANE_IMAGE"),
        ("docker-compose.yaml", "crate-worker", "CRATE_WORKER_IMAGE"),
        ("docker-compose.yaml", "crate-projector", "CRATE_WORKER_IMAGE"),
        ("docker-compose.yaml", "crate-maintenance-worker", "CRATE_WORKER_IMAGE"),
        (
            "docker-compose.yaml",
            "crate-analysis-worker",
            "CRATE_ANALYSIS_WORKER_IMAGE",
        ),
        (
            "docker-compose.yaml",
            "crate-playback-worker",
            "CRATE_PLAYBACK_WORKER_IMAGE",
        ),
        ("docker-compose.yaml", "crate-media-worker", "CRATE_MEDIA_WORKER_IMAGE"),
        ("docker-compose.yaml", "crate-ui", "CRATE_UI_IMAGE"),
        ("docker-compose.yaml", "crate-listen", "CRATE_LISTEN_IMAGE"),
        (
            "docker-compose.yaml",
            "crate-cast-receiver",
            "CRATE_CAST_RECEIVER_IMAGE",
        ),
        ("docker-compose.project.yaml", "crate-site", "CRATE_SITE_IMAGE"),
        ("docker-compose.project.yaml", "crate-docs", "CRATE_DOCS_IMAGE"),
        ("docker-compose.project.yaml", "crate-ryoku-site", "CRATE_RYOKU_SITE_IMAGE"),
        ("docker-compose.project.yaml", "crate-decks-site", "CRATE_DECKS_SITE_IMAGE"),
        (
            "docker-compose.home.yaml",
            "crate-media-worker",
            "CRATE_MEDIA_WORKER_IMAGE",
        ),
        ("docker-compose.home.yaml", "crate-api", "CRATE_API_IMAGE"),
        (
            "docker-compose.home.yaml",
            "crate-readplane",
            "CRATE_READPLANE_IMAGE",
        ),
        ("docker-compose.home.yaml", "crate-worker", "CRATE_WORKER_IMAGE"),
        ("docker-compose.home.yaml", "crate-projector", "CRATE_WORKER_IMAGE"),
        (
            "docker-compose.home.yaml",
            "crate-maintenance-worker",
            "CRATE_WORKER_IMAGE",
        ),
        (
            "docker-compose.home.yaml",
            "crate-analysis-worker",
            "CRATE_ANALYSIS_WORKER_IMAGE",
        ),
        (
            "docker-compose.home.yaml",
            "crate-playback-worker",
            "CRATE_PLAYBACK_WORKER_IMAGE",
        ),
        ("docker-compose.home.yaml", "crate-ui", "CRATE_UI_IMAGE"),
        ("docker-compose.home.yaml", "crate-listen", "CRATE_LISTEN_IMAGE"),
    ],
)
def test_compose_supports_independent_immutable_image_references(
    compose_name: str, service_name: str, image_variable: str
) -> None:
    compose = load_compose((ROOT / compose_name).read_text())
    image = compose["services"][service_name]["image"]

    assert image.startswith(f"${{{image_variable}:-")
    assert "${CRATE_IMAGE_TAG:-latest}" in image


def test_deploy_preflight_uses_the_same_versioned_release_contract() -> None:
    output = _make_dry_run(
        "deploy-preflight",
        "VERSION=0123456789abcdef0123456789abcdef01234567",
    )

    assert "DEPLOY_VERSION='0123456789abcdef0123456789abcdef01234567'" in output
    assert "scripts/deploy.sh preflight" in output


def test_preflight_validates_candidate_compose_with_production_environment() -> None:
    local_script = (ROOT / "scripts/deploy.sh").read_text()
    remote_script = (ROOT / "scripts/deploy-remote.sh").read_text()

    assert "stage_remote_preflight_payload" in local_script
    assert "DEPLOY_CANDIDATE_DIR" in local_script
    assert 'docker compose \\\n    --env-file "$SERVER_PATH/.env"' in remote_script
    assert '"$DEPLOY_CANDIDATE_DIR/docker-compose.yaml"' in remote_script


def test_preflight_requires_a_persistent_jwt_secret() -> None:
    remote_script = (ROOT / "scripts/deploy-remote.sh").read_text()

    assert "assert_required_env JWT_SECRET 32" in remote_script


def test_preflight_validates_enabled_custom_cast_receiver_configuration() -> None:
    remote_script = (ROOT / "scripts/deploy-remote.sh").read_text()

    assert "assert_cast_receiver_config" in remote_script
    assert "env_value CRATE_CAST_CUSTOM_RECEIVER_ENABLED" in remote_script
    assert "env_value CRATE_CAST_RECEIVER_APP_ID" in remote_script
    assert "env_value CRATE_CAST_RECEIVER_HOST" in remote_script
    assert "CC1AD845" in remote_script


def test_deploy_cannot_bypass_remote_release_preflight() -> None:
    script = (ROOT / "scripts/deploy.sh").read_text()
    deploy_body = script[
        script.index("run_deploy() {") : script.index("run_recovery_snapshot() {")
    ]

    assert "stage_remote_preflight_payload" in deploy_body
    assert "remote_deploy release-preflight" in deploy_body
    assert deploy_body.index("remote_deploy release-preflight") < deploy_body.index(
        "remote_deploy backup"
    )


def test_local_deploy_resolves_and_stages_an_immutable_release_manifest() -> None:
    script = (ROOT / "scripts/deploy.sh").read_text()

    assert "crate-release-manifest:${DEPLOY_IMAGE_SHA}" in script
    assert "fetch_release_manifest" in script
    assert 'scripts/release_manifest.py" validate' in script
    assert 'scripts/release_manifest.py" env' in script
    assert '"$TMP_DIR/release-manifest.json"' in script
    assert '"$TMP_DIR/release.env"' in script
    assert 'scripts/release_manifest.py" refs' in script


def test_remote_deploy_only_pulls_and_restarts_changed_release_services() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    config_body = script[script.index("cmd_config() {") : script.index("cmd_pull() {")]
    pull_body = script[script.index("cmd_pull() {") : script.index("cmd_up() {")]
    up_body = script[script.index("cmd_up() {") : script.index("cmd_verify() {")]

    assert "record_changed_release_services" in config_body
    assert "changed_image_refs" in pull_body
    assert "PROJECT_IMAGES" not in pull_body
    assert "changed_services" in up_body
    assert "--no-deps" in up_body


def test_worker_release_manages_every_production_worker_role() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()

    for array_name in (
        "PROJECT_SERVICES",
        "RUNNING_SERVICES",
        "QUIESCE_SERVICES",
    ):
        assignment = next(
            line for line in script.splitlines() if line.startswith(f"{array_name}=(")
        )
        assert "crate-fast-worker" in assignment

    assert '[crate-fast-worker]="${IMAGE_PREFIX}/crate-worker"' in script
    assert (
        '[CRATE_WORKER_IMAGE]="crate-worker crate-fast-worker '
        'crate-projector crate-maintenance-worker"'
    ) in script


def test_cast_receiver_is_part_of_release_health_and_rollback_contracts() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()

    for array_name in ("PROJECT_SERVICES", "HEALTHY_SERVICES", "RUNNING_SERVICES"):
        assignment = next(
            line for line in script.splitlines() if line.startswith(f"{array_name}=(")
        )
        assert "crate-cast-receiver" in assignment

    assert '[crate-cast-receiver]="${IMAGE_PREFIX}/crate-cast-receiver"' in script
    assert '[CRATE_CAST_RECEIVER_IMAGE]="crate-cast-receiver"' in script


def test_ryoku_site_is_part_of_release_and_rollback_contracts() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()

    for array_name in ("PROJECT_SERVICES", "RUNNING_SERVICES"):
        assignment = next(
            line for line in script.splitlines() if line.startswith(f"{array_name}=(")
        )
        assert "crate-ryoku-site" in assignment
    release_keys = script[
        script.index("RELEASE_ENV_KEYS=(") : script.index("SENTRY_RELEASE_ENV_KEYS=(")
    ]
    assert "CRATE_RYOKU_SITE_IMAGE" in release_keys
    assert '[crate-ryoku-site]="${IMAGE_PREFIX}/crate-ryoku-site"' in script
    assert '[CRATE_RYOKU_SITE_IMAGE]="${IMAGE_PREFIX}/crate-ryoku-site"' in script
    assert '[CRATE_RYOKU_SITE_IMAGE]="crate-ryoku-site"' in script


def test_ryoku_site_serves_every_media_type_it_links() -> None:
    # The /media/ location replaces nginx's MIME table, so a type missing here is
    # served as application/octet-stream (and cached that way by Cloudflare).
    conf = (ROOT / "app/ryoku/nginx.conf").read_text()
    media = conf[conf.index("location /media/") :]
    types = media[media.index("types {") : media.index("}")]
    for line in (
        "image/webp webp;",
        "video/webm webm;",
        "video/mp4 mp4;",
        "image/jpeg jpg jpeg;",
    ):
        assert line in " ".join(types.split()), line


def test_ryoku_site_routes_its_host_and_serves_host_media_read_only() -> None:
    project = load_compose((ROOT / "docker-compose.project.yaml").read_text())
    service = project["services"]["crate-ryoku-site"]

    assert service["build"]["dockerfile"] == "app/ryoku/Dockerfile"
    assert (
        service["labels"]["traefik.http.routers.ryoku.rule"]
        == "Host(`ryoku.cratemusic.app`)"
    )
    assert (
        service["labels"]["traefik.http.routers.ryoku.tls.certresolver"]
        == "letsencrypt"
    )
    assert "./media/ryoku:/usr/share/nginx/media:ro" in service["volumes"]
    assert service["healthcheck"]["test"]


def test_ryoku_site_image_is_built_manifested_and_promoted_in_ci() -> None:
    images = (ROOT / ".github/workflows/build-images.yml").read_text()

    assert "build-ryoku-site:" in images
    assert "file: ./app/ryoku/Dockerfile" in images
    assert "ryoku_site: ${{ steps.filter.outputs.ryoku_site }}" in images
    assert (
        'check_result ryoku-site "$CHANGED_RYOKU_SITE" "$RESULT_RYOKU_SITE"' in images
    )
    assert '--digest "ryoku-site=$DIGEST_RYOKU_SITE"' in images
    assert (
        'promote_latest "$CHANGED_RYOKU_SITE" crate-ryoku-site "$DIGEST_RYOKU_SITE"'
        in images
    )


def test_ryoku_media_sync_never_deletes_server_files() -> None:
    output = _make_dry_run("ryoku-media-sync", "SRC=/tmp/cuts")

    assert "rsync" in output
    assert "/tmp/cuts/" in output
    assert "/home/crate/crate/media/ryoku/" in output
    assert "--delete" not in output


def test_decks_site_is_part_of_release_and_rollback_contracts() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()

    for array_name in ("PROJECT_SERVICES", "RUNNING_SERVICES"):
        assignment = next(
            line for line in script.splitlines() if line.startswith(f"{array_name}=(")
        )
        assert "crate-decks-site" in assignment
    release_keys = script[
        script.index("RELEASE_ENV_KEYS=(") : script.index("SENTRY_RELEASE_ENV_KEYS=(")
    ]
    assert "CRATE_DECKS_SITE_IMAGE" in release_keys
    assert '[crate-decks-site]="${IMAGE_PREFIX}/crate-decks-site"' in script
    assert '[CRATE_DECKS_SITE_IMAGE]="${IMAGE_PREFIX}/crate-decks-site"' in script
    assert '[CRATE_DECKS_SITE_IMAGE]="crate-decks-site"' in script


def test_decks_site_serves_its_media_with_ranges_for_the_audio() -> None:
    # The /media/ location replaces nginx's MIME table; the demos are WebM and
    # M4A, which a player asks for in ranges (nginx serves them for static files).
    conf = (ROOT / "app/decks/nginx.conf").read_text()
    media = conf[conf.index("location /media/") :]
    types = media[media.index("types {") : media.index("}")]
    for line in ("image/webp webp;", "audio/webm webm;", "audio/mp4 m4a;"):
        assert line in " ".join(types.split()), line
    assert "max_ranges 0" not in conf


def test_decks_site_routes_its_host_and_serves_host_media_read_only() -> None:
    project = load_compose((ROOT / "docker-compose.project.yaml").read_text())
    service = project["services"]["crate-decks-site"]

    assert service["build"]["dockerfile"] == "app/decks/Dockerfile"
    assert (
        service["labels"]["traefik.http.routers.decks.rule"]
        == "Host(`decks.cratemusic.app`)"
    )
    assert (
        service["labels"]["traefik.http.routers.decks.tls.certresolver"]
        == "letsencrypt"
    )
    assert "./media/decks:/usr/share/nginx/media:ro" in service["volumes"]
    assert service["healthcheck"]["test"]


def test_decks_site_image_reads_the_published_release() -> None:
    dockerfile = (ROOT / "app/decks/Dockerfile").read_text()
    ignored = (ROOT / "app/decks/Dockerfile.dockerignore").read_text()

    assert "ARG DECKS_RELEASES=live" in dockerfile
    # Demo audio and captures are served from the host, never baked in.
    assert "app/decks/public/media" in ignored.split()


def test_decks_site_rereads_the_release_on_every_build() -> None:
    # The release comes from GitHub, not from the build context: without a
    # changing build argument a cached layer would keep the old links.
    dockerfile = (ROOT / "app/decks/Dockerfile").read_text()
    stamp = dockerfile.index("ARG DECKS_BUILD_STAMP")
    assert stamp < dockerfile.index("npm run build")
    images = (ROOT / ".github/workflows/build-images.yml").read_text()
    assert "DECKS_BUILD_STAMP=${{ github.run_id }}-${{ github.run_attempt }}" in images
    project = load_compose((ROOT / "docker-compose.project.yaml").read_text())
    args = project["services"]["crate-decks-site"]["build"]["args"]
    assert "DECKS_BUILD_STAMP" in args
    assert "DECKS_BUILD_STAMP=" in _make_dry_run("deploy-build")


def test_decks_site_image_is_built_manifested_and_promoted_in_ci() -> None:
    images = (ROOT / ".github/workflows/build-images.yml").read_text()

    assert "build-decks-site:" in images
    assert "file: ./app/decks/Dockerfile" in images
    assert "decks_site: ${{ steps.filter.outputs.decks_site }}" in images
    assert (
        'check_result decks-site "$CHANGED_DECKS_SITE" "$RESULT_DECKS_SITE"' in images
    )
    assert '--digest "decks-site=$DIGEST_DECKS_SITE"' in images
    assert (
        'promote_latest "$CHANGED_DECKS_SITE" crate-decks-site "$DIGEST_DECKS_SITE"'
        in images
    )


def test_decks_media_sync_never_deletes_server_files() -> None:
    output = _make_dry_run("decks-media-sync", "SRC=/tmp/media")

    assert "rsync" in output
    assert "/tmp/media/" in output
    assert "/home/crate/crate/media/decks/" in output
    assert "--delete" not in output


def test_cast_receiver_build_and_frontend_gates_are_wired_in_ci() -> None:
    images = (ROOT / ".github/workflows/build-images.yml").read_text()
    frontend = (ROOT / ".github/workflows/test-frontend.yml").read_text()
    react_doctor = (ROOT / ".github/workflows/react-doctor.yml").read_text()

    assert "build-cast-receiver:" in images
    assert "crate-cast-receiver" in images
    assert "CHANGED_CAST_RECEIVER" in images
    assert "npm run --workspace=app/cast-receiver test" in frontend
    assert "npm run --workspace=app/cast-receiver build" in frontend
    assert react_doctor.count('"app/cast-receiver/**"') == 2
    assert "app/cast-receiver" in react_doctor


def test_frontend_ci_enforces_initial_js_budgets_for_both_apps() -> None:
    frontend = (ROOT / ".github/workflows/test-frontend.yml").read_text()
    admin_package = json.loads((ROOT / "app/ui/package.json").read_text())

    for workspace in ("app/listen", "app/ui"):
        build = f"npm run --workspace={workspace} build"
        check = f"npm run --workspace={workspace} check:bundle"
        assert check in frontend
        assert frontend.index(build) < frontend.index(check)
    assert admin_package["scripts"]["check:bundle"] == (
        "node scripts/check-bundle-budget.mjs dist"
    )


def test_image_rollback_restores_only_the_services_changed_by_the_release() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    rollback_body = script[
        script.index("cmd_rollback() {") : script.index("cmd_state_rollback() {")
    ]
    makefile = (ROOT / "Makefile").read_text()

    assert "changed_services" in rollback_body
    assert "--no-deps" in rollback_body
    assert "release-manifest.json" in rollback_body
    assert "deploy-image-rollback:" in makefile
    assert 'test "$(CONFIRM)" = "rollback-images"' in makefile
    assert "scripts/deploy.sh image-rollback" in makefile


def test_production_compose_propagates_federation_identity_and_secrets() -> None:
    compose = load_compose((ROOT / "docker-compose.yaml").read_text())

    environments = {
        service_name: {
            entry.split("=", 1)[0]: entry.split("=", 1)[1]
            for entry in compose["services"][service_name]["environment"]
        }
        for service_name in ("crate-api", "crate-worker", "crate-playback-worker")
    }

    assert environments["crate-api"]["CRATE_INSTANCE_NAME"] == (
        "${CRATE_INSTANCE_NAME:?CRATE_INSTANCE_NAME must be set}"
    )
    assert environments["crate-api"]["CRATE_PUBLIC_API_BASE_URL"] == (
        "${CRATE_PUBLIC_API_BASE_URL:?CRATE_PUBLIC_API_BASE_URL must be set}"
    )
    assert environments["crate-api"]["CRATE_FEDERATION_CURSOR_SECRET"] == (
        "${CRATE_FEDERATION_CURSOR_SECRET:?CRATE_FEDERATION_CURSOR_SECRET must be set}"
    )
    assert environments["crate-api"]["CRATE_FEDERATION_CATALOG_PAGE_MAX_BYTES"] == (
        "${CRATE_FEDERATION_CATALOG_PAGE_MAX_BYTES:-2097152}"
    )
    assert environments["crate-worker"]["CRATE_FEDERATION_DELTA_RETENTION_DAYS"] == (
        "${CRATE_FEDERATION_DELTA_RETENTION_DAYS:-90}"
    )
    for environment in environments.values():
        assert environment["CRATE_FEDERATION_SUBJECT_SECRET"] == (
            "${CRATE_FEDERATION_SUBJECT_SECRET:"
            "?CRATE_FEDERATION_SUBJECT_SECRET must be set}"
        )


def test_example_environment_documents_required_federation_identity() -> None:
    example = (ROOT / ".env.example").read_text()

    assert "CRATE_INSTANCE_NAME=" in example
    assert "CRATE_PUBLIC_API_BASE_URL=" in example
    assert "CRATE_FEDERATION_SUBJECT_SECRET=" in example


def test_recovery_snapshot_requires_an_explicit_deploy_id() -> None:
    makefile = (ROOT / "Makefile").read_text()

    assert "deploy-recovery-snapshot:" in makefile
    assert 'test -n "$(strip $(DEPLOY_ID))"' in makefile
    assert "scripts/deploy.sh recovery-snapshot" in makefile


def test_production_rollback_requires_destructive_confirmation() -> None:
    makefile = (ROOT / "Makefile").read_text()

    assert "deploy-rollback:" in makefile
    assert 'test "$(CONFIRM)" = "restore-production"' in makefile
    assert "scripts/deploy.sh rollback" in makefile


def test_remote_recovery_snapshot_captures_database_and_durable_redis() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    snapshot_body = script[
        script.index("cmd_recovery_snapshot() {") : script.index("cmd_config() {")
    ]

    assert "cmd_recovery_snapshot" in script
    assert "pg_dump" in script
    assert "redis-durable.tar.gz" in script
    assert "sha256sum" in script
    assert 'BACKUP_UID="$(id -u)"' in snapshot_body
    assert 'BACKUP_GID="$(id -g)"' in snapshot_body
    assert 'chown "$BACKUP_UID:$BACKUP_GID" /backup/redis-durable.tar.gz' in (
        snapshot_body
    )
    assert "chmod 600 /backup/redis-durable.tar.gz" in snapshot_body
    assert "docker-compose.yaml" in snapshot_body
    assert ".deploy/release-manifest.json" in snapshot_body
    assert "recovery.env" in snapshot_body
    assert 'sha256sum "${checksum_files[@]}"' in snapshot_body
    assert "recovery_complete" in script
    assert 'log "Stopping any quiesce service missed by Compose"' in snapshot_body
    assert 'docker stop --time 45 "$service"' in snapshot_body


def test_recovery_snapshot_leaves_redis_running_for_the_pinned_deploy() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    snapshot_body = script[
        script.index("cmd_recovery_snapshot() {") : script.index("cmd_config() {")
    ]
    stop = snapshot_body.index('dc stop --timeout 30 "$redis_service"')
    capture = snapshot_body.index("tar -C /data -czf /backup/redis-durable.tar.gz .")
    restart = snapshot_body.index('dc start "$redis_service"')

    assert stop < capture < restart < snapshot_body.index("recovery_complete")
    prerequisites = script[
        script.index("for service in crate-postgres crate-redis; do") :
    ]
    assert "is not running" in prerequisites


def test_remote_backup_preserves_a_sealed_recovery_set() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    backup_body = script[
        script.index("cmd_backup() {") : script.index("recovery_redis_service() {")
    ]

    sealed_guard = 'if [[ -f "$BACKUP_DIR/recovery_complete" ]]; then'
    assert sealed_guard in backup_body
    assert backup_body.index(sealed_guard) < backup_body.index(
        'cp -a "$file" "$BACKUP_DIR/$file"'
    )
    assert "return 0" in backup_body[backup_body.index(sealed_guard) :]


def test_remote_verify_checks_internal_urls_inside_the_api_container() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    verify_body = script[
        script.index("cmd_verify() {") : script.index("cmd_rollback() {")
    ]

    assert (
        'wait_for_container_http_url crate-api "http://127.0.0.1:8585/api/status"'
        in verify_body
    )
    assert (
        'wait_for_container_http_url crate-api "http://crate-readplane:8686/readyz"'
        in verify_body
    )


def test_remote_verify_waits_for_public_routes_to_become_ready() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    verify_body = script[
        script.index("cmd_verify() {") : script.index("cmd_rollback() {")
    ]

    assert "DEPLOY_PUBLIC_WAIT_SECONDS" in script
    assert "wait_for_public_get_url" in verify_body
    assert verify_body.count("wait_for_public_url") == 4


def test_health_wait_does_not_treat_running_before_health_init_as_ready() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    wait_body = script[
        script.index("wait_for_container_healthy() {") : script.index(
            "wait_for_public_url() {"
        )
    ]

    assert ".State.Health.Status" in wait_body
    assert "{{else}}{{.State.Running}}" not in wait_body


def test_internal_api_checks_retry_with_exponential_backoff() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    verify_body = script[
        script.index("cmd_verify() {") : script.index("cmd_rollback() {")
    ]

    assert "wait_for_container_http_url" in verify_body
    assert "retry_delay=$((retry_delay * 2))" in script
    assert "DEPLOY_API_RETRY_MAX_SECONDS" in script


def test_remote_state_rollback_restores_database_before_old_images() -> None:
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    rollback_body = script[
        script.index("cmd_state_rollback() {") : script.index("cmd_cleanup() {")
    ]

    assert "cmd_state_rollback" in script
    assert "pg_restore" in script
    assert "redis-durable.tar.gz" in script
    assert 'stop_existing_services "${PROJECT_SERVICES[@]}"' in rollback_body
    assert rollback_body.index("pg_restore") < rollback_body.index(
        'log "Restarting recovered release'
    )


HOST_LOCK_FUNCTIONS = (
    "host_lock_acquire",
    "host_lease_field",
    "host_lease_refuse_other",
    "host_guard",
    "cmd_host_lock",
    "cmd_host_unlock",
)
MUTATING_STEPS = {
    "backup",
    "backup-before-upgrade",
    "recovery-snapshot",
    "config",
    "pull",
    "up",
    "agent-context",
    "rollback",
    "state-rollback",
    "cleanup",
}


def _flock_bin(tmp_path: Path) -> str:
    """Real flock on Linux; an fcntl shim with the same fd semantics elsewhere."""
    if shutil.which("flock"):
        return os.environ["PATH"]
    shim_dir = tmp_path / "flock-bin"
    shim_dir.mkdir(exist_ok=True)
    shim = shim_dir / "flock"
    shim.write_text(
        f"#!{__import__('sys').executable}\n"
        "import fcntl, sys, time\n"
        "args = sys.argv[1:]\n"
        "wait = float(args[args.index('-w') + 1]) if '-w' in args else None\n"
        "fd = int(args[-1])\n"
        "deadline = time.monotonic() + (wait or 0)\n"
        "while True:\n"
        "    try:\n"
        "        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "        sys.exit(0)\n"
        "    except BlockingIOError:\n"
        "        if wait is not None and time.monotonic() >= deadline:\n"
        "            sys.exit(1)\n"
        "        time.sleep(0.05)\n"
    )
    shim.chmod(0o755)
    return f"{shim_dir}{os.pathsep}{os.environ['PATH']}"


def _host_lock_shell(tmp_path: Path, owner: str, body: str, *, confirm: str = ""):
    functions = "\n".join(_shell_function(name) for name in HOST_LOCK_FUNCTIONS)
    script = (
        f"HOST_LOCK_DIR='{tmp_path / 'server/.deploy'}'\n"
        f"HOST_LOCK_OWNER='{owner}'\n"
        f"HOST_LOCK_CONFIRM='{confirm}'\n"
        "HOST_LOCK_WAIT_SECONDS=1\n"
        f"{functions}\n{body}\n"
    )
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "PATH": _flock_bin(tmp_path)},
        check=False,
    )


def test_host_lease_serializes_owners_and_requires_confirmation_to_break(tmp_path):
    lease = tmp_path / "server/.deploy/host-mutation.lease"

    assert _host_lock_shell(tmp_path, "deploy-a", "cmd_host_lock").returncode == 0
    assert "owner=deploy-a" in lease.read_text()

    other = _host_lock_shell(tmp_path, "obs-b", "host_guard touch '$PWD/never'")
    same = _host_lock_shell(
        tmp_path, "deploy-a", f"host_guard touch '{tmp_path / 'ran'}'"
    )
    second = _host_lock_shell(tmp_path, "obs-b", "cmd_host_lock")
    refused = _host_lock_shell(tmp_path, "obs-b", "cmd_host_unlock")

    assert other.returncode == 1 and "held by deploy-a" in other.stderr
    assert not (tmp_path / "never").exists()
    assert same.returncode == 0 and (tmp_path / "ran").exists()
    assert second.returncode == 1
    assert refused.returncode == 1 and "break-host-lock" in refused.stderr
    assert "owner=deploy-a" in lease.read_text()

    broken = _host_lock_shell(
        tmp_path, "obs-b", "cmd_host_unlock", confirm="break-host-lock"
    )
    assert broken.returncode == 0 and not lease.exists()
    assert _host_lock_shell(tmp_path, "obs-b", "cmd_host_unlock").returncode == 0


def test_host_guard_waits_for_a_running_mutation_then_fails_without_effect(tmp_path):
    lock = tmp_path / "server/.deploy/host-mutation.lock"
    lock.parent.mkdir(parents=True)
    holder = subprocess.Popen(
        [
            __import__("sys").executable,
            "-c",
            (
                "import fcntl, sys, time\n"
                f"f = open({str(lock)!r}, 'a')\n"
                "fcntl.flock(f, fcntl.LOCK_EX)\n"
                "print('held', flush=True)\n"
                "time.sleep(30)\n"
            ),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        result = _host_lock_shell(
            tmp_path, "deploy-a", f"host_guard touch '{tmp_path / 'ran'}'"
        )
    finally:
        holder.kill()
        holder.wait()

    assert result.returncode == 1
    assert "kept the lock" in result.stderr
    assert not (tmp_path / "ran").exists()
    assert (
        _host_lock_shell(
            tmp_path, "deploy-a", f"host_guard touch '{tmp_path / 'ran'}'"
        ).returncode
        == 0
    )


def test_remote_dispatch_guards_every_mutating_step_and_leaves_reads_free():
    script = (ROOT / "scripts/deploy-remote.sh").read_text()
    dispatch = script[script.index('case "${1:-}" in') :]
    routes = {}
    for line in dispatch.splitlines()[1:]:
        step, separator, action = line.strip().partition(") ")
        if separator and not step.startswith("*"):
            routes[step] = action.rstrip(" ;")

    assert {
        step for step, action in routes.items() if action.startswith("host_guard ")
    } == (MUTATING_STEPS)
    assert routes["host-lock"] == "cmd_host_lock"
    assert routes["host-unlock"] == "cmd_host_unlock"
    for step in ("release-preflight", "preflight", "verify", "ps", "diagnose"):
        assert not routes[step].startswith("host_guard")


def test_local_deploy_holds_the_lease_around_every_mutating_sequence():
    script = (ROOT / "scripts/deploy.sh").read_text()

    def body(name):
        start = script.index(f"{name}() {{")
        return script[start : script.index("\n}\n", start)]

    for name, first_mutation in (
        ("run_deploy", "remote_deploy backup"),
        ("run_recovery_snapshot", "remote_deploy recovery-snapshot"),
        ("run_rollback", "remote_deploy state-rollback"),
        ("run_image_rollback", "remote_deploy rollback"),
    ):
        text = body(name)
        assert text.index("acquire_host_lease") < text.index(first_mutation), name
    assert "release_host_lease" in body("cleanup")
    assert "remote_deploy host-lock" in body("acquire_host_lease")
    assert "remote_deploy host-unlock" in body("release_host_lease")
    assert "acquire_host_lease" not in body("run_preflight")


def test_local_lease_release_runs_once_and_reports_a_failed_release(tmp_path):
    script = (ROOT / "scripts/deploy.sh").read_text()
    start = script.index("release_host_lease() {")
    release = script[start : script.index("\n}\n", start) + 3]
    calls = tmp_path / "calls"
    shell = (
        f"remote_deploy() {{ echo \"$1\" >> '{calls}'; return 1; }}\n"
        "DEPLOY_ID=deploy-a\nHOST_LEASE_HELD=1\n"
        f"{release}\nrelease_host_lease\nrelease_host_lease\n"
    )

    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", shell],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert calls.read_text().splitlines() == ["host-unlock"]
    assert "make deploy-unlock DEPLOY_ID=deploy-a" in result.stderr


def test_grafana_target_tunnels_loopback_grafana_and_opens_it() -> None:
    output = _make_dry_run("observability-grafana", "GRAFANA_LOCAL_PORT=3999")

    assert "-L 3999:127.0.0.1:3001 crate@95.216.3.27" in output
    assert "ExitOnForwardFailure=yes" in output
    assert 'open "http://localhost:3999"' in output


def _queue_contract(services: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "python3",
            "-I",
            str(ROOT / "scripts/worker_queue_contract.py"),
            "-",
        ],
        input=json.dumps({"services": services}),
        capture_output=True,
        text=True,
        check=False,
    )


def _worker(queues: str) -> dict:
    return {"command": ["worker", "--queues", queues, "--processes", "3"]}


def test_preflight_requires_ai_consumers() -> None:
    missing = _queue_contract(
        {
            "crate-worker": _worker("default,fast"),
            "crate-maintenance-worker": _worker("maintenance"),
            "crate-api": {"command": ["api"]},
        }
    )
    assert missing.returncode == 1
    assert "ai" in missing.stderr and "ai_bulk" in missing.stderr

    partial = _queue_contract({"crate-worker": _worker("default,fast,ai,content")})
    assert partial.returncode == 1
    assert "ai_bulk" in partial.stderr

    complete = _queue_contract(
        {"crate-worker": _worker("default,fast,content,ai,ai_bulk")}
    )
    assert complete.returncode == 0, complete.stderr


def test_preflight_requires_a_content_consumer() -> None:
    missing = _queue_contract({"crate-worker": _worker("default,fast,ai,ai_bulk")})
    assert missing.returncode == 1
    assert "content" in missing.stderr

    unreadable = subprocess.run(
        ["python3", "-I", str(ROOT / "scripts/worker_queue_contract.py"), "-"],
        input="",
        capture_output=True,
        text=True,
        check=False,
    )
    assert unreadable.returncode == 2
    assert "Traceback" not in unreadable.stderr

    local_script = (ROOT / "scripts/deploy.sh").read_text()
    remote_script = (ROOT / "scripts/deploy-remote.sh").read_text()
    local_body = local_script[
        local_script.index("local_preflight() {") : local_script.index(
            "sync_config() {"
        )
    ]
    staging = local_script[
        local_script.index("stage_remote_preflight_payload() {") : local_script.index(
            "resolve_remote_release_settings() {"
        )
    ]
    remote_body = remote_script[
        remote_script.index("cmd_release_preflight() {") : remote_script.index(
            "wait_for_container_running() {"
        )
    ]
    assert "config --format json" in local_body
    assert 'scripts/worker_queue_contract.py" -' in local_body
    assert "scripts/worker_queue_contract.py" in staging
    assert "config --format json" in remote_body
    assert '"$DEPLOY_CANDIDATE_DIR/worker_queue_contract.py" -' in remote_body


def test_production_compose_satisfies_the_worker_queue_contract() -> None:
    services = load_compose((ROOT / "docker-compose.yaml").read_text())["services"]
    result = _queue_contract(
        {
            name: {"command": service.get("command")}
            for name, service in services.items()
        }
    )
    assert result.returncode == 0, result.stderr


def test_worker_queue_contract_matches_the_ai_and_content_lanes() -> None:
    from crate.ai.queues import AI_QUEUES
    from crate.content_queue import CONTENT_QUEUE

    import runpy

    contract = runpy.run_path(str(ROOT / "scripts/worker_queue_contract.py"))
    assert contract["REQUIRED_QUEUES"] == (*AI_QUEUES, CONTENT_QUEUE)


@pytest.mark.parametrize(
    "service,consumes",
    [
        ({"command": ["worker", "--queues=default,content,ai,ai_bulk"]}, True),
        (
            {"command": "worker --queues=default,content,ai,ai_bulk --processes 2"},
            True,
        ),
        (
            {"command": ["worker", "--queues", "content,ai,ai_bulk"], "scale": 0},
            False,
        ),
        (
            {
                "command": ["worker", "--queues", "content,ai,ai_bulk"],
                "deploy": {"replicas": 0},
            },
            False,
        ),
        (
            {
                "command": ["worker", "--queues", "content,ai,ai_bulk"],
                "profiles": ["agent"],
            },
            False,
        ),
    ],
    ids=["equals-list", "equals-string", "scale-0", "replicas-0", "profile"],
)
def test_worker_queue_contract_reads_every_command_form(service, consumes) -> None:
    result = _queue_contract({"crate-worker": service})
    assert (result.returncode == 0) is consumes, result.stderr


def _deploy_function(name: str) -> str:
    script = (ROOT / "scripts/deploy.sh").read_text()
    start = script.index(f"{name}() {{")
    return script[start : script.index("\n}\n", start) + 3]


def _deployed_manifest(tmp_path: Path) -> tuple[str, str]:
    spec = importlib.util.spec_from_file_location(
        "crate_release_manifest_for_deploy", ROOT / "scripts/release_manifest.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    old, new = "a" * 40, "b" * 40
    previous = module.assemble_manifest(
        release_sha=old,
        registry="ghcr.io",
        owner="thecrateapp",
        previous=None,
        changed_digests={
            name: f"sha256:{index:064x}"
            for index, name in enumerate(module.ALL_IMAGE_SPECS, start=1)
        },
    )
    manifest = module.assemble_manifest(
        release_sha=new,
        registry="ghcr.io",
        owner="thecrateapp",
        previous=previous,
        changed_digests={"api": f"sha256:{999:064x}"},
    )
    (tmp_path / "release-manifest.json").write_text(json.dumps(manifest))
    return old, new


def _record_sentry_deploys(
    tmp_path: Path, *, token: str | None, cli_exit: int = 0
) -> tuple[subprocess.CompletedProcess, list[str]]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    cli = fake_bin / "sentry-cli"
    cli.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\n\' "$*" >> "$FAKE_SENTRY_LOG"\n'
        'exit "$FAKE_SENTRY_EXIT"\n'
    )
    cli.chmod(0o755)
    calls = tmp_path / "sentry-cli.log"
    env = {
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "FAKE_SENTRY_LOG": str(calls),
        "FAKE_SENTRY_EXIT": str(cli_exit),
    }
    if token is not None:
        env["SENTRY_AUTH_TOKEN"] = token
    script = (
        f'ROOT_DIR="{ROOT}"\nTMP_DIR="{tmp_path}"\nDEPLOY_ID=20261106-101500\n'
        + _deploy_function("log")
        + _deploy_function("record_sentry_deploys")
        + "\nrecord_sentry_deploys\n"
    )
    result = subprocess.run(
        ["bash", "-Eeuo", "pipefail", "-c", script],
        capture_output=True,
        text=True,
        env=env,
    )
    lines = calls.read_text().splitlines() if calls.exists() else []
    return result, lines


def test_deploy_marks_every_deployed_sentry_release_in_production(
    tmp_path: Path,
) -> None:
    old, new = _deployed_manifest(tmp_path)

    result, calls = _record_sentry_deploys(tmp_path, token="test-token")

    assert result.returncode == 0, result.stderr
    assert calls == [
        f"deploys --org ninja-development new --release {release}"
        " --env production --name 20261106-101500"
        for release in (f"cast-receiver-{old}", f"crate-{old}", f"crate-{new}")
    ]


def test_deploy_skips_sentry_markers_without_a_token(tmp_path: Path) -> None:
    _deployed_manifest(tmp_path)

    result, calls = _record_sentry_deploys(tmp_path, token=None)

    assert result.returncode == 0, result.stderr
    assert calls == []
    assert "Skipping Sentry deploy markers" in result.stdout


def test_a_sentry_failure_never_fails_a_finished_deploy(tmp_path: Path) -> None:
    _deployed_manifest(tmp_path)

    result, calls = _record_sentry_deploys(tmp_path, token="test-token", cli_exit=1)

    assert result.returncode == 0, result.stderr
    assert len(calls) == 3
    assert "could not record the Sentry deploy" in result.stdout


def test_deploy_records_sentry_markers_after_verifying_and_before_cleanup() -> None:
    run_deploy = _deploy_function("run_deploy")

    verify = run_deploy.index("remote_deploy verify")
    record = run_deploy.index("record_sentry_deploys")
    cleanup = run_deploy.index("\n  cleanup\n")
    assert verify < record < cleanup


def _agent_context_host(tmp_path: Path, *, operator_root: str = "") -> tuple[Path, str]:
    """A deploy directory whose host has never created an agent context."""
    release = "c" * 40
    (tmp_path / "deploy/hermes").mkdir(parents=True)
    shutil.copy(
        ROOT / "deploy/hermes/activate_context.py",
        tmp_path / "deploy/hermes/activate_context.py",
    )
    (tmp_path / ".env").write_text(
        f"DATA_DIR={tmp_path / 'data'}\nCRATE_RELEASE_SHA={release}\n"
        f"CRATE_OPERATOR_ROOT={operator_root}\n"
    )
    (tmp_path / ".deploy").mkdir()
    (tmp_path / ".deploy/release-manifest.json").write_text(
        json.dumps({"release_sha": release})
    )
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "context-manifest.json").write_text(
        json.dumps(
            {
                "release_sha": release,
                "deployment": {"release_sha": release},
                "files": {},
            }
        )
    )
    subprocess.run(
        [
            "tar",
            "-czf",
            str(tmp_path / ".deploy/agent-context.candidate.tar.gz"),
            "-C",
            str(bundle),
            ".",
        ],
        check=True,
    )
    return tmp_path / "data/crate-agent/context", release


def _run_agent_context_function(tmp_path: Path, command: str):
    script = "\n".join(
        _shell_function(name)
        for name in (
            "env_file_value",
            "env_value",
            "record_agent_deployment",
            "activate_agent_context",
        )
    )
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script + "\n" + command + "\n"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )


def test_every_deploy_records_the_release_marker_for_the_agent(tmp_path: Path):
    context, release = _agent_context_host(tmp_path)
    result = _run_agent_context_function(tmp_path, "record_agent_deployment verified")
    assert result.returncode == 0, result.stderr
    marker = json.loads((context / "deployment.json").read_text())
    assert (marker["release_sha"], marker["state"]) == (release, "verified")


def test_every_deploy_activates_the_exact_release_context(tmp_path: Path):
    context, release = _agent_context_host(tmp_path)
    result = _run_agent_context_function(tmp_path, "activate_agent_context")
    assert result.returncode == 0, result.stderr
    assert (context / "active").resolve().name.startswith(release + "-")
    assert json.loads((context / "deployment.json").read_text())["state"] == "verified"


def test_a_missing_managed_operator_context_still_fails_closed(tmp_path: Path):
    _agent_context_host(tmp_path, operator_root=str(tmp_path / "operator"))
    result = _run_agent_context_function(tmp_path, "activate_agent_context")
    assert result.returncode != 0
    assert "Managed operator context destination is missing" in result.stderr
    assert not (tmp_path / "operator").exists()


@pytest.mark.parametrize(
    "command", ["record_agent_deployment verified", "activate_agent_context"]
)
def test_agent_context_needs_a_data_directory(tmp_path: Path, command: str):
    _agent_context_host(tmp_path)
    env = (tmp_path / ".env").read_text()
    (tmp_path / ".env").write_text(
        "\n".join(line for line in env.splitlines() if not line.startswith("DATA_DIR="))
        + "\n"
    )
    script = "\n".join(
        _shell_function(name)
        for name in (
            "env_file_value",
            "env_value",
            "record_agent_deployment",
            "activate_agent_context",
        )
    )
    # A stub mkdir records any attempt to create a context outside DATA_DIR.
    script = 'mkdir() { echo "mkdir $*" >&2; return 1; }\n' + script
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script + "\n" + command + "\n"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "mkdir" not in result.stderr
