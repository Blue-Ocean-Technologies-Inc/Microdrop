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

# Standard library imports.
import types

# Enthought library imports.
from traits.api import Callable, Str

# Microdrop package imports.
from examples.plugin_consts import (
    PluginAccessControllerPlugin,
    PluginManagementPlugin,
    with_plugin_access_controller,
)

# Microdrop utils imports.
from microdrop_utils import plugin_access_fallback
from microdrop_utils.deferred_plugins import DeferredPlugin
from microdrop_utils.plugin_access_fallback import FallbackActivationGate


def test_with_plugin_access_controller_composition_and_dedup():
    result = with_plugin_access_controller([PluginManagementPlugin])

    assert result == [PluginAccessControllerPlugin, PluginManagementPlugin]
    assert with_plugin_access_controller(result) == result
    assert with_plugin_access_controller([]) == []


def _unreadable_ownership():
    raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")


class _UnreadableOwnershipGate(FallbackActivationGate):
    environment_id = Str("env-test")
    ownership_provider = Callable(_unreadable_ownership)
    package_channels_provider = Callable(lambda names=None: {})
    package_dependencies_provider = Callable(lambda names=None: {})


def test_startup_gate_falls_back_and_blocks_external_specs(monkeypatch):
    from examples import run_device_viewer_pluggable as runner

    def broken_gate(**_traits):
        raise TypeError("malformed state")

    monkeypatch.setattr(plugin_access_fallback, "ActivationGate", broken_gate)
    monkeypatch.setattr(
        plugin_access_fallback, "FallbackActivationGate", _UnreadableOwnershipGate
    )
    private = DeferredPlugin(spec="priv_pkg.plugin:PrivPlugin")
    builtin = DeferredPlugin(spec="device_viewer.plugin:DeviceViewerPlugin")

    gate, plugins = runner._gate_startup_plugins([private, builtin])

    assert isinstance(gate, FallbackActivationGate)
    assert plugins == [builtin]


def test_plugin_management_builds_a_guarded_gate(monkeypatch):
    def broken_gate(**_traits):
        raise TypeError("malformed state")

    monkeypatch.setattr(plugin_access_fallback, "ActivationGate", broken_gate)
    monkeypatch.setattr(
        plugin_access_fallback, "FallbackActivationGate", _UnreadableOwnershipGate
    )
    plugin_manager = types.SimpleNamespace(access_gate=None)
    plugin = types.SimpleNamespace(
        _access_gate=None,
        application=types.SimpleNamespace(plugin_manager=plugin_manager),
    )

    gate = PluginManagementPlugin._get_access_gate(plugin)

    assert isinstance(gate, FallbackActivationGate)
    assert plugin_manager.access_gate is gate
