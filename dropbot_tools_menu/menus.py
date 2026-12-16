# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Enthought library imports.
from envisage.api import Plugin
from pyface.action.api import Action
from pyface.tasks.action.api import SMenu
from traits.api import Instance

# Microdrop package imports.
from dropbot_controller.consts import REBOOT, START_DEVICE_MONITORING
from microdrop_application.dialogs.pyface_wrapper import OK, warning

# Microdrop utils imports.
from microdrop_utils.dramatiq_traits_helpers import DramatiqMessagePublishAction

# Local imports.
from .consts import PKG

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class SelfTestsAction(Action):
    """Open the self-test window, non-modal, with or without a DropBot
    connected; a second click brings the open window to the front."""

    id = f"{PKG}.self_tests"
    name = "Self &Tests..."
    tooltip = "Run the DropBot® self-tests and save their report"

    #: The plugin whose controller opens the window (made in its start()).
    plugin = Instance(Plugin)

    def perform(self, event):
        task = getattr(event, "task", None)

        self.plugin.open_self_tests(task.window if task is not None else None)


class DropbotRebootAction(DramatiqMessagePublishAction):
    name = "&Reboot Dropbot"
    topic = REBOOT

    def pre_perform(self):
        logger.info("Request user confirmation to reboot Dropbot")

        user_choice = warning(
            None,
            "Rebooting the <b>DropBot</b> will <b>Disconnect</b> the "
            "microcontroller and the DropBot may become <b>Unresponsive</b>. "
            "Do you still want to proceed?",
            title="Dropbot Reboot Warning",
        )

        return user_choice == OK


def dropbot_tools_menu_factory(plugin=None):
    """The Tools > Dropbot menu: the self-test window, a new search for the
    DropBot, and a reboot."""
    dropbot_search = DramatiqMessagePublishAction(
        name="&Search for DropBot Connection", topic=START_DEVICE_MONITORING
    )

    return SMenu(
        items=[SelfTestsAction(plugin=plugin), dropbot_search, DropbotRebootAction()],
        id="dropbot_tools",
        name="Drop&Bot®",
    )
