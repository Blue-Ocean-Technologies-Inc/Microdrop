# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The mock pane's readings follow the mock's capacitance messages."""

# Standard library imports.
import json
from types import SimpleNamespace

# Microdrop package imports.
from mock_dropbot_status.message_handler import MockDropbotMessageHandler
from mock_dropbot_status.model import MockDropbotStatusModel


def test_a_reading_shows_the_frequency():
    model = MockDropbotStatusModel(realtime_mode=True)
    body = json.dumps(
        {"capacitance": "5 pF", "voltage": "100 V", "frequency": "10000 Hz"}
    )

    MockDropbotMessageHandler._on_capacitance_updated_triggered(
        SimpleNamespace(model=model), body
    )

    assert model.frequency_display_text == "10000 Hz"
    assert model.voltage_display == "100 V"
