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
import random
import threading
from datetime import UTC, datetime

# Third-party imports.
import dramatiq

# Enthought library imports.
from traits.api import Bool, Dict, Float, Instance, Int, Set, Str, observe

# Microdrop package imports.
from device_viewer.consts import user_disabled_channels_mirror
from dropbot_controller.consts import (
    DROPBOT_CHIP_INSERTED_KEY,
    DROPBOT_CONNECTION_STATE_KEY,
    DROPBOT_NO_POWER_KEY,
    DROPBOT_STATE_KEYS,
    FREQUENCY_APPLIED,
    SELF_TEST_REQUESTS,
    VOLTAGE_APPLIED,
    dropbot_state_updated_publisher,
)
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    TimestampedMessage,
    generate_class_method_dramatiq_listener_actor,
    invoke_class_method,
)
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.realtime_mode_mixin import RealtimeModeMixin

# Local imports.
from .consts import (
    CAPACITANCE_UPDATED,
    CHANGE_SETTINGS,
    CHIP_INSERTED,
    DEFAULT_BASE_CAPACITANCE_PF,
    DEFAULT_CAPACITANCE_DELTA_PF,
    DEFAULT_CAPACITANCE_NOISE_PF,
    DEFAULT_NUM_CHANNELS,
    DEFAULT_STREAM_INTERVAL_MS,
    DROPBOT_CONNECTED,
    DROPBOT_DISCONNECTED,
    DROPLETS_DETECTED,
    ELECTRODES_STATE_APPLIED,
    HALT,
    HALTED,
    HARDWARE_DEFAULT_FREQUENCY,
    HARDWARE_DEFAULT_VOLTAGE,
    MOCK_ACTUATED_CHANNELS_UPDATED,
    MOCK_STREAM_STATUS_UPDATED,
    PKG,
    REALTIME_MODE_UPDATED,
    RETRY_CONNECTION,
    SELF_TESTS_PROGRESS,
    SET_REALTIME_MODE,
    START_DEVICE_MONITORING,
    TestEvent,
    create_test_progress_message,
    shorts_detected_publisher,
)
from .self_test_mixin import MockDropbotSelfTestMixin

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__, level="INFO")
app_globals = get_microdrop_redis_globals_manager()

#: Setpoint ranges (V / Hz) the mock accepts, published to the protocol
#: columns at plugin start.
MOCK_VOLTAGE_RANGE = (30, 150)
MOCK_FREQUENCY_RANGE = (100, 20_000)


class MockDropbotController(MockDropbotSelfTestMixin, RealtimeModeMixin):
    """
    A mock DropBot controller that emulates all hardware communication.

    Subscribes to the same request topics as the real DropBot controller
    and publishes mock responses in identical message formats.
    """

    # ---- Dramatiq listener ----
    dramatiq_listener_actor = Instance(dramatiq.Actor)
    listener_name = Str(f"{PKG}_listener")
    timestamps = Dict(str, datetime)

    # ---- Mock device state ----
    connected = Bool(False)
    chip_inserted = Bool(False)
    voltage = Float(HARDWARE_DEFAULT_VOLTAGE)
    frequency = Float(HARDWARE_DEFAULT_FREQUENCY)
    actuated_channels = Set(Int)
    num_channels = Int(DEFAULT_NUM_CHANNELS)

    # ---- Capacitance simulation settings ----
    base_capacitance_pf = Float(DEFAULT_BASE_CAPACITANCE_PF)
    capacitance_delta_pf = Float(DEFAULT_CAPACITANCE_DELTA_PF)
    capacitance_noise_pf = Float(DEFAULT_CAPACITANCE_NOISE_PF)

    # ---- Stream control ----
    stream_active = Bool(False)
    stream_interval_ms = Int(DEFAULT_STREAM_INTERVAL_MS)
    _stream_stop_event = Instance(threading.Event)
    _stream_thread = Instance(threading.Thread)

    # ---- Lifecycle ----

    def traits_init(self):
        logger.info("Starting MockDropbotController listener")
        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=self.listener_name,
            class_method=self.listener_actor_routine,
        )

        # The observer below only fires on change; a crashed session may
        # have left the keys behind.
        self._mirror_state_to_app_globals()

    def cleanup(self):
        logger.info("Cleaning up MockDropbotController resources")
        self._join_mock_self_test()
        self.stop_stream()

        # A clean stop leaves no state for the next session to misread, as
        # the real DropBot backend's does.
        for key in DROPBOT_STATE_KEYS:
            if key in app_globals:
                del app_globals[key]

    @observe("connected, chip_inserted")
    def _mirror_state_to_app_globals(self, event=None):
        """Write the mock's state to the DropBot's app_globals keys and
        announce it, as the real backend does, before any signal it sends."""
        chip_inserted = self.chip_inserted if self.connected else None

        app_globals[DROPBOT_CONNECTION_STATE_KEY] = self.connected
        app_globals[DROPBOT_CHIP_INSERTED_KEY] = chip_inserted
        app_globals[DROPBOT_NO_POWER_KEY] = False

        dropbot_state_updated_publisher.publish(
            {
                "connected": self.connected,
                "chip_inserted": chip_inserted,
                "no_power": False,
            }
        )

    # ---- Dramatiq listener dispatch ----

    def listener_actor_routine(
        self, timestamped_message: TimestampedMessage, topic: str
    ):
        logger.debug(
            f"MOCK DROPBOT LISTENER: '{timestamped_message}' from topic: {topic}"
        )

        topics_tree = topic.split("/")
        head_topic = topics_tree[0]
        primary_sub_topic = topics_tree[1]
        specific_sub_topic = topics_tree[-1]

        requested_method = None

        if topic in SELF_TEST_REQUESTS:
            invoke_class_method(
                self,
                f"on_{specific_sub_topic}_request",
                timestamped_message,
                topic=topic,
            )
            return

        if (
            head_topic != "mock_dropbot"
            and primary_sub_topic == "requests"
            and self._refuse_during_mock_self_test(topic, timestamped_message)
        ):
            return

        if head_topic == "mock_dropbot" and primary_sub_topic == "requests":
            # Mock-specific requests are always accepted (no connection required)
            requested_method = f"on_{specific_sub_topic}_request"
        elif topic in [DROPBOT_CONNECTED, DROPBOT_DISCONNECTED]:
            requested_method = f"on_{specific_sub_topic}_signal"
        elif topic in [START_DEVICE_MONITORING, RETRY_CONNECTION, CHANGE_SETTINGS]:
            requested_method = f"on_{specific_sub_topic}_request"
        elif primary_sub_topic == "requests":
            if self.connected:
                requested_method = f"on_{specific_sub_topic}_request"
            else:
                logger.warning(
                    f"Mock: Request for {specific_sub_topic} denied: not connected."
                )

        if requested_method:
            if (
                self.timestamps.get(topic, datetime.min)
                > timestamped_message.timestamp_dt
            ):
                return
            self.timestamps[topic] = timestamped_message.timestamp_dt

            invoke_class_method(
                self, requested_method, timestamped_message, topic=topic
            )

    # ---- Request handlers ----

    def on_start_device_monitoring_request(self, message):
        logger.info("Mock: Simulating device discovery...")
        self.connected = True
        publish_message(topic=DROPBOT_CONNECTED, message="mock_dropbot")

    def on_connected_signal(self, message):
        self.connected = True

    def on_disconnected_signal(self, message):
        self.connected = False
        self.realtime_mode = False
        self.stop_stream()

    def on_retry_connection_request(self, message):
        self.on_start_device_monitoring_request(message)

    def on_chip_check_request(self, message):
        self._mirror_state_to_app_globals()
        publish_message(topic=CHIP_INSERTED, message=str(self.chip_inserted))

    def on_set_voltage_request(self, message):
        try:
            v = float(message)
            low, high = MOCK_VOLTAGE_RANGE

            if low <= v <= high:
                self.voltage = v
                logger.info(f"Mock: Voltage set to {v} V")
            else:
                logger.error(f"Mock: Voltage must be between {low} and {high} V")
        except (ValueError, TypeError) as e:
            logger.error(f"Mock: Invalid voltage: {e}")

    def on_protocol_set_voltage_request(self, message):
        """Set voltage on the dropbot for protocol-driven writes.

        Symmetric to on_set_voltage_request but bypasses the realtime-mode
        gate and does NOT persist to DropbotPreferences.last_voltage —
        protocol writes are unconditional and transient. Publishes
        VOLTAGE_APPLIED ack on RPC return so the protocol executor's
        wait_for unblocks. On hardware error, the ack is NOT published —
        the executor's wait_for times out and the protocol step fails.
        """
        self.on_set_voltage_request(message)
        publish_message(topic=VOLTAGE_APPLIED, message=str(self.voltage))

    def on_set_frequency_request(self, message):
        try:
            f = float(message)
            low, high = MOCK_FREQUENCY_RANGE

            if low <= f <= high:
                self.frequency = f
                logger.info(f"Mock: Frequency set to {f} Hz")
            else:
                logger.error(f"Mock: Frequency must be between {low} and {high} Hz")
        except (ValueError, TypeError) as e:
            logger.error(f"Mock: Invalid frequency: {e}")

    def on_protocol_set_frequency_request(self, message):
        """Set frequency on the dropbot for protocol-driven writes.

        Symmetric to on_set_frequency_request but bypasses the realtime-mode
        gate and does NOT persist to DropbotPreferences.last_frequency —
        protocol writes are unconditional and transient. Publishes
        FREQUENCY_APPLIED ack on RPC return so the protocol executor's
        wait_for unblocks. On hardware error, the ack is NOT published —
        the executor's wait_for times out and the protocol step fails.
        """
        self.on_set_frequency_request(message)
        publish_message(topic=FREQUENCY_APPLIED, message=str(self.frequency))

    def on_set_realtime_mode_request(self, message):
        if message == "True":
            self.realtime_mode = True
            publish_message(topic=REALTIME_MODE_UPDATED, message="True")
            self.start_stream()
        else:
            self.realtime_mode = False
            publish_message(topic=REALTIME_MODE_UPDATED, message="False")
            self.stop_stream()
        logger.info(f"Mock: Realtime mode set to {self.realtime_mode}")

    def on_electrodes_state_change_request(self, message: str):
        # As on the DropBot, a clear-all is applied with realtime mode off too.
        if not self.realtime_mode and json.loads(message).get("channels"):
            logger.warning(
                "Mock: Cannot process actuations since realtime mode is disabled."
            )
            return
        try:
            data = json.loads(message)
            channels = set(data.get("channels", []))
            invalid = {ch for ch in channels if ch < 0 or ch >= self.num_channels}
            if invalid:
                logger.error(f"Mock: Invalid channel indices: {invalid}")
                return

            channels = set(
                user_disabled_channels_mirror.drop_from(channels, "Mock actuation")
            )
            self.actuated_channels = channels
            publish_message(
                topic=MOCK_ACTUATED_CHANNELS_UPDATED,
                message=json.dumps(sorted(channels)),
            )
            logger.info(f"Mock: {len(channels)} channels actuated: {sorted(channels)}")
        except (json.JSONDecodeError, TypeError) as e:
            logger.error(f"Mock: Invalid electrode state message: {e}")

        publish_message(
            str(len(self.actuated_channels)), topic=ELECTRODES_STATE_APPLIED
        )

    def on_detect_shorts_request(self, message):
        shorts_detected_publisher.publish(shorted_channels=[], show_window=True)
        logger.info("Mock: No shorts detected (mock)")

    def on_detect_droplets_request(self, message):
        publish_message(
            topic=DROPLETS_DETECTED,
            message=json.dumps(
                {
                    "success": True,
                    "detected_channels": sorted(self.actuated_channels),
                    "error": "",
                }
            ),
        )

    def on_halt_request(self, message):
        logger.warning("Mock: Halt received, resetting channels")
        self._stop_mock_self_test("Mock DropBot halted during the self-test run")
        self.actuated_channels = set()
        self.realtime_mode = False
        publish_message(topic=SET_REALTIME_MODE, message="False")

    def on_run_all_tests_request(self, message):
        tests = [
            "test_voltage",
            "test_on_board_feedback_calibration",
            "test_shorts",
            "test_channels",
        ]
        publish_message(
            topic=SELF_TESTS_PROGRESS,
            message=create_test_progress_message(TestEvent.SESSION_START),
        )
        for i, test_name in enumerate(tests):
            publish_message(
                topic=SELF_TESTS_PROGRESS,
                message=create_test_progress_message(
                    TestEvent.PROGRESS,
                    test_name=test_name,
                    test_index=i,
                    status="completed",
                ),
            )
        publish_message(
            topic=SELF_TESTS_PROGRESS,
            message=create_test_progress_message(
                TestEvent.SESSION_END, status="completed"
            ),
        )

    def on_test_voltage_request(self, message):
        publish_message(
            topic=SELF_TESTS_PROGRESS,
            message=create_test_progress_message(
                TestEvent.PROGRESS,
                test_name="test_voltage",
                test_index=0,
                status="completed",
            ),
        )

    def on_test_on_board_feedback_calibration_request(self, message):
        publish_message(
            topic=SELF_TESTS_PROGRESS,
            message=create_test_progress_message(
                TestEvent.PROGRESS,
                test_name="test_on_board_feedback_calibration",
                test_index=1,
                status="completed",
            ),
        )

    def on_test_shorts_request(self, message):
        publish_message(
            topic=SELF_TESTS_PROGRESS,
            message=create_test_progress_message(
                TestEvent.PROGRESS,
                test_name="test_shorts",
                test_index=2,
                status="completed",
            ),
        )

    def on_test_channels_request(self, message):
        publish_message(
            topic=SELF_TESTS_PROGRESS,
            message=create_test_progress_message(
                TestEvent.PROGRESS,
                test_name="test_channels",
                test_index=3,
                status="completed",
            ),
        )

    def on_self_test_cancel_request(self, message):
        publish_message(
            topic=SELF_TESTS_PROGRESS,
            message=create_test_progress_message(
                TestEvent.SESSION_END, status="cancelled"
            ),
        )

    def on_change_settings_request(self, message):
        logger.info(f"Mock: Settings change request received: {message}")

    # ---- Mock-specific request handlers (from dock pane UI via pub/sub) ----

    def on_change_simulation_settings_request(self, message):
        """Update capacitance simulation parameters from the dock pane."""
        data = json.loads(message)
        if "base_capacitance_pf" in data:
            self.base_capacitance_pf = float(data["base_capacitance_pf"])
        if "capacitance_delta_pf" in data:
            self.capacitance_delta_pf = float(data["capacitance_delta_pf"])
        if "capacitance_noise_pf" in data:
            self.capacitance_noise_pf = float(data["capacitance_noise_pf"])
        if "stream_interval_ms" in data:
            self.stream_interval_ms = int(data["stream_interval_ms"])
            self.restart_stream()
        logger.info(f"Mock: Simulation settings updated: {data}")

    def on_simulate_connect_request(self, message):
        """Simulate device connection."""
        self.connected = True
        publish_message(topic=DROPBOT_CONNECTED, message="mock_dropbot")
        logger.info("Mock: Simulated device connect")

    def on_simulate_disconnect_request(self, message):
        """Simulate device disconnection."""
        self.connected = False
        self.realtime_mode = False
        self.stop_stream()
        publish_message(topic=DROPBOT_DISCONNECTED, message="mock_dropbot")
        logger.info("Mock: Simulated device disconnect")

    def on_simulate_chip_insert_request(self, message):
        self.simulate_chip_insert(message == "True")

    def on_simulate_shorts_request(self, message):
        channels = json.loads(message)
        self.simulate_shorts(channels)

    def on_simulate_halt_request(self, message):
        self.simulate_halt(error_name=message)

    # ---- Capacitance stream ----

    def _compute_mock_capacitance(self) -> float:
        base = self.base_capacitance_pf
        actuated_contribution = len(self.actuated_channels) * self.capacitance_delta_pf
        noise = random.uniform(-self.capacitance_noise_pf, self.capacitance_noise_pf)
        return base + actuated_contribution + noise

    def _publish_capacitance(self):
        # if not self.realtime_mo
        cap_pf = self._compute_mock_capacitance()
        utc_timestamp = datetime.now(UTC).timestamp()
        publish_message(
            topic=CAPACITANCE_UPDATED,
            message=json.dumps(
                {
                    "capacitance": f"{cap_pf:.4g} pF",
                    "voltage": f"{self.voltage:.3g} V",
                    "frequency": f"{self.frequency:g} Hz",
                    "instrument_time_us": int(utc_timestamp * 1e6),
                    "reception_time": utc_timestamp,
                }
            ),
        )

    def _stream_loop(self):
        """Background thread loop that publishes capacitance at the configured
        interval."""
        while not self._stream_stop_event.is_set():
            self._publish_capacitance()
            self._stream_stop_event.wait(self.stream_interval_ms / 1000.0)

    def start_stream(self):
        self.stop_stream()
        self._stream_stop_event = threading.Event()
        self._stream_thread = threading.Thread(
            target=self._stream_loop, daemon=True, name="mock-capacitance-stream"
        )
        self._stream_thread.start()
        self.stream_active = True
        publish_message(topic=MOCK_STREAM_STATUS_UPDATED, message="True")
        logger.info(
            f"Mock: Capacitance stream started ({self.stream_interval_ms}ms interval)"
        )

    def stop_stream(self):
        if self._stream_stop_event is not None:
            self._stream_stop_event.set()
        if self._stream_thread is not None:
            self._stream_thread.join(timeout=2)
            self._stream_thread = None
        self._stream_stop_event = None
        self.stream_active = False
        publish_message(topic=MOCK_STREAM_STATUS_UPDATED, message="False")
        logger.info("Mock: Capacitance stream stopped")

    def restart_stream(self):
        if self.stream_active:
            self.stop_stream()
            self.start_stream()

    # ---- Simulation helpers (called from UI) ----

    def simulate_chip_insert(self, inserted: bool):
        self.chip_inserted = inserted
        publish_message(topic=CHIP_INSERTED, message=str(inserted))
        logger.info(f"Mock: Chip {'inserted' if inserted else 'removed'}")

    def simulate_shorts(self, channels: list):
        shorts_detected_publisher.publish(shorted_channels=channels, show_window=True)
        logger.info(f"Mock: Simulated shorts on channels {channels}")

    def simulate_halt(self, error_name: str = "output-current-exceeded"):
        reasons = {
            "output-current-exceeded": (
                "because output current was exceeded",
                "All channels have been disabled and high voltage has been "
                "turned off until the DropBot is restarted.",
            ),
            "chip-load-saturated": (
                "because chip load feedback exceeded allowable range",
                "Requested channels cannot be actuated.",
            ),
        }
        reason, msg = reasons.get(error_name, ("unknown", "Unknown halt reason"))
        halted_message = json.dumps(
            {"name": error_name, "reason": reason, "message": msg}
        )
        publish_message(topic=HALTED, message=halted_message)
        publish_message(topic=HALT, message=halted_message)
        logger.warning(f"Mock: Simulated halt ({error_name})")
