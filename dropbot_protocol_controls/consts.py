# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Package-level constants for dropbot_protocol_controls.

Hardware request/ack topic constants live in dropbot_controller/consts.py
— this plugin imports them. UI/measurement topics like CALIBRATION_DATA
live in device_viewer/consts.py. See PPT-4 spec section 3, "Topic
ownership rationale" for the layering reasoning.
"""

# Microdrop package imports.
from device_viewer.consts import CALIBRATION_DATA

PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

CALIBRATION_LISTENER_ACTOR_NAME = "calibration_data_listener"

# UI round-trip topics for the droplet-check failure dialog. The handler
# publishes _REQUEST when expected != detected; a GUI-side actor shows the
# dialog and publishes _RESPONSE with {"step_uuid", "choice"}.
DROPLET_CHECK_DECISION_REQUEST = "ui/droplet_check/decision_request"
DROPLET_CHECK_DECISION_RESPONSE = "ui/droplet_check/decision_response"
DROPLET_CHECK_DECISION_LISTENER_ACTOR_NAME = "droplet_check_decision_listener"

ACTOR_TOPIC_DICT = {
    CALIBRATION_LISTENER_ACTOR_NAME: [CALIBRATION_DATA],
    DROPLET_CHECK_DECISION_LISTENER_ACTOR_NAME: [DROPLET_CHECK_DECISION_REQUEST],
}

#: Pre-flight check ids of the voltage and frequency columns,
#: ``<column id>:<what>``, the chip's ``chip:<board>``.
PREFLIGHT_DROPBOT_CHECK = "voltage:dropbot"
PREFLIGHT_CHIP_CHECK = "chip:dropbot"
PREFLIGHT_VOLTAGE_LIMITS_CHECK = "voltage:limits"
PREFLIGHT_FREQUENCY_LIMITS_CHECK = "frequency:limits"
# Ids of their own: allowing "set on the board" for good must not silence the
# range warnings of another device.
PREFLIGHT_VOLTAGE_MANUAL_CHECK = "voltage:manual"
PREFLIGHT_FREQUENCY_MANUAL_CHECK = "frequency:manual"
