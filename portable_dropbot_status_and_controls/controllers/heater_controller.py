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
from pyface.qt import QtCore, QtWidgets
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

_CENTRE_TOP = QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignTop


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
        self._centre_section_columns(info.ui.control)

        return super().init(info)

    def _centre_section_columns(self, top_control):
        """Give the Main and Aux section boxes one shared width and centre
        the pair, instead of letting them stretch to the pane edges."""
        for layout in top_control.findChildren(QtWidgets.QBoxLayout):
            boxes = [
                item.widget()
                for item in map(layout.itemAt, range(layout.count()))
                if isinstance(item.widget(), QtWidgets.QGroupBox)
            ]

            if len(boxes) < 2:
                continue

            width = max(box.sizeHint().width() for box in boxes)

            for box in boxes:
                box.setFixedWidth(width)

            layout.setAlignment(_CENTRE_TOP)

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
