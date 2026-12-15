# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for plugin_access_controller composition in plugin_consts."""

# Microdrop package imports.
from examples.plugin_consts import (
    PluginAccessControllerPlugin,
    PluginManagementPlugin,
    with_plugin_access_controller,
)


def test_with_plugin_access_controller_composition_and_dedup():
    result = with_plugin_access_controller([PluginManagementPlugin])

    assert result == [PluginAccessControllerPlugin, PluginManagementPlugin]
    assert with_plugin_access_controller(result) == result
    assert with_plugin_access_controller([]) == []


def test_startup_gate_falls_back_when_the_normal_gate_fails(monkeypatch):
    from examples import run_device_viewer_pluggable as runner

    from microdrop_utils import plugin_access, plugin_access_fallback

    class _BrokenGate:
        def __init__(self, **_traits):
            raise TypeError("malformed state")

    class _FakeFallbackGate:
        def filter_startup_plugins(self, plugins):
            return plugins[:1]

    monkeypatch.setattr(plugin_access, "ActivationGate", _BrokenGate)
    monkeypatch.setattr(
        plugin_access_fallback, "FallbackActivationGate", _FakeFallbackGate
    )

    gate, plugins = runner._gate_startup_plugins(["a", "b"])

    assert isinstance(gate, _FakeFallbackGate)
    assert plugins == ["a"]
