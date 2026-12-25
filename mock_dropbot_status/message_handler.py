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
from dropbot_controller.models.shorts import ShortsDetectedSignal
from template_status_and_controls.base_message_handler import BaseMessageHandler

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage
from microdrop_utils.decorators import timestamped_value

# Local imports.
from .model import MockDropbotStatusModel

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class MockDropbotMessageHandler(BaseMessageHandler):
    """Dramatiq message handler for the MockDropBot status dock pane.

    Inherits connected/disconnected/realtime_mode_updated from BaseMessageHandler.
    Adds handlers for capacitance, chip insertion, halted, and mock-specific signals.
    """

    model = Instance(MockDropbotStatusModel)
    chip_inserted_message = Instance(TimestampedMessage)

    def _chip_inserted_message_default(self):
        return TimestampedMessage("", 0)

    @timestamped_value("chip_inserted_message")
    def _on_chip_inserted_triggered(self, body):
        inserted = body == "True"
        logger.debug(f"Mock status: Chip inserted -> {inserted}")
        self.model.chip_inserted = inserted

    def _on_capacitance_updated_triggered(self, body):
        if not self.model.realtime_mode:
            return
        data = json.loads(body)
        self.model.capacitance_display = data.get("capacitance", "-")
        self.model.voltage_display = data.get("voltage", "-")
        self.model.frequency_display_text = data.get("frequency", "-")

    def _on_halted_triggered(self, message_str):
        data = json.loads(message_str)
        if data.get("name") == "output-current-exceeded":
            self.model.halted = True

    def _on_drops_detected_triggered(self, body):
        data = json.loads(body)
        channels = data.get("detected_channels", [])
        logger.info(f"Mock status: Drops detected on channels {channels}")

    def _on_shorts_detected_triggered(self, body):
        shorts = ShortsDetectedSignal.model_validate_json(body).shorted_channels
        logger.info(f"Mock status: Shorts on channels {shorts}")

    # ---- Mock-specific signal handlers (from backend via pub/sub) ----

    def _on_actuated_channels_updated_triggered(self, body):
        channels = json.loads(body)
        if channels:
            self.model.actuated_channels_text = str(channels)
        else:
            self.model.actuated_channels_text = "None"

    def _on_stream_status_updated_triggered(self, body):
        self.model.stream_active = body == "True"
