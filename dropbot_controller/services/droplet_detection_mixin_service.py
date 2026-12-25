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
import time
from contextlib import contextmanager
from typing import Generator, Optional

# Third-party imports.
import numpy as np
import pandas as pd

# Enthought library imports.
from traits.api import Float, HasTraits, Int, List, Str, provides

# Microdrop package imports.
from device_viewer.consts import user_disabled_channels_mirror
from dropbot_controller.consts import (
    DROPLET_DETECTION_FREQUENCY,
    DROPLETS_DETECTED,
    REALTIME_MODE_UPDATED,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_dropbot_serial_proxy import DramatiqDropbotSerialProxy
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.pandas_helpers import map_series_to_array

# Local imports.
from ..interfaces.i_dropbot_control_mixin_service import IDropbotControlMixinService

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Reads of the board's state before a restore counts as failed.
STATE_READ_ATTEMPTS = 3

# --- Constants ---
PF_SCALE_FACTOR = 1e12  # Scale capacitances to picoFarads


# --- Data Structures ---
class DetectionResult(HasTraits):
    """A structured data class for droplet detection results."""

    detected_channels = List(Int)
    error = Str("")


# --- Main Service Class ---
@provides(IDropbotControlMixinService)
class DropletDetectionMixinService(HasTraits):
    """
    Provides droplet detection by safely managing hardware state.
    """

    id = Str("droplet_detection_mixin_service")
    name = Str("Droplet Detection Mixin Service")

    _detection_timeout = Float(10.0)  # seconds
    _max_detection_retries = Int(2)

    # --------------------------------------------------------------------------
    # IDropbotControlMixinService Interface
    # --------------------------------------------------------------------------
    def on_detect_droplets_request(self, channels_json_str: str):
        """Handle a droplet detection request."""
        try:
            # Check for a valid hardware proxy connection
            if not hasattr(self, "proxy") or not self.proxy:
                self._publish_detection_response(
                    error_message="Dropbot proxy not available."
                )
                return

            channels = json.loads(channels_json_str) if channels_json_str else []
            channels = self._enabled_channels(channels)

            # Not "scan everything": every requested channel is disabled.
            if not channels:
                self._publish_detection_response(detected_channels=[])

                return

            result = self._perform_safe_droplet_detection(channels)
            self._publish_detection_response(
                detected_channels=result.detected_channels, error_message=result.error
            )
        except json.JSONDecodeError:
            self._publish_detection_response(error_message="Invalid JSON in request.")
        except Exception as e:
            logger.error(
                f"Critical error during droplet detection request: {e}", exc_info=True
            )
            self._publish_detection_response(error_message=f"Critical error: {str(e)}")

    # --------------------------------------------------------------------------
    # Core Detection Logic
    # --------------------------------------------------------------------------
    def _perform_safe_droplet_detection(self, channels: list[int]) -> DetectionResult:
        """Orchestrate droplet detection with a retry mechanism."""
        last_error: Optional[Exception] = None
        total_attempts = self._max_detection_retries + 1

        with self._detection_context(self.proxy) as proxy:
            for attempt in range(total_attempts):
                try:
                    logger.debug(
                        f"Droplet detection attempt {attempt + 1}/{total_attempts}"
                    )

                    detected = self._execute_detection_steps(proxy, channels)

                    return DetectionResult(detected_channels=detected)

                except Exception as e:
                    last_error = e
                    logger.warning(f"Attempt {attempt + 1} failed: {e}")
                    if attempt < self._max_detection_retries:
                        time.sleep(1)  # Wait before retrying

        error_message = (
            f"All {total_attempts} detection attempts failed. Last error: {last_error}"
        )
        logger.error(error_message)
        return DetectionResult(error=error_message)

    def _execute_detection_steps(
        self, proxy: "DramatiqDropbotSerialProxy", channels: list[int]
    ) -> list[int]:
        """Run the sequence of operations to detect droplets."""
        frequency = proxy.frequency
        if frequency > DROPLET_DETECTION_FREQUENCY:
            proxy.update_state(frequency=DROPLET_DETECTION_FREQUENCY)
            time.sleep(0.05)  # Allow settings to settle

        capacitances_array = self._get_capacitances(proxy, channels)

        if frequency > DROPLET_DETECTION_FREQUENCY:
            proxy.update_state(frequency=frequency)

        # normalized_caps, threshold_factor = self._normalize_capacitances(
        #     proxy, capacitances_array
        # )

        channels_with_drops = self._find_channels_above_threshold(
            capacitances_array, threshold=self.preferences.droplet_detection_capacitance
        )

        if not channels_with_drops:
            logger.info("No droplets were detected.")
        return channels_with_drops

    # --------------------------------------------------------------------------
    # Helper Methods
    # --------------------------------------------------------------------------

    def _enabled_channels(self, channels):
        """Return ``channels`` (every channel when empty) without the
        user-disabled ones and those the hardware mask disables."""
        with self.proxy.transaction_lock:
            number_of_channels = self.proxy.number_of_channels
            mask = np.array(self.proxy.disabled_channels_mask)

        return user_disabled_channels_mirror.drop_from(
            channels or range(number_of_channels),
            "DropBot droplet detection",
            also_disabled=np.flatnonzero(mask).tolist(),
        )

    @contextmanager
    def _detection_context(
        self,
        proxy,
    ) -> Generator["DramatiqDropbotSerialProxy", None, None]:
        """
        A context manager to safely set and restore hardware state for detection.

        Temporarily applies detection-specific voltage and frequency settings
        and restores the original state afterwards, even if detection fails.

        With realtime mode off, the channels last selected are still latched in
        the firmware, so they are cleared before the high voltage comes on, and
        stay cleared. If the state cannot be read or the clear raises, the high
        voltage is never enabled. Nor is it when the board has switched it off
        under realtime mode (a halt): that turns realtime mode off and raises.
        """
        # One lock hold throughout: realtime mode must not change between the
        # check, the clear and the restore.
        with proxy.transaction_lock:
            original_state = proxy.state
            high_voltage_enabled = self._high_voltage_enabled(original_state)
            logger.debug(f"Storing original state:\n {original_state}")

            if not self.realtime_mode:
                proxy.turn_off_all_channels()

            elif not high_voltage_enabled:
                self._turn_realtime_mode_off()

                raise RuntimeError(
                    "The DropBot has switched its high voltage off, so droplets "
                    "were not detected and realtime mode was turned off"
                )

            try:
                detection_state = {
                    "hv_output_selected": True,
                    "frequency": DROPLET_DETECTION_FREQUENCY,
                }

                # Under realtime mode the output is on already. It is not
                # written: the board can halt by itself at any moment, and that
                # must not be undone.
                if not self.realtime_mode:
                    detection_state["hv_output_enabled"] = True

                proxy.update_state(**detection_state)

                # proxy.frequency = DROPLET_DETECTION_FREQUENCY
                # also turns on HV unlike update_state(voltage=num):
                # proxy.voltage = DROPLET_DETECTION_VOLTAGE
                logger.info(
                    f"Set detection state: F={proxy.frequency}Hz, V={proxy.voltage}V"
                )
                time.sleep(0.05)  # Allow settings to settle
                yield proxy

            finally:
                self._restore_state(proxy, original_state)

    def _restore_state(self, proxy, original_state):
        """Write ``original_state`` back, with the high voltage off unless
        realtime mode is on.

        Under realtime mode the output is left as the board has it, never
        written: a halt during the scan must not be undone. Raises unless it
        then reads back on under realtime mode and off otherwise, after
        switching the output and realtime mode off.
        """
        target_state = original_state.copy()

        if self.realtime_mode:
            del target_state["hv_output_enabled"]
        else:
            target_state["hv_output_enabled"] = False

        try:
            proxy.state = target_state
            self._confirm_high_voltage(proxy, self.realtime_mode)
            logger.info("Restored the DropBot state")

        except Exception as restore_error:
            logger.error(f"Could not restore the DropBot state: {restore_error}")

            try:
                # With the frequency: the detection's own must not stay behind
                # for the next actuation.
                proxy.update_state(
                    hv_output_enabled=False, frequency=original_state["frequency"]
                )
                self._confirm_high_voltage(proxy, False)
                outcome = "the high voltage output was switched off"

            except Exception as switch_off_error:
                logger.error(f"Could not switch off the output: {switch_off_error}")
                outcome = "the high voltage output may still be on"

            # Realtime mode must not read True over an output that is off.
            if self.realtime_mode:
                self._turn_realtime_mode_off()

            raise RuntimeError(
                f"DropBot state not restored after detection, {outcome}: "
                f"{restore_error}"
            ) from restore_error

    def _turn_realtime_mode_off(self):
        """Match realtime mode to a high voltage output that is already off."""
        self.realtime_mode = False
        publish_message(topic=REALTIME_MODE_UPDATED, message="False")

    @staticmethod
    def _high_voltage_enabled(state):
        """Whether ``state`` has the high voltage output on. Raises for the
        empty state the driver returns when it cannot parse the reply."""
        if "hv_output_enabled" not in state:
            raise RuntimeError("Could not read the DropBot state")

        return bool(state["hv_output_enabled"])

    def _confirm_high_voltage(self, proxy, enabled):
        """Raise unless the board reports its high voltage output as ``enabled``.

        An unreadable reply is asked for again: one garbled reply must not stop
        a protocol whose output is fine. A silent board is not: each read waits
        15 s with the lock held, which a request to switch off needs.
        """
        for attempts_left in reversed(range(STATE_READ_ATTEMPTS)):
            try:
                state = proxy.state
                high_voltage_enabled = self._high_voltage_enabled(state)
                break

            except TimeoutError:
                raise

            except Exception as read_error:
                if not attempts_left:
                    raise

                logger.warning(f"DropBot state not read, trying again: {read_error}")

        if high_voltage_enabled != bool(enabled):
            raise RuntimeError(f"High voltage output did not read back as {enabled}")

        logger.debug(f"State read back:\n {state}")

    @staticmethod
    def _get_capacitances(
        proxy: "DramatiqDropbotSerialProxy", channels: list[int]
    ) -> np.ndarray:
        """Measure and scale capacitances from the hardware."""
        with proxy.transaction_lock:
            raw_capacitances = proxy.channel_capacitances(channels)
            capacitances = pd.Series(raw_capacitances, index=channels)

        logger.debug(f"Capacitances (pF): {capacitances * PF_SCALE_FACTOR}")
        return map_series_to_array(capacitances)

    # @staticmethod
    # def _normalize_capacitances(
    #     proxy: 'DramatiqDropbotSerialProxy', capacitances: np.ndarray
    # ) -> Tuple[np.ndarray, float]:
    #     """Normalize capacitances by electrode area if available."""
    #
    #     # check if channel areas are set globally
    #
    #     microdrop_globals = get_redis_hash_proxy(
    #         redis_client=dramatiq.get_broker().client,
    #         hash_name=APP_GLOBALS_REDIS_HASH,
    #     )
    #     channel_areas_dict = microdrop_globals.get("channel_electrode_areas")
    #
    #     if not channel_areas_dict:
    #         logger.warning("No electrode areas found. Using raw capacitance.")
    #         return (
    #             capacitances,
    #             DROPLET_DETECTION_CAPACITANCE_THRESHOLD_FACTOR_NO_AREA_NORMALIZATION,
    #         )
    #
    #     logger.debug("Normalizing capacitances by electrode area.")
    #
    #     # preparing channel areas to put through model and get channel-props
    #     # array: keys need to be ints.
    #     channel_areas = {int(k): v for k, v in channel_areas_dict.items()}
    #
    #     model = DropbotChannelsPropertiesModel(
    #         num_available_channels=proxy.number_of_channels,
    #         property_dtype=float,
    #         channels_properties_dict=channel_areas,
    #     )
    #
    #     # Use np.divide to handle division by zero gracefully if any area is 0
    #     normalized_caps = np.divide(
    #         capacitances, model.channels_properties_array,
    #         out=np.full_like(capacitances, np.nan),
    #         where=model.channels_properties_array != 0,
    #     )
    #     return normalized_caps, DROPLET_DETECTION_CAPACITANCE_THRESHOLD_FACTOR

    @staticmethod
    def _find_channels_above_threshold(
        capacitances: np.ndarray, threshold: float
    ) -> list[int]:
        """Identify channels where capacitance exceeds a dynamic threshold."""
        if np.all(np.isnan(capacitances)):
            logger.warning("All capacitance values are NaN.")
            return []

        # min_capacitance = np.nanmin(capacitances)
        # threshold = min_capacitance * threshold_factor

        # logger.info(
        #     f"droplet detect threshold is: {threshold} = "
        #     f"{threshold_factor} * {min_capacitance}"
        # )

        # convert pF to F since device caps are in F.
        threshold /= PF_SCALE_FACTOR
        liquid_channels = np.where(
            (capacitances > threshold) & (~np.isnan(capacitances))
        )[0]

        liquid_channels = liquid_channels.tolist()

        logger.info(
            f"Detected liquid in channels: {liquid_channels} "
            f"with threshold {threshold * PF_SCALE_FACTOR} pF"
        )
        return liquid_channels

    @staticmethod
    def _publish_detection_response(
        detected_channels: Optional[list[int]] = None,
        error_message: Optional[str] = None,
    ):
        """Publish the droplet detection result (success or failure)."""
        is_success = not error_message

        response = {
            "success": is_success,
            "detected_channels": detected_channels or [],
            "error": error_message or "",
        }

        publish_message(topic=DROPLETS_DETECTED, message=json.dumps(response))
        log_msg = (
            f"Published detection result: Success={is_success}, "
            f"Channels={response['detected_channels']}"
        )
        logger.debug(log_msg)
