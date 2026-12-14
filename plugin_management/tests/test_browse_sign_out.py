# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the sign-out warning when private plugins are installed."""

# Microdrop package imports.
from plugin_management import browse_controller, package_installer
from plugin_management.consts import PLUGIN_CHANNEL_URL


def test_installed_plugins_on_host_filters_to_non_public_plugins(monkeypatch):
    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {
            "lab_plugin": "1.0.0",
            "research-plugin": "2.0.0",
            "public-plugin": "1.0.0",
            "other-host-plugin": "1.0.0",
        },
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: {
            "lab-plugin": "https://prefix.dev/vigne-hub/lab",
            "research-plugin": "https://prefix.dev/vigne-hub/Research",
            "public-plugin": PLUGIN_CHANNEL_URL,
            "other-host-plugin": "https://conda.example.org/team",
            "numpy": "https://prefix.dev/vigne-hub/lab",
        },
    )

    assert browse_controller._installed_plugins_on_host("prefix.dev") == [
        "lab_plugin",
        "research-plugin",
    ]


def test_sign_out_message_without_plugins_keeps_base_wording():
    message = browse_controller._sign_out_message("prefix.dev", [])

    assert message == (
        "Sign this computer out of <b>prefix.dev</b>? This signs out of "
        "every channel on prefix.dev, not only this one."
    )


def test_sign_out_message_names_up_to_five_plugins_then_summarizes():
    message = browse_controller._sign_out_message("prefix.dev", ["p1", "p2"])

    assert "<b>p1, p2</b>" in message
    assert "cannot be updated or removed" in message
    assert "other plugin changes may fail" in message
    assert "more" not in message

    seven = [f"p{i}" for i in range(1, 8)]
    truncated = browse_controller._sign_out_message("prefix.dev", seven)

    assert "<b>p1, p2, p3, p4, p5, and 2 more</b>" in truncated
    assert "p6" not in truncated
