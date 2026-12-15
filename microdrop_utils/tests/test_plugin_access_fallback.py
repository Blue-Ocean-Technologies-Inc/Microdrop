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

# Microdrop utils imports.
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
        "package_dependencies_provider": lambda names=None: {},
    }
    traits.update(providers)

    return FallbackActivationGate(**traits)


def test_fallback_ignores_persisted_state_and_locks_unclassified(tmp_path):
    gate = _gate(tmp_path)

    assert gate.is_spec_authorized("pub_pkg.plugin:PubPlugin")
    assert not gate.is_spec_authorized("priv_pkg.plugin:PrivPlugin")
    assert gate.is_spec_authorized("dev_pkg.plugin:DevPlugin")
    assert gate.is_spec_authorized("device_viewer.plugin:DeviceViewerPlugin")


def test_fallback_survives_failing_providers(tmp_path):
    def boom(*_args):
        raise RuntimeError("broken")

    gate = _gate(
        tmp_path,
        ownership_provider=boom,
        package_channels_provider=boom,
        package_dependencies_provider=boom,
    )

    assert gate.is_spec_authorized("device_viewer.plugin:DeviceViewerPlugin")
    assert gate.distribution_status("priv-plugin")["authorized"] is False
