# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Board alarms in the status pane: a raised code joins the active alarms,
while a clear (active 0) retires it instead of logging a new alarm. Plus the
firmware and STATUS display formatting. Hardware-free, no Redis."""

# Third-party imports.
import pytest

# Microdrop package imports.
from portable_dropbot_controller.consts import AlarmRaised, FirmwareVersionsUpdated
from portable_dropbot_status_and_controls.consts import FAN_DUTY_BITS
from portable_dropbot_status_and_controls.message_handlers import (
    message_handler as mod,
)
from portable_dropbot_status_and_controls.models.model import (
    PortableDropbotStatusAndControlsModel,
)


@pytest.fixture
def handler(request):
    h = mod.PortableDropbotStatusAndControlsMessageHandler(
        model=PortableDropbotStatusAndControlsModel(), name=f"test_{request.node.name}"
    )
    yield h
    h.teardown()


def _frame(code, active):
    """One REPORT_ALARM frame as the backend publishes it."""
    text = f"[{code}] Temperature sensor fault"

    return AlarmRaised(
        command="4722",
        alarms=[text],
        reports=[
            {
                "text": text,
                "code": code,
                "title": "Temperature sensor fault",
                "active": active,
                "level": 2,
            }
        ],
    ).model_dump_json()


def test_a_raise_adds_the_code_and_logs_it(handler):
    handler._on_alarm_triggered(_frame("05003", 1))

    assert list(handler.model.active_alarms) == ["05003"]
    assert "[05003]" in handler.model.last_alarm
    assert handler.model.alarm_log.count("[05003]") == 1


def test_a_clear_retires_the_code_instead_of_raising_it_again(handler):
    handler._on_alarm_triggered(_frame("05003", 1))
    raised = handler.model.last_alarm

    handler._on_alarm_triggered(_frame("05003", 0))

    assert handler.model.active_alarms == {}
    assert handler.model.active_alarms_display == "None"
    assert handler.model.last_alarm == raised
    assert (
        handler.model.alarm_log.splitlines()[0]
        .split(" ", 1)[1]
        .startswith("Cleared: [05003]")
    )


def test_legacy_payload_without_reports_still_logs(handler):
    handler._on_alarm_triggered('{"command": "4722", "alarms": ["[01006] HV off"]}')

    assert handler.model.last_alarm == "[01006] HV off"
    assert handler.model.active_alarms == {}


def test_firmware_versions_show_in_board_status(handler):
    handler._on_firmware_versions_updated_triggered(
        FirmwareVersionsUpdated(
            mcu="DroSIG_1.0.1.32", motor="DroDri_1.0.0.27"
        ).model_dump_json()
    )

    assert (
        handler.model.firmware_display == "MCU DroSIG_1.0.1.32, Motor DroDri_1.0.0.27"
    )
    assert handler.model.alarm_log == "-"


@pytest.mark.parametrize(
    ("value", "expected"), [(655.35, "n/a"), (31.5, "31.5 °C"), (0.0, "0.0 °C")]
)
def test_dead_humidity_sensor_reads_n_a(value, expected):
    assert mod.format_environment_reading(value, "°C") == expected


@pytest.mark.parametrize(
    ("fan_duty", "expected"),
    [(0, "Off"), (1, "Fan 1 on"), (2, "Fan 2 on"), (3, "Fan 1, Fan 2 on")],
)
def test_fan_duty_is_a_bitmask(fan_duty, expected):
    assert mod.summarize_switched_on(fan_duty, FAN_DUTY_BITS) == expected


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({}, ("n/a", "n/a")),
        ({"hv_setpoint": 0.0, "faults": []}, ("not set", "none")),
        (
            {"hv_setpoint": 120.0, "faults": ["output-current-exceeded"]},
            ("120.00 V", "output-current-exceeded"),
        ),
    ],
)
def test_status_tail_reads_like_the_vendor_ui(data, expected):
    assert mod.summarize_status_tail(data) == expected


def test_status_update_drops_the_dead_pmt_key_and_shows_the_halt(handler):
    handler._on_status_updated_triggered('{"halted": true, "fan_duty": 1}')

    assert handler.model.halted is True
    assert handler.model.fan_duty_display == "Fan 1 on"
    assert not hasattr(handler.model, "pmt_display")


def _heater_row(readout):
    return (
        readout.now_display,
        readout.set_display,
        readout.power_display,
        readout.state_display,
    )


def test_both_heater_rows_show_from_the_status_payload(handler):
    handler._on_status_updated_triggered(
        '{"cur_temp": 44.3, "target_temp": 37.0, "out_power": 0,'
        ' "cur_temp1": 55.1, "target_temp1": 55.0, "out_power1": 28,'
        ' "temp_onoff": 3}'
    )

    assert _heater_row(handler.model.main_heater) == ("44.3 °C", "37.0 °C", "0 %", "On")
    assert _heater_row(handler.model.aux_heater) == ("55.1 °C", "55.0 °C", "28 %", "On")


def test_aux_row_reads_dashes_on_firmware_without_it(handler):
    handler._on_status_updated_triggered(
        '{"cur_temp": 25.0, "target_temp": 37.0, "out_power": 12.5, "temp_onoff": 1}'
    )

    assert _heater_row(handler.model.main_heater) == (
        "25.0 °C",
        "37.0 °C",
        "12.5 %",
        "On",
    )
    assert _heater_row(handler.model.aux_heater) == ("-", "-", "-", "Off")


@pytest.mark.parametrize(
    ("temp_onoff", "main_state", "aux_state"),
    [(0, "Off", "Off"), (1, "On", "Off"), (2, "Off", "On"), (3, "On", "On")],
)
def test_heater_state_follows_the_temp_onoff_bitmask(
    handler, temp_onoff, main_state, aux_state
):
    handler._on_status_updated_triggered(f'{{"temp_onoff": {temp_onoff}}}')

    assert handler.model.main_heater.state_display == main_state
    assert handler.model.aux_heater.state_display == aux_state


def test_heater_state_is_a_dash_without_the_bitmask(handler):
    handler._on_status_updated_triggered('{"cur_temp": 25.0}')

    assert handler.model.main_heater.state_display == "-"
    assert handler.model.aux_heater.state_display == "-"


def test_instrument_line_reads_temperature_and_humidity(handler):
    handler._on_status_updated_triggered('{"dev_temp": 26.4, "dev_hum": 38.2}')

    assert handler.model.device_temp_display == "26.4 °C"
    assert handler.model.device_humidity_display == "38 %"
