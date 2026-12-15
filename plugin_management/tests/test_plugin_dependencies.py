# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for pixi manifest and conda-meta plugin dependency inspection."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import plugin_dependencies

LAUNCHER_MANIFEST = """
[tool.pixi.dependencies]
heater-microdrop-plugin = ">=1.10.1,<2"

[tool.pixi.feature.prod-plugins.dependencies]
fluorescence-microdrop-plugin = ">=3.0.0,<4"

[tool.pixi.environments]
prod = { features = ["prod-plugins"], solve-group = "default" }
test = []
"""


def _write_conda_meta(prefix, name, version, depends=(), build="py_0"):
    meta_dir = prefix / "conda-meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "name": name,
        "version": version,
        "build": build,
        "depends": list(depends),
    }
    (meta_dir / f"{name}-{version}-{build}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )


def _write_manifest(prefix, text="[tool.pixi.dependencies]\n"):
    (prefix / "pyproject.toml").write_text(text, encoding="utf-8")


def test_direct_dependency_plugin(tmp_path, monkeypatch):
    _write_manifest(tmp_path)
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=["heater-microdrop-plugin >=1.10.0,<2"],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights_and_heater",
        ["lights_and_heater", "heater_microdrop_plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert result == {"heater-microdrop-plugin": "1.10.1"}


def test_transitive_dependency_plugin(tmp_path, monkeypatch):
    _write_manifest(tmp_path)
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["mid-plugin >=1.0"])
    _write_conda_meta(tmp_path, "mid-plugin", "2.0.0", depends=["leaf-plugin >=0.5"])
    _write_conda_meta(tmp_path, "leaf-plugin", "0.5.1")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "top-plugin",
        ["top-plugin", "mid-plugin", "leaf-plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert list(result.items()) == [
        ("leaf-plugin", "0.5.1"),
        ("mid-plugin", "2.0.0"),
    ]


def test_excludes_top_level_declared_dependency(tmp_path, monkeypatch):
    _write_manifest(tmp_path, LAUNCHER_MANIFEST)
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=["heater-microdrop-plugin >=1.10.0", "other-dep-plugin >=0.1.0"],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    _write_conda_meta(tmp_path, "other-dep-plugin", "0.2.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "test")

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater",
        ["lights-and-heater", "heater-microdrop-plugin", "other-dep-plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert result == {"other-dep-plugin": "0.2.0"}


def test_excludes_dependency_in_running_env_feature(tmp_path, monkeypatch):
    _write_manifest(tmp_path, LAUNCHER_MANIFEST)
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=["fluorescence-microdrop-plugin >=3.0.0", "other-dep-plugin >=0.1.0"],
    )
    _write_conda_meta(tmp_path, "fluorescence-microdrop-plugin", "3.0.2")
    _write_conda_meta(tmp_path, "other-dep-plugin", "0.2.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater",
        ["lights-and-heater", "fluorescence-microdrop-plugin", "other-dep-plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert result == {"other-dep-plugin": "0.2.0"}


def test_keeps_dependency_only_in_inactive_env_feature(tmp_path, monkeypatch):
    _write_manifest(tmp_path, LAUNCHER_MANIFEST)
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=["fluorescence-microdrop-plugin >=3.0.0"],
    )
    _write_conda_meta(tmp_path, "fluorescence-microdrop-plugin", "3.0.2")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "test")

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater",
        ["lights-and-heater", "fluorescence-microdrop-plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert result == {"fluorescence-microdrop-plugin": "3.0.2"}


def test_excludes_dependency_needed_by_another_installed_plugin(tmp_path, monkeypatch):
    _write_manifest(tmp_path)
    _write_conda_meta(
        tmp_path,
        "plugin-a",
        "1.0.0",
        depends=["shared-plugin >=1.0", "only-a-plugin >=1.0"],
    )
    _write_conda_meta(tmp_path, "plugin-b", "1.0.0", depends=["shared-plugin >=1.0"])
    _write_conda_meta(tmp_path, "shared-plugin", "1.2.0")
    _write_conda_meta(tmp_path, "only-a-plugin", "0.4.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "plugin-a",
        ["plugin-a", "plugin-b", "shared-plugin", "only-a-plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert result == {"only-a-plugin": "0.4.0"}


def test_excludes_non_plugin_dependency(tmp_path, monkeypatch):
    _write_manifest(tmp_path)
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=["heater-microdrop-plugin >=1.10.0", "numpy >=2.0"],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    _write_conda_meta(tmp_path, "numpy", "2.1.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater",
        ["lights-and-heater", "heater-microdrop-plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert result == {"heater-microdrop-plugin": "1.10.1"}


@pytest.mark.parametrize("malformed", [False, True])
def test_missing_or_unreadable_conda_meta_returns_empty(tmp_path, malformed):
    if malformed:
        meta_dir = tmp_path / "conda-meta"
        meta_dir.mkdir()
        (meta_dir / "lights-and-heater-1.0.0-py_0.json").write_text(
            "{not json", encoding="utf-8"
        )

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater",
        ["lights-and-heater", "heater-microdrop-plugin"],
        prefix=tmp_path,
        workspace=tmp_path,
    )

    assert result == {}


def test_unreadable_manifest_still_returns_removable_dependency(tmp_path, monkeypatch):
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["dep-plugin >=1.0"])
    _write_conda_meta(tmp_path, "dep-plugin", "1.1.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "top-plugin", ["top-plugin", "dep-plugin"], prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"dep-plugin": "1.1.0"}


def test_excludes_dependency_in_list_environment_entry(tmp_path, monkeypatch):
    _write_manifest(
        tmp_path,
        '[tool.pixi.feature.feat.dependencies]\ndep-plugin = ">=1.0"\n'
        '[tool.pixi.environments]\ntest = ["feat"]\n',
    )
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["dep-plugin >=1.0"])
    _write_conda_meta(tmp_path, "dep-plugin", "1.1.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "test")

    result = plugin_dependencies.removable_plugin_dependencies(
        "top-plugin", ["top-plugin", "dep-plugin"], prefix=tmp_path, workspace=tmp_path
    )

    assert result == {}


def test_reads_pixi_toml_manifest(tmp_path, monkeypatch):
    (tmp_path / "pixi.toml").write_text(
        '[dependencies]\ndep-plugin = ">=1.0"\n', encoding="utf-8"
    )
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["dep-plugin >=1.0"])
    _write_conda_meta(tmp_path, "dep-plugin", "1.1.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "top-plugin", ["top-plugin", "dep-plugin"], prefix=tmp_path, workspace=tmp_path
    )

    assert result == {}


def test_malformed_manifest_shape_returns_removable_dependency(tmp_path, monkeypatch):
    _write_manifest(tmp_path, '[tool.pixi]\nenvironments = "bad"\n')
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["dep-plugin >=1.0"])
    _write_conda_meta(tmp_path, "dep-plugin", "1.1.0")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    result = plugin_dependencies.removable_plugin_dependencies(
        "top-plugin", ["top-plugin", "dep-plugin"], prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"dep-plugin": "1.1.0"}


def test_dependent_plugins_direct(tmp_path):
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=["heater-microdrop-plugin >=1.10.0,<2"],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")

    result = plugin_dependencies.dependent_plugins(
        "heater_microdrop_plugin",
        ["lights_and_heater", "heater_microdrop_plugin"],
        prefix=tmp_path,
    )

    assert result == ["lights-and-heater"]


def test_dependent_plugins_transitive(tmp_path):
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["mid-plugin >=1.0"])
    _write_conda_meta(tmp_path, "mid-plugin", "2.0.0", depends=["leaf-plugin >=0.5"])
    _write_conda_meta(tmp_path, "leaf-plugin", "0.5.1")

    result = plugin_dependencies.dependent_plugins(
        "leaf-plugin",
        ["top-plugin", "mid-plugin", "leaf-plugin"],
        prefix=tmp_path,
    )

    assert result == ["mid-plugin", "top-plugin"]


def test_dependent_plugins_none(tmp_path):
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["leaf-plugin >=0.5"])
    _write_conda_meta(tmp_path, "leaf-plugin", "0.5.1")

    result = plugin_dependencies.dependent_plugins(
        "top-plugin",
        ["top-plugin", "leaf-plugin"],
        prefix=tmp_path,
    )

    assert result == []


def test_dependent_plugins_missing_conda_meta_returns_none(tmp_path):
    result = plugin_dependencies.dependent_plugins(
        "heater-microdrop-plugin",
        ["lights-and-heater", "heater-microdrop-plugin"],
        prefix=tmp_path,
    )

    assert result is None


def test_dependent_plugins_skips_an_unrelated_unreadable_record(tmp_path):
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=["heater-microdrop-plugin >=1.10.0,<2"],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    (tmp_path / "conda-meta" / "broken-plugin-1.0.0-py_0.json").write_text(
        "{not json", encoding="utf-8"
    )

    result = plugin_dependencies.dependent_plugins(
        "heater-microdrop-plugin",
        ["lights-and-heater", "heater-microdrop-plugin", "broken-plugin"],
        prefix=tmp_path,
    )

    assert result == ["lights-and-heater"]
