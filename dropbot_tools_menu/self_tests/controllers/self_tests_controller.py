# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The DropBot hub panel's controller: the shared run, pre-flight and report
actions, plus disabling the shorted channels."""

# Enthought library imports.
from traits.api import observe

# Microdrop package imports.
from electrode_controller.consts import electrode_disable_request_publisher
from self_test_hub.controllers.hub_controller import BaseSelfTestHubController


class DropbotSelfTestHubController(BaseSelfTestHubController):
    """The hub controller with the DropBot's own button."""

    def _panel_view_default(self):
        # Imported here: the plugin makes the controller in its start(),
        # before the GUI needs the panel's editors.
        from ..views.self_tests_view import self_tests_view

        return self_tests_view

    @observe("model:disable_shorts_button")
    def _disable_shorts(self, event):
        """Ask the DropBot to disable the shorted channels: they become its
        disabled channels, in place of earlier ones. The backend reports the
        change to the device viewer once the DropBot has taken it."""
        electrode_disable_request_publisher.publish(
            disabled_channels=set(self.model.shorted_channels)
        )
