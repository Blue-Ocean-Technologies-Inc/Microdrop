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
from ..models.heater_model import PortableDropbotHeaterModel


class PortableDropbotHeaterMessageHandler(BaseMessageHandler):
    """Connection greying (inherited) and the TEMP_UPDATED stream's
    readings, routed to the Main or Aux heater by channel."""

    model = Instance(PortableDropbotHeaterModel)

    def _on_temp_updated_triggered(self, body):
        data = json.loads(str(body))

        if "current_c" not in data:
            return

        heater = self.model.heater_for_channel(data.get("channel"))

        if heater is None:
            return

        heater.temp_info_display = (
            f"{data['current_c']:.2f} °C "
            f"(target {data['target_c']:.2f} °C, "
            f"output {data['output_pct']:.1f} %)"
        )
