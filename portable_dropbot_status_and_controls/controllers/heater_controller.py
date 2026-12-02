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
from traits.api import observe
from traitsui.api import Controller

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    TEMP_CONTROL,
    TEMP_SET_TARGET,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class HeaterController(Controller):
    """Each heater's card (target field, presets, flame tab to toggle) -> heater
    request topics, tagged with that heater's board channel."""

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
