# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import json

# Enthought library imports.
from pyface.qt import QtWidgets
from traits.api import observe
from traitsui.api import Controller

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    TEMP_CONTROL,
    TEMP_READ_INFO,
    TEMP_SET_TARGET,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.traitsui_qt_helpers import stretch_group_layouts_horizontally

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

HEATER_PANE_SPACING_PX = 3
#: Left, top, right, bottom inside each Main / Aux section box.
HEATER_SECTION_MARGINS_PX = (4, 2, 4, 2)


class HeaterController(Controller):
    """Each heater's toggle and buttons -> heater request topics, tagged
    with that heater's board channel."""

    def init(self, info):
        # TraitsUI's group margins and spacing are generous for a pane
        # this small; the section boxes also stretch to the pane width.
        for layout in info.ui.control.findChildren(QtWidgets.QLayout):
            layout.setSpacing(HEATER_PANE_SPACING_PX)

            if isinstance(layout.parentWidget(), QtWidgets.QGroupBox):
                layout.setContentsMargins(*HEATER_SECTION_MARGINS_PX)

        stretch_group_layouts_horizontally(info.ui.control)

        return super().init(info)

    @observe("model:[main,aux]:set_target_button")
    def _set_target(self, event):
        publish_message(
            topic=TEMP_SET_TARGET,
            message=json.dumps(
                {
                    "channel": event.object.channel,
                    "target_c": float(event.object.temp_target_c),
                }
            ),
        )

    @observe("model:[main,aux]:enabled")
    def _on_enabled_changed(self, event):
        if event.object.resetting:
            return

        publish_message(
            topic=TEMP_CONTROL,
            message=json.dumps({"channel": event.object.channel, "on": event.new}),
        )
        logger.info(
            f"Temp control ch{event.object.channel} ({event.object.name}) --> "
            f"{'on' if event.new else 'off'}"
        )

    @observe("model:[main,aux]:read_info_button")
    def _read_info(self, event):
        publish_message(topic=TEMP_READ_INFO, message=str(event.object.channel))
