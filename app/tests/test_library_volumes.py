"""Library volume markers: a missing marker means its volume is missing."""

import errno
import logging
import os

import pytest

from crate import library_volumes
from crate.library_volumes import (
    LIBRARY_VOLUMES_ENV,
    LibraryVolumeGuard,
    LibraryVolumesUnavailable,
    configured_library_volumes,
    missing_library_volumes,
    require_library_volumes,
    volume_marker_path,
)


@pytest.fixture(autouse=True)
def _fresh_invalid_name_reports(monkeypatch):
    monkeypatch.setattr(library_volumes, "_reported_invalid_names", set())


def _mark(root, *names):
    for name in names:
        volume_marker_path(root, name).write_text("")


@pytest.mark.parametrize("value", [None, "", " , ,"])
def test_unset_or_empty_setting_disables_the_guard(monkeypatch, tmp_path, value):
    if value is None:
        monkeypatch.delenv(LIBRARY_VOLUMES_ENV, raising=False)
    else:
        monkeypatch.setenv(LIBRARY_VOLUMES_ENV, value)

    assert configured_library_volumes() == []
    assert missing_library_volumes(tmp_path) == []
    require_library_volumes(tmp_path)


def test_unset_setting_never_reads_the_config(monkeypatch):
    monkeypatch.delenv(LIBRARY_VOLUMES_ENV, raising=False)

    def _fail():
        raise AssertionError("the library root was resolved with the guard off")

    monkeypatch.setattr(library_volumes, "_default_library_root", _fail)

    assert missing_library_volumes() == []


def test_names_are_trimmed_and_deduplicated(monkeypatch):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, " local , storagebox,local,")

    assert configured_library_volumes() == ["local", "storagebox"]


def test_all_markers_present(monkeypatch, tmp_path):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local,storagebox")
    _mark(tmp_path, "local", "storagebox")

    assert missing_library_volumes(tmp_path) == []
    require_library_volumes(tmp_path)


def test_one_missing_marker(monkeypatch, tmp_path):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local,storagebox")
    _mark(tmp_path, "local")

    assert missing_library_volumes(tmp_path) == ["storagebox"]
    with pytest.raises(LibraryVolumesUnavailable) as raised:
        require_library_volumes(tmp_path)
    assert raised.value.missing == ["storagebox"]
    assert "storagebox" in str(raised.value)


def test_marker_path_is_a_dot_file_at_the_library_root(tmp_path):
    assert volume_marker_path(tmp_path, "box") == tmp_path / ".crate-volume-box"


@pytest.mark.parametrize("name", ["Box", "-box", "box_2", "b" * 33, "box/../x"])
def test_invalid_name_fails_closed_and_logs_once(monkeypatch, tmp_path, caplog, name):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, f"local,{name}")
    _mark(tmp_path, "local")
    # A marker that happens to exist does not make an invalid name valid.
    try:
        (tmp_path / f".crate-volume-{name}").write_text("")
    except OSError:
        pass

    with caplog.at_level(logging.ERROR, logger="crate.library_volumes"):
        assert missing_library_volumes(tmp_path) == [name]
        assert missing_library_volumes(tmp_path) == [name]

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert LIBRARY_VOLUMES_ENV in errors[0].getMessage()


def test_longest_valid_name_is_accepted(monkeypatch, tmp_path):
    name = "a" + "b" * 31
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, name)
    _mark(tmp_path, name)

    assert missing_library_volumes(tmp_path) == []


def test_marker_stat_error_counts_as_missing(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local,storagebox")
    _mark(tmp_path, "local", "storagebox")
    real_stat = os.stat
    broken = str(volume_marker_path(tmp_path, "storagebox"))

    def _stat(path, *args, **kwargs):
        if str(path) == broken:
            raise OSError(errno.EIO, "Input/output error", broken)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(library_volumes.os, "stat", _stat)

    with caplog.at_level(logging.WARNING, logger="crate.library_volumes"):
        assert missing_library_volumes(tmp_path) == ["storagebox"]
    assert "unreadable" in caplog.text


def test_unreadable_default_root_counts_every_volume_missing(monkeypatch):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local,storagebox")

    def _no_config():
        raise FileNotFoundError("/app/config.yaml")

    monkeypatch.setattr(library_volumes, "_default_library_root", _no_config)

    assert missing_library_volumes() == ["local", "storagebox"]


def test_default_root_comes_from_the_library_path(monkeypatch, tmp_path):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local")
    _mark(tmp_path, "local")
    monkeypatch.setattr(
        "crate.config.load_config", lambda path=None: {"library_path": str(tmp_path)}
    )

    assert missing_library_volumes() == []


def test_guard_warns_once_per_missing_set_and_resets(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local,storagebox")
    _mark(tmp_path, "local")
    guard = LibraryVolumeGuard(tmp_path)

    with caplog.at_level(logging.WARNING, logger="crate.library_volumes"):
        assert guard.missing() == ["storagebox"]
        assert guard.missing() == ["storagebox"]
        guard.skipped += 2
        warnings = [r for r in caplog.records if "Skipping deletion" in r.message]
        assert len(warnings) == 1
        assert "storagebox" in warnings[0].getMessage()
        assert guard.missing_volumes == ["storagebox"]

        guard.reset()
        assert guard.skipped == 0 and guard.missing_volumes == []
        guard.missing()
        warnings = [r for r in caplog.records if "Skipping deletion" in r.message]
        assert len(warnings) == 2


def test_guard_reports_nothing_when_all_volumes_are_present(monkeypatch, tmp_path):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local,storagebox")
    _mark(tmp_path, "local", "storagebox")
    guard = LibraryVolumeGuard(tmp_path)

    assert guard.missing() == []
    assert guard.missing_volumes == []


def test_guard_warns_again_after_the_volume_returned(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(LIBRARY_VOLUMES_ENV, "local,storagebox")
    _mark(tmp_path, "local")
    marker = volume_marker_path(tmp_path, "storagebox")
    guard = LibraryVolumeGuard(tmp_path)

    with caplog.at_level(logging.WARNING, logger="crate.library_volumes"):
        guard.missing()
        marker.write_text("")
        assert guard.missing() == []
        marker.unlink()
        guard.missing()

    warnings = [r for r in caplog.records if "Skipping deletion" in r.message]
    assert len(warnings) == 2
