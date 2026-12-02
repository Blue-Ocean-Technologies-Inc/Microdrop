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
its own channel, and the STATUS_UPDATED / TEMP_UPDATED streams land on the
matching heater without publishing anything back. publish_message is
patched; no Redis."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    AUX_HEATER_CHANNEL,
    MAIN_HEATER_CHANNEL,
    TEMP_CONTROL,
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


def test_toggling_enabled_publishes_temp_control(wired):
    model, _controller, sent = wired

    model.main.enabled = True
    model.aux.enabled = True
    model.main.enabled = False

    assert [(topic, json.loads(message)) for topic, message in sent] == [
        (TEMP_CONTROL, {"channel": MAIN_HEATER_CHANNEL, "on": True}),
        (TEMP_CONTROL, {"channel": AUX_HEATER_CHANNEL, "on": True}),
        (TEMP_CONTROL, {"channel": MAIN_HEATER_CHANNEL, "on": False}),
    ]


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

    assert model.aux.reading_display == "41.3 °C"
    assert model.aux.power_display == "PWM 12%"
    assert model.main.reading_display == "-"
    assert model.main.power_display == "PWM -"


def test_status_updated_feeds_readings_power_and_on_state_without_publishing(wired):
    model, _controller, sent = wired
    handler = heater_message_handler.PortableDropbotHeaterMessageHandler(
        model=model, name="test_listener"
    )

    handler._on_status_updated_triggered(
        json.dumps(
            {
                "cur_temp": 37.24,
                "target_temp": 37.0,
                "out_power": 62,
                "cur_temp1": 24.8,
                "target_temp1": 55.0,
                "out_power1": 0,
                "temp_onoff": 0b01,
            }
        )
    )

    assert model.main.reading_display == "37.2 °C"
    assert model.main.power_display == "PWM 62%"
    assert model.main.enabled
    assert model.aux.reading_display == "24.8 °C"
    assert model.aux.power_display == "PWM 0%"
    assert not model.aux.enabled
    assert model.aux.temp_target_c == 55.0
    assert sent == []


def test_status_updated_without_aux_fields_keeps_aux_unknown(wired):
    model, _controller, sent = wired
    handler = heater_message_handler.PortableDropbotHeaterMessageHandler(
        model=model, name="test_listener"
    )

    handler._on_status_updated_triggered(
        json.dumps({"cur_temp": 30.0, "target_temp": 37.0, "out_power": 5})
    )

    assert model.main.reading_display == "30.0 °C"
    assert model.aux.reading_display == "-"
    assert model.aux.power_display == "PWM -"
    assert sent == []


def test_a_stale_status_does_not_undo_a_request_in_flight(wired):
    model, _controller, sent = wired
    handler = heater_message_handler.PortableDropbotHeaterMessageHandler(
        model=model, name="test_listener"
    )
    status = json.dumps({"target_temp": 37.0, "temp_onoff": 0})

    handler._on_status_updated_triggered(status)

    # The user starts Main and asks for 55 °C; the board's next report
    # still says 37 °C and off.
    model.main.enabled = True
    model.main.request_target(55.0)
    handler._on_status_updated_triggered(status)

    assert model.main.enabled
    assert model.main.temp_target_c == 55.0
    assert len(sent) == 2


def test_active_preset_follows_the_target_within_a_tolerance():
    model = PortableDropbotHeaterModel(temperature_presets=[25.0, 37.0, 55.0, 95.0])

    model.main.temp_target_c = 37.0
    assert model.main.active_preset_c == 37.0

    model.main.temp_target_c = 37.02
    assert model.main.active_preset_c == 37.0

    model.main.temp_target_c = 37.5
    assert model.main.active_preset_c is None

    model.main.temp_target_c = 95.0
    assert model.main.active_preset_c == 95.0


def test_disconnect_resets_enabled_without_publishing(wired):
    model, _controller, sent = wired
    model.connected = True
    model.main.enabled = True
    sent.clear()

    model.connected = False

    assert not model.main.enabled
    assert not model.aux.enabled
    assert model.main.reading_display == "-"
    assert sent == []
