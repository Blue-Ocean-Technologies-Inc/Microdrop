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
import math
import threading
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

# Third-party imports.
import numpy as np
from pydantic import ValidationError

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    HasTraits,
    Instance,
    Int,
    List,
    Str,
    observe,
    provides,
)

# Microdrop package imports.
from microdrop_application.helpers import (
    get_current_experiment_directory,
    get_microdrop_redis_globals_manager,
)
from self_test_hub.consts import SelfTestAbortRequest

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import invoke_class_method
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Local imports.
from ..consts import (
    CHANGE_SETTINGS,
    DROPBOT_CHIP_INSERTED_KEY,
    REALTIME_MODE_UPDATED,
    SELF_TEST_ALLOWED_REQUESTS,
    SELF_TEST_BUSY_REFUSAL,
    SELF_TEST_BUSY_WAIT_S,
    SELF_TEST_DISCONNECTED_ERROR,
    SELF_TEST_INFORMATIONAL_TESTS,
    SELF_TEST_JOIN_TIMEOUT_S,
    SELF_TEST_PREFLIGHT_READ,
    SELF_TEST_REALTIME_REFUSAL,
    SELF_TEST_RUN,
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
from ..interfaces.i_dropbot_control_mixin_service import IDropbotControlMixinService
from ..models.self_tests import serialise_test_results
from .stoppable_proxy import StoppableProxy

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()


def _json_safe(value):
    """Normalize driver data for both the wire payload and the saved JSON."""
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}

    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]

    if isinstance(value, float) and not math.isfinite(value):
        return None

    if value is None or isinstance(value, (str, int, float)):
        return value

    return str(value)


def _test_verdict(name, result):
    """Apply the driver shorts and legacy 5 pF channel checks."""
    if name in SELF_TEST_INFORMATIONAL_TESTS:
        return None

    if len(result["shorts"]):
        return False

    if name == "test_channels":
        samples = np.asarray(result["c"], dtype=float)

        if not samples.size or not np.isfinite(samples).all():
            raise ValueError("the channel scan has missing measurements")

        return bool((samples.mean(axis=1) >= 5e-12).all())

    return True


def _call_hardware_test(name, proxy):
    from dropbot import hardware_test

    return getattr(hardware_test, name)(proxy)


def _results_directory():
    try:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        return (
            Path(get_current_experiment_directory()) / "self_tests" / stamp
        ).absolute()
    except Exception as error:
        logger.error(f"Self-test results folder unavailable: {error}")
        return None


def _save_result(directory, index, name, result):
    if directory is None:
        return ""

    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{index + 1:02d}-{name}.json"
        path.write_text(json.dumps(result, allow_nan=False, indent=2), encoding="utf-8")
    except Exception as error:
        logger.error(f"Could not save self-test {name}: {error}")
        return ""

    return str(path)


@provides(IDropbotControlMixinService)
class DropbotSelfTestRunMixinService(HasTraits):
    #: Envisage mixin service identifier.
    id = Str("dropbot_self_test_run_mixin_service")
    #: Envisage mixin service name.
    name = Str("Dropbot Self Test Run Mixin")

    #: The current owner, empty when idle.
    _self_test_run_id = Str()
    #: Cancellation takes effect at the next test boundary.
    _self_test_cancel = Instance(threading.Event)
    #: A safety stop: also cuts the running test short.
    _self_test_halt = Instance(threading.Event)
    #: Worker to join before tearing down the proxy.
    _self_test_thread = Instance(threading.Thread)
    #: A safety event that cancelled the run.
    _self_test_stop_reason = Str()
    #: Prevent new claims once cleanup starts.
    _self_test_stopping = Bool()
    #: A condition that protects the run state; notified when a board
    #: request ends.
    _self_test_claim = Any()
    #: Board requests being handled now; a run starts only once none is.
    _board_requests_in_flight = Int()
    #: Order settings dispatch, run admission and abort progress with completion.
    _self_test_settings_lock = Any()
    #: Settings requests refused during the current run, in dispatch order.
    _self_test_deferred_settings = List(Str)

    def __self_test_claim_default(self):
        return threading.Condition(threading.Lock())

    def __self_test_settings_lock_default(self):
        return threading.RLock()

    def listener_actor_routine(self, timestamped_message, topic):
        if topic in (SELF_TEST_RUN, CHANGE_SETTINGS):
            with self._self_test_settings_lock:
                super().listener_actor_routine(timestamped_message, topic)

        elif "/requests/" in topic and topic not in SELF_TEST_ALLOWED_REQUESTS:
            self._handle_board_request(timestamped_message, topic)

        else:
            super().listener_actor_routine(timestamped_message, topic)

    def _handle_board_request(self, message, topic):
        """Handle a request that may drive the board, counted so that no run
        starts under it: several workers handle requests at once."""
        with self._self_test_claim:
            reason = self._exclusive_owner_reason(topic)

            if not reason:
                self._board_requests_in_flight += 1

        if reason:
            self._on_request_refused(topic, message, reason)
            return

        try:
            super().listener_actor_routine(message, topic)

        finally:
            with self._self_test_claim:
                self._board_requests_in_flight -= 1
                self._self_test_claim.notify_all()

    def _exclusive_owner_reason(self, topic):
        run_id = self._self_test_run_id

        if run_id and topic not in SELF_TEST_ALLOWED_REQUESTS:
            return f"self-test run {run_id} owns the DropBot"

        return super()._exclusive_owner_reason(topic)

    def _on_request_refused(self, topic, message, reason):
        super()._on_request_refused(topic, message, reason)

        if topic == SELF_TEST_RUN:
            if not self._self_test_connected(self.proxy):
                reason = SELF_TEST_DISCONNECTED_ERROR

            self._finish(
                {"run_id": self_test_run_id_echo(message), "refused_reason": reason}
            )
        elif topic == SELF_TEST_PREFLIGHT_READ:
            self.on_self_test_preflight_read_request(message)
        elif topic == SET_REALTIME_MODE:
            # A pane flips its toggle before the reply; this flips it back.
            publish_message(
                topic=REALTIME_MODE_UPDATED, message=str(self.realtime_mode)
            )
        elif topic == CHANGE_SETTINGS:
            self._self_test_deferred_settings.append(message)
            self.timestamps[topic] = max(
                self.timestamps.get(topic, datetime.min), message.timestamp_dt
            )

    def _self_test_connected(self, proxy):
        return (
            self.dropbot_connection_active
            and proxy is not None
            and proxy is self.proxy
            and proxy.monitor is not None
        )

    def _stop_self_test(self, reason):
        with self._self_test_claim:
            if self._self_test_cancel is not None:
                self._self_test_stop_reason = self._self_test_stop_reason or reason
                self._self_test_cancel.set()
                self._self_test_halt.set()

    @observe("dropbot_connection_active")
    def _cancel_self_test_on_disconnect(self, event):
        if not event.new:
            self._stop_self_test("DropBot disconnected during the self-test run")

    def on_halt_request(self, message):
        self._stop_self_test("DropBot halted during the self-test run")
        super().on_halt_request(message)

    def on_self_test_run_request(self, message):
        """Validate and claim a run before starting its worker."""
        run_id = ""

        try:
            request = DropbotSelfTestRunRequest.model_validate_json(message)
            run_id = request.run_id
            reason = self._start_self_test(request)
        except Exception as error:
            run_id = run_id or self_test_run_id_echo(message)
            reason = str(error).splitlines()[0] if str(error) else repr(error)
            logger.error(
                f"Could not start self-test run {run_id!r}: {error}", exc_info=True
            )

        if reason:
            logger.warning(f"Self-test run {run_id!r} refused: {reason}")
            self._finish({"run_id": run_id, "refused_reason": reason})

    def _start_self_test(self, request):
        with self._self_test_settings_lock, self._self_test_claim:
            idle = self._self_test_claim.wait_for(
                lambda: not self._board_requests_in_flight,
                timeout=SELF_TEST_BUSY_WAIT_S,
            )
            proxy = self.proxy

            if not self._self_test_connected(proxy):
                return SELF_TEST_DISCONNECTED_ERROR

            if self._self_test_run_id:
                return "a self-test run is already in progress"

            if not idle:
                return SELF_TEST_BUSY_REFUSAL

            if self.realtime_mode:
                return SELF_TEST_REALTIME_REFUSAL

            if self._self_test_stopping:
                return "DropBot controller is stopping"

            reason = self_test_request_refusal(request)

            if reason:
                return reason

            cancel = threading.Event()
            halt = threading.Event()
            thread = threading.Thread(
                target=self._run_self_tests,
                args=(request, proxy, cancel, halt),
                name="dropbot-self-test",
                daemon=True,
            )
            self._self_test_run_id = request.run_id
            self._self_test_cancel = cancel
            self._self_test_halt = halt
            self._self_test_stop_reason = ""

            try:
                thread.start()
            except Exception:
                self._self_test_run_id = ""
                self._self_test_cancel = None
                raise

            self._self_test_thread = thread

        return ""

    def on_self_test_abort_request(self, message):
        try:
            request = SelfTestAbortRequest.model_validate_json(
                str(message).strip() or "{}"
            )
        except ValidationError as error:
            logger.warning(f"Invalid self-test abort: {error}")
            return

        with self._self_test_settings_lock:
            with self._self_test_claim:
                run_id = self._self_test_run_id
                cancel = self._self_test_cancel

                if (
                    cancel is None
                    or cancel.is_set()
                    or request.run_id not in ("", run_id)
                ):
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
        with self._self_test_claim:
            run_id = self._self_test_run_id
            connected = self._self_test_connected(self.proxy)
            realtime_mode = self.realtime_mode

        self_test_preflight_publisher.publish(
            {
                "running": bool(run_id),
                "run_id": run_id,
                "error": "" if connected else SELF_TEST_DISCONNECTED_ERROR,
                "realtime_mode": realtime_mode,
                "chip_inserted": app_globals.get(DROPBOT_CHIP_INSERTED_KEY),
            }
        )

    def _run_self_tests(self, request, proxy, cancel, halt):
        finished = {"run_id": request.run_id, "verdicts": {}, "errored": []}
        test_proxy = StoppableProxy(proxy, halt)

        try:
            directory = _results_directory()

            with proxy.signals.signal("shorts-detected").muted():
                for index, name in enumerate(request.tests):
                    if cancel.is_set() or not self._self_test_connected(proxy):
                        break

                    # Channels stay latched while realtime mode is off, and some
                    # tests switch the high voltage on before they clear them.
                    proxy.turn_off_all_channels()

                    progress = {
                        "run_id": request.run_id,
                        "index": index,
                        "total": len(request.tests),
                        "name": name,
                    }
                    self_test_progress_publisher.publish({**progress, "phase": "start"})
                    result = self._run_one_test(test_proxy, directory, progress)
                    finished["verdicts"][name] = result["verdict"]

                    if result["error"]:
                        finished["errored"].append(name)

                    if result["results_path"]:
                        finished["directory"] = str(directory)

                    self_test_result_publisher.publish(result)
                    self_test_progress_publisher.publish(
                        {**progress, "phase": "done", "error": bool(result["error"])}
                    )
        except Exception as error:
            logger.error(
                f"Self-test run {request.run_id} failed: {error}", exc_info=True
            )
            finished["error"] = str(error) or repr(error)
        finally:
            # A stopped test could not restore the state it changed.
            if halt.is_set() and self._self_test_connected(proxy):
                self._turn_off_outputs(proxy)

            self._release_and_finish(proxy, cancel, finished)

    def _turn_off_outputs(self, proxy):
        try:
            proxy.hv_output_enabled = False
            proxy.turn_off_all_channels()
        except Exception as error:
            # Whatever the link raises: the run must still finish.
            logger.error(f"Could not turn the outputs off: {error}", exc_info=True)

    def _run_one_test(self, proxy, directory, progress):
        name = progress["name"]
        started = monotonic()
        verdict = None
        result = {}
        error_text = ""

        try:
            raw = _call_hardware_test(name, proxy)

            if not isinstance(raw, dict):
                raise TypeError(
                    f"{name} returned {type(raw).__name__} instead of a dict"
                )

            verdict = _test_verdict(name, raw)
            result = _json_safe(serialise_test_results(raw))
        except Exception as error:
            logger.error(f"DropBot self-test {name} failed: {error}", exc_info=True)
            error_text = str(error) or repr(error)
            verdict = None

        duration = monotonic() - started
        results_path = _save_result(directory, progress["index"], name, result)

        return {
            "run_id": progress["run_id"],
            "name": name,
            "title": SELF_TEST_TITLES[name],
            "duration": duration,
            "utc_timestamp": datetime.now(UTC).isoformat(),
            "result": result,
            "verdict": verdict,
            "error": error_text,
            "results_path": results_path,
        }

    def _release_and_finish(self, proxy, cancel, finished):
        with self._self_test_settings_lock:
            with self._self_test_claim:
                stop_reason = self._self_test_stop_reason

                if not self._self_test_connected(proxy):
                    stop_reason = "DropBot disconnected during the self-test run"

                finished["cancelled"] = cancel.is_set() or bool(stop_reason)

                if stop_reason:
                    finished["error"] = stop_reason

                self._self_test_cancel = None
                self._self_test_run_id = ""

            try:
                for message in self._self_test_deferred_settings:
                    invoke_class_method(
                        self,
                        "on_change_settings_request",
                        message,
                        topic=CHANGE_SETTINGS,
                    )
            finally:
                self._self_test_deferred_settings.clear()
                self._finish(finished)

    def _finish(self, payload):
        try:
            self_test_finished_publisher.publish(payload)
        except Exception as error:
            logger.error(
                f"Could not publish self-test finished: {error}", exc_info=True
            )

    def cleanup(self):
        with self._self_test_claim:
            self._self_test_stopping = True
            thread = self._self_test_thread

        self._stop_self_test("MicroDrop closed during the self-test run")

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=SELF_TEST_JOIN_TIMEOUT_S)

            if thread.is_alive():
                logger.error("The self-test did not stop in time; check the DropBot")

        super().cleanup()
