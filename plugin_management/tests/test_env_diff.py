# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the pixi environment snapshot + diff that gates hot-loading."""

# Standard library imports.
import json
import logging

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import package_installer
from plugin_management.package_installer import EnvDiff, diff_snapshots, env_snapshot


def _snap(**pkgs):
    """{name: (version, build, kind)} from name="version" kwargs."""
    return {n: (v, "b0", "conda") for n, v in pkgs.items()}


def test_diff_detects_added():
    d = diff_snapshots(_snap(a="1.0"), _snap(a="1.0", b="2.0"))
    assert d.added == {"b": "2.0"}
    assert d.changed == {} and d.removed == {}


def test_diff_detects_removed():
    d = diff_snapshots(_snap(a="1.0", b="2.0"), _snap(a="1.0"))
    assert d.removed == {"b": "2.0"}
    assert d.added == {} and d.changed == {}


def test_diff_detects_changed_version():
    d = diff_snapshots(_snap(a="1.0"), _snap(a="1.1"))
    assert d.changed == {"a": ("1.0", "1.1")}


def test_diff_build_only_change_counts_as_changed():
    """A same-version rebuild replaces files on disk under live modules."""
    before = {"a": ("1.0", "b0", "conda")}
    after = {"a": ("1.0", "b1", "conda")}
    assert diff_snapshots(before, after).changed == {"a": ("1.0", "1.0")}


def test_diff_kind_change_counts_as_changed():
    before = {"a": ("1.0", "b0", "conda")}
    after = {"a": ("1.0", "b0", "pypi")}
    assert diff_snapshots(before, after).changed == {"a": ("1.0", "1.0")}


def test_is_pure_addition_only_when_nothing_else_moved():
    assert EnvDiff({"b": "1"}, {}, {}).is_pure_addition is True
    assert EnvDiff({"b": "1"}, {"a": ("1", "2")}, {}).is_pure_addition is False
    assert EnvDiff({"b": "1"}, {}, {"c": "1"}).is_pure_addition is False


def test_is_pure_removal_only_when_nothing_else_moved():
    assert EnvDiff({}, {}, {"c": "1"}).is_pure_removal is True
    assert EnvDiff({"b": "1"}, {}, {"c": "1"}).is_pure_removal is False
    assert EnvDiff({}, {"a": ("1", "2")}, {"c": "1"}).is_pure_removal is False


def test_empty_diff_is_both_pure_addition_and_pure_removal():
    """A no-op pixi call changes nothing, so both directions are trivially safe."""
    empty = EnvDiff({}, {}, {})
    assert empty.is_pure_addition is True
    assert empty.is_pure_removal is True


def _write_meta(workspace, filename, record):
    meta_dir = workspace / ".pixi" / "envs" / "default" / "conda-meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / filename).write_text(json.dumps(record), encoding="utf-8")


def test_env_snapshot_reads_conda_meta(tmp_path):
    _write_meta(
        tmp_path,
        "numpy-2.1.0-py313h0.json",
        {
            "name": "numpy",
            "version": "2.1.0",
            "build": "py313h0",
            "channel": "https://conda.anaconda.org/conda-forge/",
            "subdir": "win-64",
        },
    )

    assert env_snapshot(cwd=tmp_path) == {"numpy": ("2.1.0", "py313h0", "conda")}


def test_env_snapshot_skips_malformed_record(tmp_path, caplog):
    _write_meta(
        tmp_path,
        "numpy-2.1.0-b0.json",
        {"name": "numpy", "version": "2.1.0", "build": "b0"},
    )
    meta_dir = tmp_path / ".pixi" / "envs" / "default" / "conda-meta"
    (meta_dir / "broken.json").write_text("not valid json {{{", encoding="utf-8")
    (meta_dir / "history").write_text("==> 2026-01-01 <==\n", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        snap = env_snapshot(cwd=tmp_path)

    assert snap == {"numpy": ("2.1.0", "b0", "conda")}
    assert "broken.json" in caplog.text


def test_env_snapshot_missing_conda_meta_raises(tmp_path):
    with pytest.raises(package_installer.InstallError, match="conda-meta"):
        env_snapshot(cwd=tmp_path)
