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
import os

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import env_snapshot
from plugin_management.env_snapshot import (
    EnvDiff,
    diff_snapshots,
)
from plugin_management.env_snapshot import (
    env_snapshot as take_env_snapshot,
)
from plugin_management.errors import InstallError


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


def _site_packages(workspace):
    prefix = workspace / ".pixi" / "envs" / "default"
    rel = (
        ("Lib", "site-packages")
        if os.name == "nt"
        else ("lib", "python3.12", "site-packages")
    )
    path = prefix.joinpath(*rel)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_meta(workspace, filename, record, *, with_site_packages=True):
    meta_dir = workspace / ".pixi" / "envs" / "default" / "conda-meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / filename).write_text(json.dumps(record), encoding="utf-8")

    if with_site_packages:
        _site_packages(workspace)


def _write_dist_info(workspace, dirname, metadata, installer=None):
    dist_info = _site_packages(workspace) / dirname
    dist_info.mkdir(parents=True, exist_ok=True)

    if metadata is not None:
        (dist_info / "METADATA").write_text(metadata, encoding="utf-8")

    if installer is not None:
        (dist_info / "INSTALLER").write_text(installer, encoding="utf-8")

    return dist_info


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

    assert take_env_snapshot(cwd=tmp_path) == {"numpy": ("2.1.0", "py313h0", "conda")}


def test_env_snapshot_raises_on_malformed_record_while_lenient_skips(tmp_path, caplog):
    _write_meta(
        tmp_path,
        "numpy-2.1.0-b0.json",
        {"name": "numpy", "version": "2.1.0", "build": "b0"},
    )
    meta_dir = tmp_path / ".pixi" / "envs" / "default" / "conda-meta"
    (meta_dir / "broken.json").write_text("not valid json {{{", encoding="utf-8")
    (meta_dir / "history").write_text("==> 2026-01-01 <==\n", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        with pytest.raises(InstallError):
            take_env_snapshot(cwd=tmp_path)

    assert env_snapshot._try_snapshot(tmp_path) is None
    assert [r["name"] for r in env_snapshot._read_conda_meta(tmp_path)] == ["numpy"]
    assert "broken.json" in caplog.text


def test_env_snapshot_missing_conda_meta_raises(tmp_path):
    with pytest.raises(InstallError, match="conda-meta"):
        take_env_snapshot(cwd=tmp_path)


def test_env_snapshot_reads_pypi_dist_info(tmp_path):
    _write_meta(
        tmp_path,
        "numpy-2.1.0-b0.json",
        {"name": "numpy", "version": "2.1.0", "build": "b0"},
    )
    _write_dist_info(
        tmp_path,
        "PySide6-6.8.1.dist-info",
        "Metadata-Version: 2.1\nName: PySide6\nVersion: 6.8.1\n\nBody text.\n",
        installer="uv\n",
    )
    _write_dist_info(
        tmp_path,
        "opencv_python-4.10.0.dist-info",
        "Metadata-Version: 2.1\nName: opencv_python\nVersion: 4.10.0\n",
    )

    assert take_env_snapshot(cwd=tmp_path) == {
        "numpy": ("2.1.0", "b0", "conda"),
        "pyside6": ("6.8.1", "", "pypi"),
        "opencv-python": ("4.10.0", "", "pypi"),
    }


def test_env_snapshot_skips_conda_installer_and_prefers_conda_on_collision(tmp_path):
    _write_meta(
        tmp_path,
        "foo_bar-1.0.0-b0.json",
        {"name": "foo_bar", "version": "1.0.0", "build": "b0"},
    )
    _write_dist_info(
        tmp_path,
        "conda_only-2.0.0.dist-info",
        "Metadata-Version: 2.1\nName: conda-only\nVersion: 2.0.0\n",
        installer="conda\n",
    )
    _write_dist_info(
        tmp_path,
        "foo_bar-9.9.9.dist-info",
        "Metadata-Version: 2.1\nName: Foo-Bar\nVersion: 9.9.9\n",
        installer="pip\n",
    )

    assert take_env_snapshot(cwd=tmp_path) == {"foo_bar": ("1.0.0", "b0", "conda")}


def test_env_snapshot_missing_site_packages_raises_and_degrades(tmp_path):
    _write_meta(
        tmp_path,
        "numpy-2.1.0-b0.json",
        {"name": "numpy", "version": "2.1.0", "build": "b0"},
        with_site_packages=False,
    )

    with pytest.raises(InstallError, match="site-packages"):
        take_env_snapshot(cwd=tmp_path)

    assert env_snapshot._try_snapshot(tmp_path) is None


def test_env_snapshot_unreadable_dist_info_warns_and_raises(tmp_path, caplog):
    _write_meta(
        tmp_path,
        "numpy-2.1.0-b0.json",
        {"name": "numpy", "version": "2.1.0", "build": "b0"},
    )
    _write_dist_info(tmp_path, "broken-1.0.dist-info", metadata=None)

    with caplog.at_level(logging.WARNING):
        with pytest.raises(InstallError):
            take_env_snapshot(cwd=tmp_path)

    assert "broken-1.0.dist-info" in caplog.text
    assert env_snapshot._try_snapshot(tmp_path) is None


def test_env_snapshot_skips_editable_pypi_distributions(tmp_path):
    _write_meta(
        tmp_path,
        "numpy-2.1.0-b0.json",
        {"name": "numpy", "version": "2.1.0", "build": "b0"},
    )
    editable_dir = _write_dist_info(
        tmp_path,
        "microdrop-0.1.dev1.dist-info",
        "Metadata-Version: 2.1\nName: microdrop\nVersion: 0.1.dev1+g123.d2026\n",
        installer="uv\n",
    )
    (editable_dir / "direct_url.json").write_text(
        json.dumps({"url": "file:///workspace", "dir_info": {"editable": True}}),
        encoding="utf-8",
    )
    wheel_dir = _write_dist_info(
        tmp_path,
        "helper-1.2.3.dist-info",
        "Metadata-Version: 2.1\nName: helper\nVersion: 1.2.3\n",
        installer="uv\n",
    )
    (wheel_dir / "direct_url.json").write_text(
        json.dumps({"url": "https://example.com/helper-1.2.3.whl", "archive_info": {}}),
        encoding="utf-8",
    )

    assert take_env_snapshot(cwd=tmp_path) == {
        "numpy": ("2.1.0", "b0", "conda"),
        "helper": ("1.2.3", "", "pypi"),
    }
