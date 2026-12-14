# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the external plugins an environment update re-adds."""

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import env_snapshot, external_plugins, package_installer
from plugin_management.consts import PLUGIN_CHANNEL_URL
from plugin_management.errors import InstallError

# Microdrop utils imports.
from microdrop_utils.environment_update import EnvironmentUpdateError, ExternalPlugin

LAB = "https://prefix.dev/lab"


LAUNCHER_MANIFEST = """
[tool.pixi.dependencies]
numpy = ">=2,<3"
heater-microdrop-plugin = ">=1.10.1,<2"
magnet-microdrop-plugin = "==1.2.0"
gamepad-microdrop-plugin = { version = "==0.3.1" }

[tool.pixi.feature.prod-plugins.dependencies]
fluorescence-microdrop-plugin = ">=3.0.0,<4"
"""


def _installed_plugins(monkeypatch, *names, sources=None):
    """Install ``names`` as plugin dists, from ``sources`` ({name: channel},
    default: none known, so the public channel)."""
    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {name: "1.0" for name in names},
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: dict(sources or {}),
    )


def test_installed_external_plugins_reads_the_top_level_dependencies(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST)
    # Dist names may use underscores; fluorescence is only a feature
    # dependency the launcher ships, so it is not external.
    _installed_plugins(
        monkeypatch,
        "heater_microdrop_plugin",
        "magnet-microdrop-plugin",
        "gamepad-microdrop-plugin",
        "fluorescence-microdrop-plugin",
    )

    plugins = external_plugins.installed_external_plugins(tmp_path)

    assert [(p.name, p.version, p.channel) for p in plugins] == [
        ("heater-microdrop-plugin", "", PLUGIN_CHANNEL_URL),
        ("magnet-microdrop-plugin", "1.2.0", PLUGIN_CHANNEL_URL),
        ("gamepad-microdrop-plugin", "0.3.1", PLUGIN_CHANNEL_URL),
    ]


def test_installed_external_plugins_skips_uninstalled_declarations(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST)
    _installed_plugins(monkeypatch)

    assert external_plugins.installed_external_plugins(tmp_path) == []


def test_installed_external_plugins_unreadable_manifest_raises(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[tool.pixi.dependencies")
    _installed_plugins(monkeypatch, "heater-microdrop-plugin")

    with pytest.raises(InstallError, match="pixi manifest"):
        external_plugins.installed_external_plugins(tmp_path)

    provider = external_plugins.ExternalPluginsProvider()

    with pytest.raises(EnvironmentUpdateError, match="Could not tell"):
        provider.installed_external_plugins(tmp_path)


def test_reinstall_arguments_match_an_install_from_the_channel(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(args)
    )
    monkeypatch.setattr(env_snapshot, "_try_snapshot", lambda cwd: None)
    monkeypatch.setattr(package_installer, "_snapshot", lambda cwd: {})

    package_installer.install_from_channel(
        "magnet-microdrop-plugin", version="1.2.0", cwd=tmp_path
    )
    plugin = ExternalPlugin(
        name="magnet-microdrop-plugin", version="1.2.0", channel=PLUGIN_CHANNEL_URL
    )
    provider = external_plugins.ExternalPluginsProvider()

    assert (
        provider.reinstall_arguments(plugin)
        == calls[:2]
        == [
            ["workspace", "channel", "add", PLUGIN_CHANNEL_URL],
            ["add", "magnet-microdrop-plugin==1.2.0"],
        ]
    )
    assert provider.reinstall_arguments(
        ExternalPlugin(name="heater-microdrop-plugin", channel=PLUGIN_CHANNEL_URL)
    )[1] == ["add", "heater-microdrop-plugin"]


def test_installed_external_plugins_carry_their_source_channel(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        LAUNCHER_MANIFEST.replace(
            "[tool.pixi.feature", 'lab-plugin = "*"\n\n[tool.pixi.feature'
        )
    )
    _installed_plugins(
        monkeypatch,
        "heater-microdrop-plugin",
        "lab-plugin",
        sources={"lab-plugin": LAB},
    )

    plugins = external_plugins.installed_external_plugins(tmp_path)

    assert [(p.name, p.channel, p.from_added_channel) for p in plugins] == [
        ("heater-microdrop-plugin", PLUGIN_CHANNEL_URL, False),
        ("lab-plugin", LAB, True),
    ]


def test_reinstall_arguments_register_the_plugin_channel():
    provider = external_plugins.ExternalPluginsProvider()

    assert provider.reinstall_arguments(
        ExternalPlugin(name="lab-plugin", channel=LAB)
    ) == [
        ["workspace", "channel", "add", LAB],
        ["add", f"{LAB}::lab-plugin"],
    ]
