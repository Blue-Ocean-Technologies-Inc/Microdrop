# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Each heater's controls publish the heater request topics tagged with
its own channel, and readings land on the matching heater.
publish_message is patched; no Redis."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    AUX_HEATER_CHANNEL,
    MAIN_HEATER_CHANNEL,
    TEMP_CONTROL,
    TEMP_READ_INFO,
    TEMP_SET_TARGET,
)
from portable_dropbot_status_and_controls.controllers import heater_controller
from portable_dropbot_status_and_controls.message_handlers import (
    heater_message_handler,
)
from portable_dropbot_status_and_controls.models.heater_model import (
    PortableDropbotHeaterModel,
)


@pytest.fixture
def wired(monkeypatch):
    sent = []
    monkeypatch.setattr(
        heater_controller,
        "publish_message",
        lambda topic, message: sent.append((topic, message)),
    )
    model = PortableDropbotHeaterModel(temperature_presets=[37.0, 55.5])
    # Held: the model's observers only weakly reference their controller.
    controller = heater_controller.HeaterController(model)

    return model, controller, sent


def test_heaters_are_the_main_and_aux_channels(wired):
    model, _controller, _sent = wired

    assert (model.main.channel, model.aux.channel) == (
        MAIN_HEATER_CHANNEL,
        AUX_HEATER_CHANNEL,
    )
    assert model.main.temperature_presets == [37.0, 55.5]
    assert model.aux.temperature_presets == [37.0, 55.5]


def test_temperature_preset_publishes_the_manual_target(wired):
    model, _controller, sent = wired

    model.aux.temp_target_c = 55.5
    model.aux.set_target_button = True

    # What the preset button does: set the target, then fire Set Target.
    model.aux.temp_target_c = model.aux.temperature_presets[1]
    model.aux.set_target_button = True

    manual = (TEMP_SET_TARGET, {"channel": AUX_HEATER_CHANNEL, "target_c": 55.5})

    assert [(topic, json.loads(message)) for topic, message in sent] == [
        manual,
        manual,
    ]


def test_schematic_toggling_enabled_publishes_temp_control(wired):
    model, _controller, sent = wired

    model.main.enabled = True
    model.aux.enabled = True
    model.main.enabled = False

    assert [(topic, json.loads(message)) for topic, message in sent] == [
        (TEMP_CONTROL, {"channel": MAIN_HEATER_CHANNEL, "on": True}),
        (TEMP_CONTROL, {"channel": AUX_HEATER_CHANNEL, "on": True}),
        (TEMP_CONTROL, {"channel": MAIN_HEATER_CHANNEL, "on": False}),
    ]


def test_read_button_publishes_its_own_channel(wired):
    model, _controller, sent = wired

    model.aux.read_info_button = True

    assert sent == [(TEMP_READ_INFO, str(AUX_HEATER_CHANNEL))]


def test_temp_updated_reading_lands_on_the_matching_heater():
    model = PortableDropbotHeaterModel()
    handler = heater_message_handler.PortableDropbotHeaterMessageHandler(
        model=model, name="test_listener"
    )

    handler._on_temp_updated_triggered(
        json.dumps(
            {
                "channel": AUX_HEATER_CHANNEL,
                "current_c": 41.256,
                "target_c": 45.0,
                "output_pct": 12.34,
            }
        )
    )

    assert model.aux.temp_info_display == "41.26 °C (target 45.00 °C, output 12.3 %)"
    assert model.main.temp_info_display == "-"


def test_disconnect_resets_enabled_without_publishing(wired):
    model, _controller, sent = wired
    model.connected = True
    model.main.enabled = True
    sent.clear()

    model.connected = False

    assert not model.main.enabled
    assert not model.aux.enabled
    assert sent == []
