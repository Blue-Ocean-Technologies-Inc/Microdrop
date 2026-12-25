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
import threading
from datetime import UTC, datetime
from time import monotonic, sleep

# Third-party imports.
from pydantic import ValidationError

# Enthought library imports.
from traits.api import Any, HasTraits, Instance, List, Str, observe

# Microdrop package imports.
from dropbot_controller.consts import (
    CHANGE_SETTINGS,
    REALTIME_MODE_UPDATED,
    SELF_TEST_ALLOWED_REQUESTS,
    SELF_TEST_DISCONNECTED_ERROR,
    SELF_TEST_JOIN_TIMEOUT_S,
    SELF_TEST_REALTIME_REFUSAL,
    SELF_TEST_TITLES,
    SET_REALTIME_MODE,
    DropbotSelfTestRunRequest,
    self_test_finished_publisher,
    self_test_preflight_publisher,
    self_test_progress_publisher,
    self_test_request_refusal,
    self_test_result_publisher,
    self_test_run_id_echo,
)
from self_test_hub.consts import SelfTestAbortRequest

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Found by both tests that look for shorts.
MOCK_SHORTED_CHANNEL = 18


def _mock_results(channel_count):
    target = [35, 60, 85, 110, 135]
    channels = list(range(channel_count))

    return {
        "system_info": {
            "control board": {
                "uuid": "00000000-0000-4000-8000-000000000018",
                "properties": {
                    "package_name": "dropbot",
                    "display_name": "Mock DropBot",
                },
                "config": {
                    "C16": 1.5e-7,
                    "R7": 2.0e5,
                    "pot_max": 1.0e5,
                    "min_frequency": 100.0,
                    "max_frequency": 10000.0,
                    "max_voltage": 150.0,
                    "i2c_address": 40,
                },
            },
            "soft_i2c_scan": [32, 40],
            "number_of_channels": channel_count,
        },
        "test_system_metrics": {
            "temperature": 29.4,
            "analog_reference": 3.29,
            "voltage_limit": 150,
        },
        "test_i2c": {
            "i2c_scan": {
                "32": {
                    "name": "Switching board",
                    "hardware_version": "1.0",
                    "software_version": "1.0",
                    "uuid": "00000000-0000-4000-8000-000000000032",
                }
            }
        },
        "test_voltage": {
            "target_voltage": target,
            "measured_voltage": [34.8, 59.9, 84.6, 109.7, 134.5],
            "measured_voltage_no_load": [35.1, 60.0, 85.2, 110.1, 134.9],
            "input_current": [0.08, 0.09, 0.12, 0.15, 0.18],
            "input_current_no_load": [0.07, 0.08, 0.10, 0.12, 0.14],
            "output_current": [0.0002, 0.0003, 0.0004, 0.0006, 0.0008],
            "output_current_no_load": [0.0001] * len(target),
            "input_voltage": 12.1,
            "delay": 0.1,
        },
        "test_shorts": {"shorts": [MOCK_SHORTED_CHANNEL]},
        "test_on_board_feedback_calibration": {
            "c_measured": [
                [c, c * 1.01, c * 0.99] for c in (2e-12, 10e-12, 100e-12, 470e-12)
            ]
        },
        "test_channels": {
            "test_channels": channels,
            "shorts": [MOCK_SHORTED_CHANNEL],
            # The driver skips a shorted channel, which leaves its zero.
            "c": [
                [0.0 if ch == MOCK_SHORTED_CHANNEL else (9.5 + ch % 5 / 10) * 1e-12]
                for ch in channels
            ],
        },
    }


class MockDropbotSelfTestMixin(HasTraits):
    #: Serialize run admission, abort progress and completion.
    _mock_test_lock = Any()
    #: Active run and its between-test stop event.
    _mock_test_run_id = Str()
    #: Set when the run should stop before starting another test.
    _mock_test_cancel = Instance(threading.Event)
    #: Human-readable reason for a simulated safety stop.
    _mock_test_error = Str()
    #: Settings requests refused during the run, replayed when it ends.
    _mock_test_deferred_settings = List(Str)
    #: Worker to join before the mock is stopped.
    _mock_test_thread = Instance(threading.Thread)

    def __mock_test_lock_default(self):
        return threading.Lock()

    def on_self_test_run_request(self, message):
        try:
            request = DropbotSelfTestRunRequest.model_validate_json(message)
            reason = self._start_mock_self_test(request)
        except Exception as error:
            logger.error(f"Could not start mock self-test: {error}", exc_info=True)
            reason = str(error) or repr(error)

        if reason:
            self._finish_mock_self_test(
                {"run_id": self_test_run_id_echo(message), "refused_reason": reason}
            )

    def _start_mock_self_test(self, request):
        with self._mock_test_lock:
            if not self.connected:
                return SELF_TEST_DISCONNECTED_ERROR

            if self._mock_test_run_id:
                return "a self-test run is already in progress"

            if self.realtime_mode:
                return SELF_TEST_REALTIME_REFUSAL

            reason = self_test_request_refusal(request)

            if reason:
                return reason

            cancel = threading.Event()
            thread = threading.Thread(
                target=self._run_mock_self_tests,
                args=(request, cancel),
                name="mock-dropbot-self-test",
                daemon=True,
            )
            thread.start()
            self._mock_test_run_id = request.run_id
            self._mock_test_cancel = cancel
            self._mock_test_error = ""
            self._mock_test_thread = thread

        return ""

    def on_self_test_abort_request(self, message):
        try:
            request = SelfTestAbortRequest.model_validate_json(
                str(message).strip() or "{}"
            )
        except ValidationError as error:
            logger.warning(f"Invalid mock self-test abort: {error}")
            return

        with self._mock_test_lock:
            run_id = self._mock_test_run_id
            cancel = self._mock_test_cancel

            if cancel is None or cancel.is_set() or request.run_id not in ("", run_id):
                return

            cancel.set()
            self_test_progress_publisher.publish(
                {
                    "run_id": run_id,
                    "phase": "choreography",
                    "text": "Stopping after the current test",
                }
            )

    def on_self_test_preflight_read_request(self, message):
        with self._mock_test_lock:
            run_id = self._mock_test_run_id
            connected = self.connected

        self_test_preflight_publisher.publish(
            {
                "running": bool(run_id),
                "run_id": run_id,
                "error": "" if connected else SELF_TEST_DISCONNECTED_ERROR,
                "realtime_mode": self.realtime_mode,
                "chip_inserted": self.chip_inserted if connected else None,
            }
        )

    def _refuse_during_mock_self_test(self, topic, message):
        """Whether a run owns the mock board; settings wait for its end."""
        with self._mock_test_lock:
            if not self._mock_test_run_id or topic in SELF_TEST_ALLOWED_REQUESTS:
                return False

            if topic == CHANGE_SETTINGS:
                self._mock_test_deferred_settings.append(message)

        logger.warning(f"Mock: request for '{topic}' refused: a self-test is running")

        if topic == SET_REALTIME_MODE:
            publish_message(
                topic=REALTIME_MODE_UPDATED, message=str(self.realtime_mode)
            )

        return True

    @observe("connected")
    def _cancel_mock_self_test_on_disconnect(self, event):
        if not event.new:
            self._stop_mock_self_test(
                "Mock DropBot disconnected during the self-test run"
            )

    def _stop_mock_self_test(self, reason):
        with self._mock_test_lock:
            if self._mock_test_cancel is not None:
                self._mock_test_error = self._mock_test_error or reason
                self._mock_test_cancel.set()

    def _run_mock_self_tests(self, request, cancel):
        finished = {"run_id": request.run_id, "verdicts": {}}

        try:
            results = _mock_results(self.num_channels)
            verdicts = {"test_shorts": False, "test_channels": False}

            for index, name in enumerate(request.tests):
                if cancel.is_set() or not self.connected:
                    break

                progress = {
                    "run_id": request.run_id,
                    "index": index,
                    "total": len(request.tests),
                    "name": name,
                }
                self_test_progress_publisher.publish({**progress, "phase": "start"})
                started = monotonic()
                sleep(0.5)
                verdict = verdicts.get(name)
                finished["verdicts"][name] = verdict
                self_test_result_publisher.publish(
                    {
                        "run_id": request.run_id,
                        "name": name,
                        "title": SELF_TEST_TITLES[name],
                        "duration": monotonic() - started,
                        "utc_timestamp": datetime.now(UTC).isoformat(),
                        "result": results[name],
                        "verdict": verdict,
                    }
                )
                self_test_progress_publisher.publish({**progress, "phase": "done"})
        except Exception as error:
            logger.error(f"Mock self-test failed: {error}", exc_info=True)
            finished["error"] = str(error) or repr(error)
        finally:
            with self._mock_test_lock:
                finished["cancelled"] = cancel.is_set()

                if self._mock_test_error:
                    finished["error"] = self._mock_test_error

                self._mock_test_run_id = ""
                self._mock_test_cancel = None
                settings = list(self._mock_test_deferred_settings)
                self._mock_test_deferred_settings.clear()

            try:
                for message in settings:
                    self.on_change_settings_request(message)
            except Exception as error:
                logger.error(f"Mock settings replay failed: {error}", exc_info=True)

            self._finish_mock_self_test(finished)

    def _finish_mock_self_test(self, payload):
        """Publish the run's end, marked simulated: it tested no real board."""
        try:
            self_test_finished_publisher.publish({**payload, "simulated": True})
        except Exception as error:
            logger.error(f"Could not publish mock self-test finished: {error}")

    def _join_mock_self_test(self):
        self._stop_mock_self_test("Mock DropBot controller is stopping")
        thread = self._mock_test_thread

        if thread is not None:
            thread.join(timeout=SELF_TEST_JOIN_TIMEOUT_S)
