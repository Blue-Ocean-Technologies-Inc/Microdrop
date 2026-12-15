# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests that the auth mixin's observers are wired on the controller."""

# Microdrop package imports.
from plugin_management import browse_auth_mixin, browse_controller
from plugin_management.browse_channels_model import BrowseChannelsModel
from plugin_management.browse_model import BrowsePluginsModel
from plugin_management.channels import plugin_channels_preferences


def test_sign_out_event_reaches_the_controller_handler(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        browse_auth_mixin.GUI,
        "invoke_later",
        lambda func, *args: calls.append((func.__name__, args)),
    )
    model = BrowseChannelsModel(
        preferences=plugin_channels_preferences(tmp_path / "plugin_channels.ini")
    )
    tab = BrowsePluginsModel()
    model.tabs.append(tab)
    controller = browse_controller.BrowseChannelsController(model=model)

    tab.sign_out = True

    assert controller.model is model
    assert calls == [("_sign_out", (tab,))]
