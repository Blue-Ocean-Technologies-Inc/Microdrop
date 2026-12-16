# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure unit tests for the startup gate's fallback when the normal one fails."""

# Standard library imports.
import json

# Enthought library imports.
from envisage.api import CorePlugin

# Microdrop utils imports.
from microdrop_utils.deferred_plugins import DeferredPlugin
from microdrop_utils.plugin_access_fallback import FallbackActivationGate
from microdrop_utils.plugin_sources import DEFAULT_PUBLIC_CHANNEL_URL

PRIVATE_URL = "https://prefix.dev/org/private"


def _ownership():
    return (
        {
            "pub_pkg.plugin:PubPlugin": "pub-plugin",
            "priv_pkg.plugin:PrivPlugin": "priv-plugin",
        },
        {"pub_pkg": "pub-plugin", "priv_pkg": "priv-plugin", "dev_pkg": "dev-plugin"},
        {"pub-plugin", "priv-plugin", "dev-plugin"},
    )


def _channels(_names=None):
    return {"pub-plugin": DEFAULT_PUBLIC_CHANNEL_URL, "priv-plugin": PRIVATE_URL}


def _gate(tmp_path, **providers):
    state_path = tmp_path / "plugin_access.json"
    record = {"visibility": "public", "eligibility": "allowed"}
    state = {
        "environments": {"env": {"revision": 1, "channels": {PRIVATE_URL: record}}}
    }
    state_path.write_text(json.dumps(state), encoding="utf-8")
    traits = {
        "environment_id": "env",
        "state_path": state_path,
        "ownership_provider": _ownership,
        "package_channels_provider": _channels,
        "package_dependencies_provider": lambda names=None: {
            name: set() for name in _channels()
        },
    }
    traits.update(providers)

    return FallbackActivationGate(**traits)


def test_fallback_ignores_persisted_state_and_locks_unclassified(tmp_path):
    gate = _gate(tmp_path)

    assert gate.is_spec_authorized("pub_pkg.plugin:PubPlugin")
    assert not gate.is_spec_authorized("priv_pkg.plugin:PrivPlugin")
    assert gate.is_spec_authorized("dev_pkg.plugin:DevPlugin")
    assert gate.is_spec_authorized("device_viewer.plugin:DeviceViewerPlugin")


def test_fallback_blocks_external_specs_when_ownership_is_unreadable(tmp_path):
    def unreadable(*_args):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    gate = _gate(tmp_path, ownership_provider=unreadable)
    private = DeferredPlugin(spec="priv_pkg.plugin:PrivPlugin")
    builtin = DeferredPlugin(spec="device_viewer.plugin:DeviceViewerPlugin")

    assert gate.filter_startup_plugins([private, builtin]) == [builtin]
    assert gate.is_plugin_authorized(CorePlugin)
    assert gate.distribution_status("priv-plugin")["authorized"] is False


def test_unreadable_ownership_allows_only_allow_listed_packages(tmp_path):
    def unreadable(*_args):
        raise OSError("conda-meta unreadable")

    gate = _gate(tmp_path, ownership_provider=unreadable)

    # Named like folders of the source tree, but not application plugins.
    assert not gate.is_spec_authorized("docs.plugin:DocsPlugin")
    assert not gate.is_spec_authorized("tools.plugin:ToolsPlugin")
    assert gate.is_spec_authorized("plugin_management.plugin:PluginManagementPlugin")


def test_fallback_survives_failing_channel_and_dependency_providers(tmp_path):
    def boom(*_args):
        raise RuntimeError("broken")

    gate = _gate(
        tmp_path, package_channels_provider=boom, package_dependencies_provider=boom
    )

    assert gate.is_spec_authorized("device_viewer.plugin:DeviceViewerPlugin")
    assert not gate.is_spec_authorized("priv_pkg.plugin:PrivPlugin")
