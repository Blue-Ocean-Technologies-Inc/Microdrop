# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Active-logger registry + dramatiq actor. The actor receives every
message on the logging topics and routes it to the controller that is
active for the current run (set in start_logging, cleared once the
stopped run's settling delay is over). Mirrors execution/listener.py's
active-step pattern."""

# Standard library imports.
import threading

# Third-party imports.
import dramatiq

# Microdrop package imports.
from device_viewer.consts import CALIBRATION_DATA, DEVICE_VIEWER_MEDIA_CAPTURED
from dropbot_controller.consts import CAPACITANCE_UPDATED
from pluggable_protocol_tree.consts import (
    ELECTRODES_STATE_CHANGE,
    LOGGING_LISTENER_NAME,
    PROTOCOL_LOGGING_DATA_CONTRIBUTION,
    PROTOCOL_LOGGING_METADATA_CONTRIBUTION,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

_active = None
_lock = threading.Lock()


def set_active_logger(controller) -> None:
    """Register the controller that receives the current run's logging messages."""
    global _active
    with _lock:
        _active = controller


def clear_active_logger() -> None:
    """Unregister the active logger (called when a run's settling ends)."""
    global _active
    with _lock:
        _active = None


def get_active_logger():
    """Return the active logging controller, or None when no run is logging."""
    with _lock:
        return _active


def route_to_active_logger(topic: str, payload) -> None:
    sink = get_active_logger()
    if sink is None:
        return
    try:
        if topic == CAPACITANCE_UPDATED:
            sink.on_capacitance(payload)
        elif topic == ELECTRODES_STATE_CHANGE:
            sink.on_actuation(payload)
        elif topic == DEVICE_VIEWER_MEDIA_CAPTURED:
            sink.on_media(payload)
        elif topic == CALIBRATION_DATA:
            sink.on_calibration(payload)
        elif topic == PROTOCOL_LOGGING_METADATA_CONTRIBUTION:
            sink.on_metadata_contribution(payload)
        elif topic == PROTOCOL_LOGGING_DATA_CONTRIBUTION:
            sink.on_data_contribution(payload)
    except Exception as e:  # pragma: no cover - defensive
        logger.error(f"logging route failed for {topic}: {e}", exc_info=True)


@dramatiq.actor(actor_name=LOGGING_LISTENER_NAME, queue_name="default")
def logging_listener(message: str, topic: str, timestamp: float = None) -> None:
    route_to_active_logger(topic, message)
