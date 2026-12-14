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
from plugin_management import package_installer, plugin_dependencies

LAUNCHER_MANIFEST = """
[tool.pixi.dependencies]
numpy = ">=2,<3"
heater-microdrop-plugin = ">=1.10.1,<2"
magnet-microdrop-plugin = "==1.2.0"
gamepad-microdrop-plugin = { version = "==0.3.1" }

[tool.pixi.feature.prod-plugins.dependencies]
fluorescence-microdrop-plugin = ">=3.0.0,<4"

[tool.pixi.environments]
prod = { features = ["prod-plugins"], solve-group = "default" }
test = { features = [], solve-group = "default" }
"""


def _installed_plugins(monkeypatch, *names):
    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {name: "1.0" for name in names},
    )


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


# --- manifest declarations ---


def test_declared_dependencies_unreadable_manifest_raises_install_error(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pixi.dependencies", encoding="utf-8"
    )

    with pytest.raises(package_installer.InstallError, match="pixi manifest"):
        plugin_dependencies.declared_dependencies(tmp_path)


# --- feature-declared plugins ---


def test_declaring_feature_returns_feature_in_running_environment(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    dashed = plugin_dependencies.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )
    underscored = plugin_dependencies.declaring_feature(
        "fluorescence_microdrop_plugin", tmp_path
    )
    undeclared = plugin_dependencies.declaring_feature("undeclared-plugin", tmp_path)

    assert dashed == "prod-plugins"
    assert underscored == "prod-plugins"
    assert undeclared is None


def test_declaring_feature_ignores_feature_not_in_running_environment(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "test")

    result = plugin_dependencies.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


def test_declaring_feature_returns_none_when_environment_is_none(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


def test_declaring_feature_returns_none_when_environment_not_in_manifest(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "unknown")

    result = plugin_dependencies.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


@pytest.mark.parametrize(
    "env_entry",
    [
        'prod = ["first", "second"]',
        'prod = { features = ["first", "second"], solve-group = "default" }',
    ],
)
def test_declaring_feature_reads_list_and_table_environment_entries(
    tmp_path, monkeypatch, env_entry
):
    manifest = f"""
[tool.pixi.feature.first.dependencies]
shared-plugin = ">=1.0"

[tool.pixi.feature.second.dependencies]
shared-plugin = ">=1.0"
second-only-plugin = ">=1.0"

[tool.pixi.environments]
{env_entry}
"""
    (tmp_path / "pyproject.toml").write_text(manifest, encoding="utf-8")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    shared = plugin_dependencies.declaring_feature("shared-plugin", tmp_path)
    second_only = plugin_dependencies.declaring_feature("second-only-plugin", tmp_path)

    assert shared == "first"
    assert second_only == "second"


def test_declaring_feature_prefers_top_level_over_feature(tmp_path, monkeypatch):
    manifest = """
[tool.pixi.dependencies]
heater-microdrop-plugin = ">=1.0"

[tool.pixi.feature.prod-plugins.dependencies]
heater-microdrop-plugin = ">=1.0"

[tool.pixi.environments]
prod = ["prod-plugins"]
"""
    (tmp_path / "pyproject.toml").write_text(manifest, encoding="utf-8")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    dashed = plugin_dependencies.declaring_feature("heater-microdrop-plugin", tmp_path)
    underscored = plugin_dependencies.declaring_feature(
        "heater_microdrop_plugin", tmp_path
    )

    assert dashed is None
    assert underscored is None


def test_declaring_feature_unreadable_manifest_returns_none(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pixi.dependencies", encoding="utf-8"
    )
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    result = plugin_dependencies.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


def test_declaring_feature_reads_pixi_toml(tmp_path, monkeypatch):
    (tmp_path / "pixi.toml").write_text(
        """
[dependencies]
numpy = ">=2,<3"

[feature.plugins.dependencies]
magnet-microdrop-plugin = ">=1.2.0,<2"

[environments]
default = ["plugins"]
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "default")

    top_level = plugin_dependencies.declaring_feature("numpy", tmp_path)
    featured = plugin_dependencies.declaring_feature(
        "magnet_microdrop_plugin", tmp_path
    )

    assert top_level is None
    assert featured == "plugins"


# --- removable plugin dependencies ---


def test_removable_plugin_dependencies_direct_and_non_plugin(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pixi.dependencies]
lights-and-heater = ">=1.0"
""",
        encoding="utf-8",
    )
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=[
            "heater-microdrop-plugin >=1.10.0,<2",
            "fluorescence-microdrop-plugin >=3.0.0",
            "numpy >=2.0",
        ],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    _write_conda_meta(tmp_path, "fluorescence-microdrop-plugin", "3.0.2")
    _write_conda_meta(tmp_path, "numpy", "2.1.0")
    _installed_plugins(
        monkeypatch,
        "lights_and_heater",
        "heater_microdrop_plugin",
        "fluorescence-microdrop-plugin",
    )
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights_and_heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {
        "fluorescence-microdrop-plugin": "3.0.2",
        "heater-microdrop-plugin": "1.10.1",
    }


def test_removable_plugin_dependencies_reads_manifest_once(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pixi.dependencies]
lights-and-heater = ">=1.0"
""",
        encoding="utf-8",
    )
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=[
            "heater-microdrop-plugin >=1.10.0",
            "fluorescence-microdrop-plugin >=3.0.0",
            "magnet-microdrop-plugin >=1.2.0",
        ],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    _write_conda_meta(tmp_path, "fluorescence-microdrop-plugin", "3.0.2")
    _write_conda_meta(tmp_path, "magnet-microdrop-plugin", "1.2.0")
    _installed_plugins(
        monkeypatch,
        "lights-and-heater",
        "heater-microdrop-plugin",
        "fluorescence-microdrop-plugin",
        "magnet-microdrop-plugin",
    )
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    real_read = plugin_dependencies._read_pixi_manifest
    reads = []

    def counting_read(workspace):
        reads.append(workspace)

        return real_read(workspace)

    monkeypatch.setattr(plugin_dependencies, "_read_pixi_manifest", counting_read)

    plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert len(reads) == 1


def test_removable_plugin_dependencies_transitive(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pixi.dependencies]
top-plugin = ">=1.0"
""",
        encoding="utf-8",
    )
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["mid-plugin >=1.0"])
    _write_conda_meta(tmp_path, "mid-plugin", "2.0.0", depends=["leaf-plugin >=0.5"])
    _write_conda_meta(tmp_path, "leaf-plugin", "0.5.1")
    _installed_plugins(monkeypatch, "top-plugin", "mid-plugin", "leaf-plugin")
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "top-plugin", prefix=tmp_path, workspace=tmp_path
    )

    assert list(result.items()) == [
        ("mid-plugin", "2.0.0"),
        ("leaf-plugin", "0.5.1"),
    ]


def test_removable_plugin_dependencies_excludes_top_level_declared(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=[
            "heater-microdrop-plugin >=1.10.0",
            "other-dep-plugin >=0.1.0",
        ],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    _write_conda_meta(tmp_path, "other-dep-plugin", "0.2.0")
    _installed_plugins(
        monkeypatch,
        "lights-and-heater",
        "heater-microdrop-plugin",
        "other-dep-plugin",
    )
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "test")

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"other-dep-plugin": "0.2.0"}


def test_removable_plugin_dependencies_excludes_running_env_feature(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=[
            "fluorescence-microdrop-plugin >=3.0.0",
            "other-dep-plugin >=0.1.0",
        ],
    )
    _write_conda_meta(tmp_path, "fluorescence-microdrop-plugin", "3.0.2")
    _write_conda_meta(tmp_path, "other-dep-plugin", "0.2.0")
    _installed_plugins(
        monkeypatch,
        "lights-and-heater",
        "fluorescence-microdrop-plugin",
        "other-dep-plugin",
    )
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: "prod")

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"other-dep-plugin": "0.2.0"}


def test_removable_plugin_dependencies_excludes_shared_dependency(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pixi.dependencies]
plugin-a = ">=1.0"
plugin-b = ">=1.0"
""",
        encoding="utf-8",
    )
    _write_conda_meta(
        tmp_path,
        "plugin-a",
        "1.0.0",
        depends=["shared-plugin >=1.0", "only-a-plugin >=1.0"],
    )
    _write_conda_meta(tmp_path, "plugin-b", "1.0.0", depends=["shared-plugin >=1.0"])
    _write_conda_meta(tmp_path, "shared-plugin", "1.2.0")
    _write_conda_meta(tmp_path, "only-a-plugin", "0.4.0")
    _installed_plugins(
        monkeypatch,
        "plugin-a",
        "plugin-b",
        "shared-plugin",
        "only-a-plugin",
    )
    monkeypatch.setattr(plugin_dependencies, "pixi_environment_name", lambda: None)

    result = plugin_dependencies.removable_plugin_dependencies(
        "plugin-a", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"only-a-plugin": "0.4.0"}


def test_removable_plugin_dependencies_missing_conda_meta_returns_empty(
    tmp_path, monkeypatch
):
    _installed_plugins(monkeypatch, "lights-and-heater", "heater-microdrop-plugin")

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {}


def test_removable_plugin_dependencies_unreadable_meta_returns_empty(
    tmp_path, monkeypatch
):
    meta_dir = tmp_path / "conda-meta"
    meta_dir.mkdir()
    (meta_dir / "lights-and-heater-1.0.0-py_0.json").write_text(
        "{not json", encoding="utf-8"
    )
    _installed_plugins(monkeypatch, "lights-and-heater")

    result = plugin_dependencies.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {}
