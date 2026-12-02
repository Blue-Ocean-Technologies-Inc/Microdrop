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
from traits.api import Instance

# Microdrop package imports.
from template_status_and_controls.base_message_handler import (
    BaseMessageHandler,
)

# Local imports.
from ..consts import HEATER_STATUS_FIELDS
from ..models.heater_model import PortableDropbotHeaterModel


class PortableDropbotHeaterMessageHandler(BaseMessageHandler):
    """Connection greying (inherited) and the heaters' readings: the
    STATUS_UPDATED stream carries each heater's reading, target, output
    power and on/off bit; TEMP_UPDATED readings, routed by channel, are the
    fallback source."""

    model = Instance(PortableDropbotHeaterModel)

    def _on_status_updated_triggered(self, body):
        data = json.loads(str(body))
        heater_on = data.get("temp_onoff")

        for channel, (current, target, power, on_bit) in HEATER_STATUS_FIELDS.items():
            self.model.heater_for_channel(channel).apply_board_report(
                current_c=data.get(current),
                target_c=data.get(target),
                output_pct=data.get(power),
                on=None if heater_on is None else heater_on & on_bit,
            )

    def _on_temp_updated_triggered(self, body):
        data = json.loads(str(body))

        if "current_c" not in data:
            return

        heater = self.model.heater_for_channel(data.get("channel"))

        if heater is None:
            return

        heater.apply_board_report(
            current_c=data["current_c"], output_pct=data.get("output_pct")
        )
