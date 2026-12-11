# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for per-channel available versions in ManagePluginsModel."""

# Standard library imports.
import logging

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import manage_model, package_installer
from plugin_management.consts import PLUGIN_CHANNEL_URL
from plugin_management.group_manager import PluginGroupManager
from plugin_management.manage_model import ManagePluginsModel

LAB = "https://prefix.dev/lab"


@pytest.fixture(autouse=True)
def _clear_channel_cache(monkeypatch):
    monkeypatch.setattr(manage_model, "_installed_channels_cache", None)


class _FakeManager(PluginGroupManager):
    def installed_plugins(self):
        return [
            ("heater", "Heater", "heater-microdrop-plugin", ["heater"]),
            ("lab", "Lab", "lab-plugin", ["lab"]),
        ]


def test_open_and_refresh_never_call_pixi_list_on_gui_thread(monkeypatch):
    calls = []
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: calls.append(cwd) or {},
    )
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    monkeypatch.setattr(package_installer, "read_cached_index", lambda url: [])
    monkeypatch.setattr(package_installer, "documentation_url", lambda name: "")

    model = ManagePluginsModel(manager=_FakeManager())
    _ = model.installed_rows
    model.refresh_installed()

    assert calls == []


def test_installed_rows_offer_only_versions_from_each_plugins_own_channel(monkeypatch):
    caches = {
        PLUGIN_CHANNEL_URL: [
            {"name": "heater-microdrop-plugin", "version": "1.0.0"},
            {"name": "heater-microdrop-plugin", "version": "1.2.0"},
            {"name": "lab-plugin", "version": "9.9.9"},
        ],
        LAB: [
            {"name": "heater-microdrop-plugin", "version": "8.8.8"},
            {"name": "lab-plugin", "version": "0.1.0"},
            {"name": "lab-plugin", "version": "0.2.0"},
        ],
    }

    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {"heater-microdrop-plugin": "1.0.0", "lab-plugin": "0.1.0"},
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: {
            "heater-microdrop-plugin": PLUGIN_CHANNEL_URL,
            "lab-plugin": LAB,
        },
    )
    monkeypatch.setattr(
        package_installer, "read_cached_index", lambda url: caches.get(url, [])
    )
    monkeypatch.setattr(package_installer, "documentation_url", lambda name: "")

    model = ManagePluginsModel(manager=_FakeManager())
    model.apply_installed_channels(model.fetch_installed_channels())
    by_name = {row.dist_name: row for row in model.installed_rows}

    assert by_name["heater-microdrop-plugin"].available_versions == ["1.2.0", "1.0.0"]
    assert by_name["lab-plugin"].available_versions == ["0.2.0", "0.1.0"]

    # A second dialog in the same session reuses the cached channel map.
    second = ManagePluginsModel(manager=_FakeManager())
    second_by_name = {row.dist_name: row for row in second.installed_rows}
    assert second_by_name["lab-plugin"].channel_url == LAB


def test_fetch_installed_channels_failure_warns_without_assuming_public(
    monkeypatch, caplog
):
    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {"lab-plugin": "0.1.0"},
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: (_ for _ in ()).throw(
            package_installer.InstallError("pixi failed")
        ),
    )
    monkeypatch.setattr(package_installer, "read_cached_index", lambda url: [])
    monkeypatch.setattr(package_installer, "documentation_url", lambda name: "")

    model = ManagePluginsModel(manager=_FakeManager())

    with caplog.at_level(logging.WARNING):
        result = model.fetch_installed_channels()

    assert result is None
    assert "could not read installed package channels" in caplog.text

    model.apply_installed_channels(result)
    by_name = {row.dist_name: row for row in model.installed_rows}
    assert by_name["lab-plugin"].channel_url == ""


def test_refresh_versions_applies_each_channel_to_its_own_plugins(monkeypatch):
    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {"heater-microdrop-plugin": "1.0.0", "lab-plugin": "0.1.0"},
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: {
            "heater-microdrop-plugin": PLUGIN_CHANNEL_URL,
            "lab-plugin": LAB,
        },
    )
    monkeypatch.setattr(package_installer, "read_cached_index", lambda url: [])
    monkeypatch.setattr(package_installer, "documentation_url", lambda name: "")
    monkeypatch.setattr(
        package_installer, "known_channel_urls", lambda: [PLUGIN_CHANNEL_URL, LAB]
    )

    fresh = {
        PLUGIN_CHANNEL_URL: [
            {"name": "heater-microdrop-plugin", "version": "1.3.0"},
            {"name": "lab-plugin", "version": "9.9.9"},
        ],
        LAB: [
            {"name": "heater-microdrop-plugin", "version": "8.8.8"},
            {"name": "lab-plugin", "version": "0.3.0"},
        ],
    }
    monkeypatch.setattr(package_installer, "search_channel", lambda url: fresh[url])

    model = ManagePluginsModel(manager=_FakeManager())
    model.apply_installed_channels(model.fetch_installed_channels())
    data = model.do_search_channel()
    model.apply_channel_data(data)

    by_name = {row.dist_name: row for row in model.installed_rows}
    assert by_name["heater-microdrop-plugin"].available_versions == ["1.3.0", "1.0.0"]
    assert by_name["lab-plugin"].available_versions == ["0.3.0", "0.1.0"]


def test_do_upgrade_and_do_install_version_forward_channel_url(monkeypatch):
    calls = []
    monkeypatch.setattr(
        package_installer,
        "reinstall_from_channel",
        lambda name, channel_url=None, *, version=None: calls.append(
            ("reinstall", name, channel_url, version)
        ),
    )
    monkeypatch.setattr(
        package_installer,
        "upgrade_package",
        lambda name, channel_url=None: calls.append(("upgrade", name, channel_url)),
    )
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})
    monkeypatch.setattr(
        package_installer, "installed_package_channels", lambda cwd=None: {}
    )
    monkeypatch.setattr(package_installer, "read_cached_index", lambda url: [])
    monkeypatch.setattr(package_installer, "documentation_url", lambda name: "")

    model = ManagePluginsModel(manager=_FakeManager())
    model.do_install_version("lab-plugin", "0.2.0", channel_url=LAB)
    model.do_upgrade("lab-plugin", channel_url=LAB)

    assert calls == [
        ("reinstall", "lab-plugin", LAB, "0.2.0"),
        ("upgrade", "lab-plugin", LAB),
    ]


def test_available_versions_normalizes_dist_and_conda_names(monkeypatch):
    class _UnderscoreManager(PluginGroupManager):
        def installed_plugins(self):
            return [("lab", "Lab", "lab_plugin", ["lab"])]

    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"lab_plugin": "0.1.0"}
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: {"lab-plugin": LAB},
    )
    monkeypatch.setattr(
        package_installer,
        "read_cached_index",
        lambda url: (
            [
                {"name": "lab-plugin", "version": "0.1.0"},
                {"name": "lab-plugin", "version": "0.2.0"},
            ]
            if url == LAB
            else []
        ),
    )
    monkeypatch.setattr(package_installer, "documentation_url", lambda name: "")

    model = ManagePluginsModel(manager=_UnderscoreManager())
    model.apply_installed_channels(model.fetch_installed_channels())

    assert len(model.installed_rows) == 1
    assert model.installed_rows[0].available_versions == ["0.2.0", "0.1.0"]


def test_apply_channel_data_falls_back_to_public_when_channel_unknown(monkeypatch):
    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {"heater-microdrop-plugin": "1.0.0", "lab-plugin": "0.1.0"},
    )
    monkeypatch.setattr(package_installer, "read_cached_index", lambda url: [])
    monkeypatch.setattr(package_installer, "documentation_url", lambda name: "")

    model = ManagePluginsModel(manager=_FakeManager())
    assert all(row.channel_url == "" for row in model.installed_rows)

    model.apply_channel_data(
        {
            PLUGIN_CHANNEL_URL: [
                {"name": "heater-microdrop-plugin", "version": "1.3.0"},
            ]
        }
    )
    by_name = {row.dist_name: row for row in model.installed_rows}

    assert by_name["heater-microdrop-plugin"].available_versions == ["1.3.0", "1.0.0"]
    assert by_name["lab-plugin"].available_versions == ["0.1.0"]
