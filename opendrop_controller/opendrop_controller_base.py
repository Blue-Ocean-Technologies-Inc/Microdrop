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
from datetime import datetime
from threading import Lock

# Third-party imports.
import dramatiq

# Enthought library imports.
from traits.api import Any, Bool, Instance, Int, List, Str, provides

# Microdrop package imports.
from dropbot_controller.consts import START_DEVICE_MONITORING
from electrode_controller.consts import ELECTRODES_STATE_CHANGE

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
    CHANGE_SETTINGS,
    OPENDROP_BOARD_INFO,
    OPENDROP_CONNECTED,
    OPENDROP_DISCONNECTED,
    OPENDROP_FEEDBACK_UPDATED,
    OPENDROP_TEMPERATURES_UPDATED,
    PKG,
    REALTIME_MODE_UPDATED,
    RETRY_CONNECTION,
)
from .interfaces.i_opendrop_controller_base import IOpenDropControllerBase
from .opendrop_serial_proxy import OpenDropSerialProxy
from .preferences import OpenDropPreferences

# Logger import.
from logger.logger_service import get_logger

try:
    import serial
except ImportError:
    serial = None

logger = get_logger(__name__, level="INFO")


@provides(IOpenDropControllerBase)
class OpenDropControllerBase(RealtimeModeMixin):
    proxy = Instance(OpenDropSerialProxy)
    opendrop_connection_active = Bool(False)
    preferences = Instance(OpenDropPreferences)
    board_id = Int(-1)
    feedback_enabled = Bool(False)
    set_temperatures = List(Int, value=[25, 25, 25], minlen=3, maxlen=3)

    dramatiq_listener_actor = Instance(dramatiq.Actor)
    listener_name = Str(f"{PKG}_listener")
    timestamps = Instance(dict, args=())
    #: Guards ``timestamps`` across the worker threads. ``Instance(Lock)`` is
    #: rejected on the Pi's Python 3.12, hence ``Any`` with a default.
    timestamps_lock = Any()

    def _timestamps_lock_default(self):
        return Lock()

    def __del__(self):
        self.cleanup()

    def cleanup(self):
        if self.proxy is not None:
            try:
                self.proxy.close()
            except Exception as exc:
                logger.warning(f"Error closing OpenDrop proxy during cleanup: {exc}")
        self.proxy = None
        self.opendrop_connection_active = False

    def listener_actor_routine(
        self, timestamped_message: TimestampedMessage, topic: str
    ):
        topics_tree = topic.split("/")
        if len(topics_tree) < 3:
            return

        primary_sub_topic = topics_tree[1]
        specific_sub_topic = topics_tree[-1]
        requested_method = None

        if topic == OPENDROP_CONNECTED:
            self.opendrop_connection_active = True
            requested_method = f"on_{specific_sub_topic}_signal"

        elif topic == OPENDROP_DISCONNECTED:
            self.opendrop_connection_active = False
            requested_method = f"on_{specific_sub_topic}_signal"

        elif topic in {START_DEVICE_MONITORING, RETRY_CONNECTION, CHANGE_SETTINGS}:
            requested_method = f"on_{specific_sub_topic}_request"

        elif primary_sub_topic == "requests":
            if self.opendrop_connection_active:
                requested_method = f"on_{specific_sub_topic}_request"
            else:
                logger.warning(
                    f"Request for '{specific_sub_topic}' denied: "
                    "OpenDrop is disconnected."
                )

        if requested_method:
            # The electrode handler orders its own requests, once valid: here
            # an older clear-all would be lost to a newer request that fails.
            if topic != ELECTRODES_STATE_CHANGE:
                with self.timestamps_lock:
                    if (
                        self.timestamps.get(topic, datetime.min)
                        > timestamped_message.timestamp_dt
                    ):
                        return

                    self.timestamps[topic] = timestamped_message.timestamp_dt

            invoke_class_method(
                self, requested_method, timestamped_message, topic=topic
            )

    def traits_init(self):
        logger.info("Starting OpenDropController listener")
        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=self.listener_name,
            class_method=self.listener_actor_routine,
        )
        self.feedback_enabled = (
            bool(self.preferences.feedback_enabled) if self.preferences else False
        )
        if self.preferences:
            self.set_temperatures = [
                int(self.preferences.temperature_1),
                int(self.preferences.temperature_2),
                int(self.preferences.temperature_3),
            ]

    def _publish_connected(self):
        publish_message(topic=OPENDROP_CONNECTED, message="True")

    def _publish_disconnected(self):
        publish_message(topic=OPENDROP_DISCONNECTED, message="True")

    def _publish_realtime_mode(self):
        value = "True" if self.realtime_mode else "False"
        publish_message(topic=REALTIME_MODE_UPDATED, message=value)

    def _publish_telemetry(self, telemetry: dict):
        temperatures = {
            "t1": telemetry.get("temperature_1"),
            "t2": telemetry.get("temperature_2"),
            "t3": telemetry.get("temperature_3"),
        }
        publish_message(
            topic=OPENDROP_TEMPERATURES_UPDATED, message=json.dumps(temperatures)
        )

        feedback_active = (
            int(telemetry.get("feedback_mask", []).sum())
            if telemetry.get("feedback_mask") is not None
            else 0
        )
        publish_message(
            topic=OPENDROP_FEEDBACK_UPDATED,
            message=json.dumps({"active_channels": feedback_active}),
        )

        board_id = telemetry.get("board_id")
        if board_id is not None:
            self.board_id = int(board_id)
            publish_message(
                topic=OPENDROP_BOARD_INFO,
                message=json.dumps({"board_id": self.board_id}),
            )

    def _push_state_to_device(self, force: bool = False):
        if self.proxy is None:
            return None
        if (not force) and (not self.realtime_mode):
            return None

        try:
            telemetry = self.proxy.write_state(
                feedback_enabled=self.feedback_enabled,
                temperatures_c=self.set_temperatures,
                read_timeout_ms=int(self.preferences.read_timeout_ms),
            )
        except OSError as e:
            logger.warning(
                "OpenDrop device disconnected (OSError errno=%s).",
                getattr(e, "errno", e),
            )
            self.on_disconnected_signal("")
            return None
        except Exception as e:
            if serial is not None and isinstance(e, serial.SerialException):
                logger.warning("OpenDrop device disconnected (SerialException: %s).", e)
                self.on_disconnected_signal("")
                return None
            raise

        if not telemetry.get("connected", False):
            logger.warning("OpenDrop response timeout/disconnect detected.")
            self._publish_disconnected()
            self.on_disconnected_signal("")
            return None

        telemetry["feedback_mask"] = self.proxy.state_of_channels

        self._publish_telemetry(telemetry)
        return telemetry

    def on_connected_signal(self, message):
        if not self.opendrop_connection_active:
            self.opendrop_connection_active = True
            self.opendrop_connection_active = True

    def on_disconnected_signal(self, message):
        self.opendrop_connection_active = False
        self.realtime_mode = False

        if self.proxy is not None:
            try:
                self.proxy.close()
            except Exception:
                pass
            self.proxy = None
