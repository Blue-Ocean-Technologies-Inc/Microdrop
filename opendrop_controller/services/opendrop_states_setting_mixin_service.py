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
import numpy as np

# Enthought library imports.
from traits.api import HasTraits, Str, provides

# Microdrop package imports.
from device_viewer.consts import user_disabled_channels_mirror
from dropbot_controller.consts import (
    FREQUENCY_APPLIED,
    SETPOINT_NOT_CONTROLLED,
    VOLTAGE_APPLIED,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Local imports.
from ..consts import NUM_ELECTRODES
from ..interfaces.i_opendrop_control_mixin_service import IOpenDropControlMixinService

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


@provides(IOpenDropControlMixinService)
class OpenDropStatesSettingMixinService(HasTraits):
    id = Str("opendrop_states_setting_mixin_service")
    name = Str("OpenDrop States Setting Mixin")

    def on_set_realtime_mode_request(self, message):
        desired = str(message) == "True"

        # Realtime turns on only once the board has taken the state: a
        # failed write must not leave the key reading True.
        if desired:
            if not self._turn_realtime_mode_on():
                logger.warning("OpenDrop realtime mode stays off: no state reply")

                # Publish off so a pane that flipped its toggle on
                # optimistically reverts.
                self.realtime_mode = False
                self._publish_realtime_mode()

                return

            self._publish_realtime_mode()

        else:
            proxy = self.proxy

            if proxy is None:
                self.realtime_mode = False
                self._publish_realtime_mode()

            else:
                # Held from the mode to the write, so an electrode or realtime
                # request comes wholly before this one or wholly after it.
                with proxy.transaction_lock:
                    self.realtime_mode = False
                    self._publish_realtime_mode()

                    proxy.selected_channels[:] = False
                    proxy.state_of_channels[:] = False
                    self._push_state_to_device(force=True)

        logger.info(f"OpenDrop realtime mode set to {self.realtime_mode}")

    def _turn_realtime_mode_on(self):
        """Write the selected channels, minus the user-disabled ones, and turn
        realtime mode on.

        Returns False when the board does not take them; no channel is then
        left for a later write to switch on.
        """
        proxy = self.proxy

        if proxy is None:
            return False

        # Held until the mode is on, so an electrode request is either part of
        # this write or finds realtime mode on.
        with proxy.transaction_lock:
            if self.proxy is not proxy:
                return False

            # A channel may have been disabled since it was selected.
            channels_to_actuate = user_disabled_channels_mirror.drop_from(
                np.flatnonzero(proxy.selected_channels).tolist(),
                "OpenDrop realtime mode on",
            )
            channel_mask = np.zeros(NUM_ELECTRODES, dtype=bool)
            channel_mask[channels_to_actuate] = True

            proxy.state_of_channels = channel_mask
            telemetry = None

            try:
                telemetry = self._push_state_to_device(force=True)

            finally:
                if telemetry is None:
                    proxy.state_of_channels = np.zeros(NUM_ELECTRODES, dtype=bool)

            if telemetry is None:
                return False

            self.realtime_mode = True

        return True

    def on_protocol_set_voltage_request(self, message):
        """Answer a protocol step's voltage, which is set on the board."""
        self._answer_manual_setpoint(VOLTAGE_APPLIED, f"{message} V")

    def on_protocol_set_frequency_request(self, message):
        """Answer a protocol step's frequency, which is set on the board."""
        self._answer_manual_setpoint(FREQUENCY_APPLIED, f"{message} Hz")

    def _answer_manual_setpoint(self, applied_topic, setpoint):
        """Publish SETPOINT_NOT_CONTROLLED, so the step goes on; without a
        connected board send nothing, so its wait still times out."""
        proxy = self.proxy

        if proxy is None or not proxy.is_connected:
            logger.warning(f"OpenDrop not connected: {setpoint} not acknowledged")
            return

        logger.debug(f"OpenDrop: {setpoint} not applied, it is set on the board")
        publish_message(topic=applied_topic, message=SETPOINT_NOT_CONTROLLED)

    def on_set_feedback_request(self, message):
        self.feedback_enabled = str(message) == "True"
        if self.preferences is not None:
            self.preferences.feedback_enabled = self.feedback_enabled
        self._push_state_to_device(force=True)
        logger.info(f"OpenDrop feedback set to {self.feedback_enabled}")

    def on_set_temperatures_request(self, message):
        payload = json.loads(str(message))
        self.set_temperatures = [
            int(payload.get("t1", self.set_temperatures[0])),
            int(payload.get("t2", self.set_temperatures[1])),
            int(payload.get("t3", self.set_temperatures[2])),
        ]
        if self.preferences is not None:
            self.preferences.temperature_1 = self.set_temperatures[0]
            self.preferences.temperature_2 = self.set_temperatures[1]
            self.preferences.temperature_3 = self.set_temperatures[2]
        self._push_state_to_device(force=True)
        logger.info(f"OpenDrop temperatures updated: {self.set_temperatures}")

    def on_change_settings_request(self, message):
        payload = json.loads(str(message))
        if self.preferences is not None:
            self.preferences.trait_set(**payload)
            self.feedback_enabled = bool(self.preferences.feedback_enabled)
            self.set_temperatures = [
                int(self.preferences.temperature_1),
                int(self.preferences.temperature_2),
                int(self.preferences.temperature_3),
            ]
        self._push_state_to_device(force=True)
        logger.info(f"OpenDrop settings changed: {sorted(payload.keys())}")

    def on_set_temperature_1_request(self, message):
        self.on_set_temperatures_request(json.dumps({"t1": int(message)}))

    def on_set_temperature_2_request(self, message):
        self.on_set_temperatures_request(json.dumps({"t2": int(message)}))

    def on_set_temperature_3_request(self, message):
        self.on_set_temperatures_request(json.dumps({"t3": int(message)}))
