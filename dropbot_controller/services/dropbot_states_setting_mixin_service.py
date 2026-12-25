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

# Enthought library imports.
from traits.api import Float, Str, provides

# Microdrop package imports.
from electrode_controller.consts import LAST_CHANNELS_REQUESTED_KEY
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.realtime_mode_mixin import RealtimeModeMixin

# Local imports.
from ..consts import (
    FREQUENCY_APPLIED,
    HARDWARE_MIN_FREQUENCY,
    HARDWARE_MIN_VOLTAGE,
    REALTIME_MODE_UPDATED,
    VOLTAGE_APPLIED,
)
from ..interfaces.i_dropbot_control_mixin_service import IDropbotControlMixinService

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

app_globals = get_microdrop_redis_globals_manager()


@provides(IDropbotControlMixinService)
class DropbotStatesSettingMixinService(RealtimeModeMixin):
    """
    A mixin Class that adds methods to set states for a dropbot connection and get
    some dropbot information.
    """

    id = Str("dropbot_states_setting_mixin_service")
    name = Str("Dropbot States Setting Mixin")

    # TODO: Get these from a config file
    voltage = Float(30)
    frequency = Float(1000)

    ############################## Methods to Expose ##############################

    @property
    def hardware_max_voltage(self):
        """Maximum voltage supported by the connected DropBot hardware."""
        try:
            with self.proxy.transaction_lock:
                max_voltage = self.proxy.config.max_voltage
        except Exception as e:
            logger.error(e, exc_info=True)
            max_voltage = 140

        return max_voltage

    @property
    def hardware_max_frequency(self):
        """Maximum frequency supported by the connected DropBot hardware."""
        try:
            with self.proxy.transaction_lock:
                max_freq = self.proxy.config.max_frequency
        except Exception as e:
            logger.error(e, exc_info=True)
            max_freq = 10_000

        return max_freq

    def on_set_voltage_request(self, message):
        """Set voltage on the dropbot device.

        Validates against known hardware minimum (from consts) and the
        connected device's max_voltage (from proxy.config).
        """
        try:
            self.voltage = float(message)
            if (
                self.voltage < HARDWARE_MIN_VOLTAGE
                or self.voltage > self.hardware_max_voltage
            ):
                raise ValueError(
                    f"Voltage must be between {HARDWARE_MIN_VOLTAGE} and "
                    f"{self.hardware_max_voltage} V"
                )

            self.preferences.last_voltage = int(self.voltage)

            if not hasattr(self, "proxy") or self.proxy is None:
                logger.error("Proxy not available for voltage setting")
                return

            if self.realtime_mode:
                with self.proxy.transaction_lock:
                    self.proxy.update_state(voltage=self.voltage)
                    logger.info(f"Set voltage to {self.voltage} V")

        except (TimeoutError, RuntimeError) as e:
            logger.error(f"Proxy error setting voltage: {e}")

    def on_protocol_set_voltage_request(self, message):
        """Set voltage on the dropbot for protocol-driven writes.

        Symmetric to on_set_voltage_request but bypasses the realtime-mode
        gate and does NOT persist to DropbotPreferences.last_voltage —
        protocol writes are unconditional and transient. Publishes
        VOLTAGE_APPLIED ack on RPC return so the protocol executor's
        wait_for unblocks. On hardware error, the ack is NOT published —
        the executor's wait_for times out and the protocol step fails.
        """
        try:
            v = int(message)
            with self.proxy.transaction_lock:
                self.proxy.update_state(voltage=v)
            publish_message(topic=VOLTAGE_APPLIED, message=str(v))
        except (TimeoutError, RuntimeError) as e:
            logger.error(f"Proxy error setting protocol voltage: {e}")

    def on_set_frequency_request(self, message):
        """Set frequency on the dropbot device.

        Validates against known hardware minimum (from consts) and the
        connected device's max_frequency (from proxy.config).
        """
        try:
            self.frequency = float(message)
            if (
                self.frequency < HARDWARE_MIN_FREQUENCY
                or self.frequency > self.hardware_max_frequency
            ):
                raise ValueError(
                    f"Frequency must be between {HARDWARE_MIN_FREQUENCY} and "
                    f"{self.hardware_max_frequency} Hz"
                )

            self.preferences.last_frequency = int(self.frequency)

            if not hasattr(self, "proxy") or self.proxy is None:
                logger.error("Proxy not available for frequency setting")
                return

            if self.realtime_mode:
                with self.proxy.transaction_lock:
                    self.proxy.update_state(frequency=self.frequency)
                    logger.info(f"Set frequency to {self.frequency} Hz")

        except (TimeoutError, RuntimeError) as e:
            logger.error(f"Proxy error setting frequency: {e}")

    def on_protocol_set_frequency_request(self, message):
        """Set frequency on the dropbot for protocol-driven writes.

        Symmetric to on_set_frequency_request but bypasses the realtime-mode
        gate and does NOT persist to DropbotPreferences.last_frequency.
        Publishes FREQUENCY_APPLIED ack on RPC return. On hardware error,
        the ack is NOT published — the executor's wait_for times out and
        the protocol step fails.
        """
        try:
            v = int(message)
            with self.proxy.transaction_lock:
                self.proxy.update_state(frequency=v)
            publish_message(topic=FREQUENCY_APPLIED, message=str(v))
        except (TimeoutError, RuntimeError) as e:
            logger.error(f"Proxy error setting protocol frequency: {e}")

    def on_set_realtime_mode_request(self, message):
        """
        Method to set the realtime mode on the dropbot device.

        Turning it on first clears the channels still latched in the firmware;
        the frontend sends its current selection on REALTIME_MODE_UPDATED.
        """
        try:
            if not hasattr(self, "proxy") or self.proxy is None:
                logger.error("Proxy not available for realtime mode setting")
                return

            with self.proxy.transaction_lock:
                if message == "True":
                    # Only once the board has applied it: a failed update
                    # must not leave the key reading True over a dead HV.
                    try:
                        # Not when already on: panes echo the request back,
                        # by when the current selection may be applied.
                        if not self.realtime_mode:
                            self._clear_latched_channels()

                        self.proxy.update_state(
                            hv_output_selected=True,
                            hv_output_enabled=True,
                        )

                    except Exception:
                        # Publish off so a pane that flipped its toggle on
                        # optimistically reverts; the outer handler logs.
                        self.realtime_mode = False
                        publish_message(topic=REALTIME_MODE_UPDATED, message="False")

                        raise

                    self.realtime_mode = True
                    publish_message(topic=REALTIME_MODE_UPDATED, message="True")
                else:
                    self.realtime_mode = False
                    self.proxy.update_state(hv_output_enabled=False)
                    publish_message(topic=REALTIME_MODE_UPDATED, message="False")
                logger.info(f"Set realtime mode to {self.realtime_mode}")

        except (TimeoutError, RuntimeError) as e:
            logger.error(f"Proxy error setting realtime mode: {e}")
        except Exception as e:
            logger.error(f"Error setting realtime mode: {e}")

    ############################## Protected methods ##############################

    def _clear_latched_channels(self):
        """Turn every channel off, and forget the last request so that a halt's
        channel refresh cannot replay it. Raises if the board does not answer:
        the caller must then leave the high voltage off."""
        self.proxy.turn_off_all_channels()
        app_globals[LAST_CHANNELS_REQUESTED_KEY] = json.dumps({"channels": []})
