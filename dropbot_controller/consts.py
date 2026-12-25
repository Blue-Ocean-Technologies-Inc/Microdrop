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

# Third-party imports.
from pydantic import BaseModel

# Microdrop package imports.
from dropbot_controller.models.self_tests import SelfTestResultsPublisher
from dropbot_controller.models.self_tests import (
    # Topic payload schemas are re-exported (``X as X``) so sibling plugins
    # import them from this module, never from dropbot_controller.models.
    SelfTestResultsSignal as SelfTestResultsSignal,
)
from dropbot_controller.models.self_tests import TestEvent as TestEvent
from dropbot_controller.models.shorts import ShortsDetectedPublisher
from dropbot_controller.models.shorts import (
    ShortsDetectedSignal as ShortsDetectedSignal,
)
from self_test_hub.consts import (
    BaseSelfTestFinished,
    BaseSelfTestPreflight,
    BaseSelfTestRunRequest,
    SelfTestAbortRequest,
    SelfTestProgress,
    SelfTestResult,
    self_test_abort_topic,
    self_test_finished_topic,
    self_test_preflight_read_topic,
    self_test_preflight_updated_topic,
    self_test_progress_topic,
    self_test_result_topic,
    self_test_run_topic,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher

# This module's package.

PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

# dropbot DB3-120 hardware id
DROPBOT_DB3_120_HWID = "VID:PID=16C0:0483"

# Chip may have been inserted before connecting, so `chip-inserted`
# event may have been missed.
# Explicitly check if chip is inserted by reading **active low**
# `OUTPUT_ENABLE_PIN`.
OUTPUT_ENABLE_PIN = 22


# Topics published by this plugin
NO_DROPBOT_AVAILABLE = "dropbot/signals/warnings/no_dropbot_available"
NO_POWER = "dropbot/signals/warnings/no_power"
HALTED = "dropbot/signals/halted"
CHIP_INSERTED = "dropbot/signals/chip_inserted"
SHORTS_DETECTED = "dropbot/signals/shorts_detected"
CAPACITANCE_UPDATED = "dropbot/signals/capacitance_updated"
SELF_TESTS_PROGRESS = "dropbot/signals/self_tests_progress"
SELF_TESTS_RESULTS = "dropbot/signals/self_tests_results"
REALTIME_MODE_UPDATED = "hardware/signals/realtime_mode_updated"
DROPBOT_CONNECTED = "hardware/signals/connected"
DROPBOT_DISCONNECTED = "hardware/signals/disconnected"
DROPLETS_DETECTED = "dropbot/signals/drops_detected"
DISABLED_CHANNELS_CHANGED = "hardware/signals/disabled_channels_changed"
# The connected DropBot's maxima have just been written to app_globals
# (HARDWARE_MAX_VOLTAGE_KEY / HARDWARE_MAX_FREQUENCY_KEY), about a second
# after it connects.
HARDWARE_LIMITS_UPDATED = "dropbot/signals/hardware_limits_updated"
# The DropBot's connection, chip or power key in app_globals has just been
# written; the payload repeats all three as they now stand.
DROPBOT_STATE_UPDATED = "dropbot/signals/state_updated"

# Dropbot Services Topics -- Offered by default from the dropbot monitor
# mixin in this package
START_DEVICE_MONITORING = "dropbot/requests/start_device_monitoring"
DETECT_SHORTS = "dropbot/requests/detect_shorts"
RETRY_CONNECTION = "dropbot/requests/retry_connection"
HALT = "dropbot/requests/halt"
SET_VOLTAGE = "dropbot/requests/set_voltage"
SET_FREQUENCY = "dropbot/requests/set_frequency"
REBOOT = "dropbot/requests/reboot"

# Protocol-driven setpoint topics (separate from UI SET_VOLTAGE/SET_FREQUENCY
# so the realtime-mode gate and prefs-persistence side effects don't apply).
PROTOCOL_SET_VOLTAGE = "dropbot/requests/protocol_set_voltage"
PROTOCOL_SET_FREQUENCY = "dropbot/requests/protocol_set_frequency"
VOLTAGE_APPLIED = "dropbot/signals/voltage_applied"
FREQUENCY_APPLIED = "dropbot/signals/frequency_applied"
#: VOLTAGE_APPLIED / FREQUENCY_APPLIED payload, in place of the applied value,
#: of a connected device whose setpoints are set by hand on the board: it
#: heard the request and changed nothing.
SETPOINT_NOT_CONTROLLED = "not_controlled"

#: app_globals keys holding the active device's protocol setpoint range as
#: ``[low, high]`` Ints (V / Hz), one key per pair so a reader never sees a
#: half-updated range. Written by whichever backend serves the protocol
#: voltage/frequency topics, overwritten at its plugin start (and refined on
#: connect where the device reports its own limits); the protocol Voltage
#: and Frequency columns bound their spin boxes with them.
PROTOCOL_VOLTAGE_RANGE_KEY = "protocol_voltage_range"
PROTOCOL_FREQUENCY_RANGE_KEY = "protocol_frequency_range"

#: app_globals key: True when the active device's voltage and frequency are
#: set by hand on the board, so a protocol's values are not applied. Written
#: beside the range keys at every backend plugin's start. Only the pre-flight
#: warning reads it; the columns wait for their acknowledgement regardless.
PROTOCOL_SETPOINTS_MANUAL_KEY = "protocol_setpoints_manual"

SET_REALTIME_MODE = "hardware/requests/set_realtime_mode"
# app_globals key mirroring the realtime mode the hardware has. Only the
# backend writes it (microdrop_utils.realtime_mode_mixin, mixed into every
# backend controller); consumers read it instead of tracking the signal.
REALTIME_MODE_KEY = "microdrop.realtime_mode"
# app_globals key mirroring the dropbot connection state (the controller
# writes it whenever dropbot_connection_active changes); consumers read it
# instead of tracking the connected/disconnected signals themselves.
DROPBOT_CONNECTION_STATE_KEY = f"{PKG}.connection_active"
# app_globals key: the DropBot answered on USB but has no power (True from
# the NoPower failure until the next connection attempt).
DROPBOT_NO_POWER_KEY = f"{PKG}.no_power"
# app_globals key: whether the connected DropBot has a chip inserted, from
# its output-enable pin; None while no DropBot is connected or its chip is
# not read yet.
DROPBOT_CHIP_INSERTED_KEY = f"{PKG}.chip_inserted"
# The DropBot backend's state keys above: deleted on a clean stop, so a
# reader finds no backend rather than a stale one.
DROPBOT_STATE_KEYS = [
    DROPBOT_CONNECTION_STATE_KEY,
    DROPBOT_CHIP_INSERTED_KEY,
    DROPBOT_NO_POWER_KEY,
]

# app_globals keys DropbotPreferences seeds via preferences_name_map
# (owner-publishes pattern; trait name doubles as the hash key, matching
# dropbot_preferences_ui's VOLTAGE_FREQUENCY_RANGE_APP_GLOBALS_KEYS).
DROPLET_DETECTION_CAPACITANCE_KEY = "droplet_detection_capacitance"
CAPACITANCE_UPDATE_INTERVAL_KEY = "capacitance_update_interval"
HARDWARE_MAX_VOLTAGE_KEY = "_hardware_max_voltage"
HARDWARE_MAX_FREQUENCY_KEY = "_hardware_max_frequency"

APP_GLOBALS_KEYS = [
    REALTIME_MODE_KEY,
    DROPBOT_CONNECTION_STATE_KEY,
    DROPBOT_NO_POWER_KEY,
    DROPBOT_CHIP_INSERTED_KEY,
    DROPLET_DETECTION_CAPACITANCE_KEY,
    CAPACITANCE_UPDATE_INTERVAL_KEY,
    HARDWARE_MAX_VOLTAGE_KEY,
    HARDWARE_MAX_FREQUENCY_KEY,
    PROTOCOL_VOLTAGE_RANGE_KEY,
    PROTOCOL_FREQUENCY_RANGE_KEY,
    PROTOCOL_SETPOINTS_MANUAL_KEY,
]

RUN_ALL_TESTS = "dropbot/requests/run_all_tests"
TEST_VOLTAGE = "dropbot/requests/test_voltage"
TEST_ON_BOARD_FEEDBACK_CALIBRATION = (
    "dropbot/requests/test_on_board_feedback_calibration"
)
TEST_SHORTS = "dropbot/requests/test_shorts"
TEST_CHANNELS = "dropbot/requests/test_channels"
CHIP_CHECK = "dropbot/requests/chip_check"
SELF_TEST_CANCEL = "dropbot/requests/self_test_cancel"
DETECT_DROPLETS = "dropbot/requests/detect_droplets"
CHANGE_SETTINGS = "dropbot/requests/change_settings"

# Dropbot Error Topics
DROPBOT_ERROR = "dropbot/error"

# Topics actor declared by plugin subscribes to
ACTOR_TOPIC_DICT = {
    f"{PKG}_listener": [
        "dropbot/requests/#",
        "hardware/requests/#",
        DROPBOT_CONNECTED,
        DROPBOT_DISCONNECTED,
        SELF_TEST_CANCEL,
    ]
}

# Constants for droplet detection
# capacitance threshold to detect droplets. This is the multiplier to the
# minimum device capacitance
DROPLET_DETECTION_CAPACITANCE_THRESHOLD = 10
DROPLET_DETECTION_FREQUENCY = 1000  # 1 kHz for droplet detection

# Default voltage/frequency used at startup before any user action
HARDWARE_DEFAULT_VOLTAGE = 100  # V
HARDWARE_DEFAULT_FREQUENCY = 10_000  # Hz

# Known hardware minimum limits for DropBot DB3-120
HARDWARE_MIN_VOLTAGE = 30  # V
HARDWARE_MIN_FREQUENCY = 100  # Hz

#: Protocol setpoint ranges ``(low, high)`` assumed until a DropBot reports
#: its own maxima (proxy.config) on connect: the DB3-120 nominal 140 V, and
#: 100 kHz to match dropbot_preferences_ui's ui_max_frequency Range high.
DEFAULT_PROTOCOL_VOLTAGE_RANGE = (HARDWARE_MIN_VOLTAGE, 140)  # V
DEFAULT_PROTOCOL_FREQUENCY_RANGE = (HARDWARE_MIN_FREQUENCY, 100_000)  # Hz

# Convenience publisher singleton, so call sites can do:
#   from dropbot_controller.consts import shorts_detected_publisher
#   shorts_detected_publisher.publish(shorted_channels=[...], show_window=True)
shorts_detected_publisher = ShortsDetectedPublisher(topic=SHORTS_DETECTED)

# Convenience publisher singleton, so call sites can do:
#   from dropbot_controller.consts import self_test_results_publisher
#   self_test_results_publisher.publish(test_name=..., title=...,
#       results_path=..., failed_channels=[...])
self_test_results_publisher = SelfTestResultsPublisher(topic=SELF_TESTS_RESULTS)


class HardwareLimitsUpdatedMessage(BaseModel):
    """Payload of ``HARDWARE_LIMITS_UPDATED``: the maxima just written."""

    max_voltage: float
    max_frequency: float


hardware_limits_updated_publisher = ValidatedTopicPublisher(
    topic=HARDWARE_LIMITS_UPDATED, validator_class=HardwareLimitsUpdatedMessage
)


class DropbotStateUpdatedMessage(BaseModel):
    """Payload of ``DROPBOT_STATE_UPDATED``: the state keys as they stand."""

    connected: bool
    chip_inserted: bool | None
    no_power: bool


dropbot_state_updated_publisher = ValidatedTopicPublisher(
    topic=DROPBOT_STATE_UPDATED, validator_class=DropbotStateUpdatedMessage
)


# ---------------------------------------------------------------------- #
# Self tests (the shared self_test_hub contract)                          #
# ---------------------------------------------------------------------- #
#
# Every run request gets EXACTLY ONE finished message, always the run's
# last; a refused run gets only that, with refused_reason set. Each test of
# an accepted run publishes a start progress, then one result. Every message
# carries the request's run_id.
#
# While a run is in progress the backend refuses the other device requests,
# except abort, preflight read, halt and the connection requests. An abort
# takes effect between tests: dropbot's tests cannot be interrupted.

SELF_TEST_RUN = self_test_run_topic("dropbot")
SELF_TEST_ABORT = self_test_abort_topic("dropbot")
#: Empty message; answered on SELF_TEST_PREFLIGHT_UPDATED.
SELF_TEST_PREFLIGHT_READ = self_test_preflight_read_topic("dropbot")

#: Hub requests are correlated by run ID and each run request needs a reply.
SELF_TEST_REQUESTS = (SELF_TEST_RUN, SELF_TEST_ABORT, SELF_TEST_PREFLIGHT_READ)

#: Requests allowed through while a run owns the board.
SELF_TEST_ALLOWED_REQUESTS = (
    SELF_TEST_ABORT,
    SELF_TEST_PREFLIGHT_READ,
    HALT,
    START_DEVICE_MONITORING,
    RETRY_CONNECTION,
)

SELF_TEST_PREFLIGHT_UPDATED = self_test_preflight_updated_topic("dropbot")
SELF_TEST_PROGRESS = self_test_progress_topic("dropbot")
SELF_TEST_RESULT = self_test_result_topic("dropbot")
SELF_TEST_FINISHED = self_test_finished_topic("dropbot")

#: The refusal reason while no DropBot is connected.
SELF_TEST_DISCONNECTED_ERROR = "DropBot is disconnected"
SELF_TEST_REALTIME_REFUSAL = "turn realtime mode off first; a protocol may be running"
SELF_TEST_BUSY_REFUSAL = "the DropBot is busy with another request; try again"
#: How long a run request waits for the requests being handled to end.
SELF_TEST_BUSY_WAIT_S = 2
SELF_TEST_JOIN_TIMEOUT_S = 15

#: The tests by name, in run order, with their titles. The names are
#: dropbot.hardware_test.ALL_TESTS, kept here so neither side imports the
#: driver to list them.
SELF_TEST_TITLES = {
    "system_info": "System information",
    "test_system_metrics": "System metrics",
    "test_i2c": "I2C scan",
    "test_voltage": "High voltage",
    "test_shorts": "Shorted channels",
    "test_on_board_feedback_calibration": "On-board feedback calibration",
    "test_channels": "Test board scan",
}

#: Tests that measure the test board, so it must be inserted.
SELF_TEST_BOARD_TESTS = ("test_channels",)

#: Tests that only report values: dropbot defines no pass limit for them.
SELF_TEST_INFORMATIONAL_TESTS = (
    "system_info",
    "test_system_metrics",
    "test_i2c",
    "test_voltage",
    "test_on_board_feedback_calibration",
)


class DropbotSelfTestRunRequest(BaseSelfTestRunRequest):
    """Run the listed tests in this order; ``test_kwargs`` must be empty."""

    #: The operator confirmed the test board is inserted. A run with any of
    #: SELF_TEST_BOARD_TESTS is refused without it.
    test_board_acknowledged: bool = False


class DropbotSelfTestPreflight(BaseSelfTestPreflight):
    """What the pre-run checklist shows; read from the backend's state,
    never from the board, so it also answers during a run."""

    #: None while it is not known.
    chip_inserted: bool | None = None
    #: A run is refused while realtime mode is on: a protocol may be running.
    realtime_mode: bool = False


class DropbotSelfTestFinished(BaseSelfTestFinished):
    """Adds the tests that gave no answer, which the verdicts cannot tell
    from the informational ones: both are None there."""

    errored: list[str] = []


def self_test_request_refusal(request):
    """Check the catalogue and the operator's test-board acknowledgement."""
    unknown = next(
        (name for name in request.tests if name not in SELF_TEST_TITLES), None
    )

    if unknown is not None:
        return f"unknown self-test {unknown!r}"

    if request.test_kwargs:
        return "DropBot self-tests do not accept test_kwargs"

    if not request.test_board_acknowledged and any(
        name in SELF_TEST_BOARD_TESTS for name in request.tests
    ):
        return "acknowledge that the test board is inserted first"

    return ""


def self_test_run_id_echo(message):
    """Read the run ID even when the rest of the request is invalid."""
    try:
        payload = json.loads(str(message))
    except ValueError:
        return ""

    return str(payload.get("run_id", "")) if isinstance(payload, dict) else ""


self_test_run_publisher = ValidatedTopicPublisher(
    topic=SELF_TEST_RUN, validator_class=DropbotSelfTestRunRequest
)
self_test_abort_publisher = ValidatedTopicPublisher(
    topic=SELF_TEST_ABORT, validator_class=SelfTestAbortRequest
)
self_test_preflight_publisher = ValidatedTopicPublisher(
    topic=SELF_TEST_PREFLIGHT_UPDATED, validator_class=DropbotSelfTestPreflight
)
self_test_progress_publisher = ValidatedTopicPublisher(
    topic=SELF_TEST_PROGRESS, validator_class=SelfTestProgress
)
self_test_result_publisher = ValidatedTopicPublisher(
    topic=SELF_TEST_RESULT, validator_class=SelfTestResult
)
self_test_finished_publisher = ValidatedTopicPublisher(
    topic=SELF_TEST_FINISHED, validator_class=DropbotSelfTestFinished
)
