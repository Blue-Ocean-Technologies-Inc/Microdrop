# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Made-up results of a full DropBot self-test run, shaped like those of
``dropbot.hardware_test`` after their trip through JSON. Shared by the tests
and ``examples.demos.self_test_hub_demo``."""

# Standard library imports.
import random

# Microdrop package imports.
from dropbot_controller.consts import SELF_TEST_TITLES
from self_test_hub.consts import SelfTestResult

N_CHANNELS = 120
SHORTED_CHANNELS = [18, 57]

#: A channel that is not shorted, but reads no test-board capacitor.
UNCONNECTED_CHANNEL = 93

#: The tests with a pass limit, both failing on the channels above.
VERDICTS = {"test_shorts": False, "test_channels": False}

DURATIONS_S = {
    "system_info": 0.4,
    "test_system_metrics": 0.1,
    "test_i2c": 0.9,
    "test_voltage": 4.8,
    "test_shorts": 0.3,
    "test_on_board_feedback_calibration": 3.2,
    "test_channels": 9.6,
}


def simulated_results():
    """The result dict of every test, by test name."""
    noise = random.Random(1284)
    target_voltages = [30.0, 57.5, 85.0, 112.5, 140.0]
    nominal_capacitances = [0.0, 10e-12, 100e-12, 470e-12]

    channel_capacitances = [
        [noise.uniform(10.5e-12, 13.5e-12)] for _channel in range(N_CHANNELS)
    ]
    channel_capacitances[UNCONNECTED_CHANNEL] = [1.2e-12]

    # The driver skips a shorted channel, which leaves its zero.
    for channel in SHORTED_CHANNELS:
        channel_capacitances[channel] = [0.0]

    return {
        "system_info": {
            "control board": {
                "uuid": "8d3c2a1e-5b7f-4c1d-9e42-0f6a7b8c9d10",
                "properties": {
                    "package_name": "dropbot",
                    "display_name": "DropBot",
                    "manufacturer": "Sci-Bots Inc.",
                    "software_version": "1.72.0",
                },
                "config": {
                    "C16": 1.5e-7,
                    "R7": 2.0e5,
                    "pot_max": 1.0e5,
                    "min_frequency": 100.0,
                    "max_frequency": 10000.0,
                    "max_voltage": 140.0,
                    "i2c_address": 10,
                },
            },
            "soft_i2c_scan": [32, 33, 34],
            "number_of_channels": N_CHANNELS,
        },
        "test_system_metrics": {
            "temperature": 31.6,
            "analog_reference": 3.29,
            "voltage_limit": 3.3,
        },
        "test_i2c": {
            "i2c_scan": {
                "32": {
                    "name": "hv-switching-board",
                    "hardware_version": "3.1",
                    "software_version": "0.11",
                    "uuid": "1b0d6a52-7c34-4d0e-8a6b-2f9e5c7d8e01",
                },
                "80": {
                    "name": "dropbot-front-panel",
                    "hardware_version": "3.1",
                    "uuid": "5f2e9c18-3a4b-4e6d-b7c0-91a8d2e3f402",
                },
            }
        },
        "test_voltage": {
            "target_voltage": target_voltages,
            "measured_voltage": [30.6, 57.1, 85.9, 111.8, 138.7],
            "input_current": [0.11, 0.13, 0.16, 0.21, 0.27],
            "output_current": [0.001, 0.002, 0.002, 0.003, 0.004],
            "measured_voltage_no_load": [30.7, 57.3, 86.0, 112.1, 139.2],
            "input_current_no_load": [0.1, 0.12, 0.15, 0.19, 0.24],
            "output_current_no_load": [0.0, 0.001, 0.001, 0.001, 0.002],
            "input_voltage": 12.1,
            "delay": 0.1,
        },
        "test_shorts": {"shorts": list(SHORTED_CHANNELS)},
        "test_on_board_feedback_calibration": {
            "c_measured": [
                [nominal * noise.gauss(1.0, 0.02) + 0.3e-12 for _rep in range(10)]
                for nominal in nominal_capacitances
            ]
        },
        "test_channels": {
            "test_channels": list(range(N_CHANNELS)),
            "shorts": list(SHORTED_CHANNELS),
            "c": channel_capacitances,
        },
    }


def result_message(run_id, name, error=""):
    """The SelfTestResult of test ``name``; with ``error``, one that ended in
    it and measured nothing."""
    result = {} if error else simulated_results()[name]

    return SelfTestResult(
        run_id=run_id,
        name=name,
        title=SELF_TEST_TITLES[name],
        verdict=None if error else VERDICTS.get(name),
        duration=DURATIONS_S[name],
        utc_timestamp="2026-12-16T15:30:00.123456+00:00",
        error=error,
        result=result,
    )
