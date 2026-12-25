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
from datetime import datetime

# Third-party imports.
import numpy as np

# Enthought library imports.
from traits.api import Dict, HasTraits, Instance, Str, provides

# Microdrop package imports.
from device_viewer.consts import user_disabled_channels_mirror
from electrode_controller.consts import (
    ELECTRODES_STATE_APPLIED,
    ElectrodeChannelsRequest,
)
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Local imports.
from ..consts import LAST_CHANNEL_STATES_REQUESTED_KEY, NUM_ELECTRODES
from ..interfaces.i_opendrop_control_mixin_service import IOpenDropControlMixinService

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()


@provides(IOpenDropControlMixinService)
class OpenDropElectrodesMixinService(HasTraits):
    id = Str("opendrop_electrodes_mixin_service")
    name = Str("OpenDrop Electrodes Mixin")

    message_context = Dict

    #: When the newest request handled so far was sent; read and set only under
    #: the proxy's transaction lock.
    _newest_handled_at = Instance(datetime, args=(1, 1, 1))

    def on_electrodes_state_change_request(self, message):
        """Drive exactly the requested channels, minus the user-disabled ones.

        Publishes ELECTRODES_STATE_APPLIED (the number of channels switched
        on, as the DropBot does) only once the board has answered the write.
        With realtime mode off the request is only remembered for when it
        turns on, so it gets no ack; a clear-all is written and acked anyway.
        """
        proxy = self.proxy

        if proxy is None:
            logger.warning(
                "OpenDrop not connected: ignoring electrode state change request."
            )
            return

        if not self.message_context:
            self.message_context = {"max_channels": NUM_ELECTRODES}

        # Validate message
        model = ElectrodeChannelsRequest.model_validate_json(
            message,
            context=self.message_context,
        )

        channels_to_actuate = user_disabled_channels_mirror.drop_from(
            model.channels, "OpenDrop actuation"
        )
        channel_mask = np.zeros(NUM_ELECTRODES, dtype=bool)
        if channels_to_actuate is not None:
            channel_mask[channels_to_actuate] = True

        active_channels = int(channel_mask.sum())

        # Held across the write, so the frame acknowledged below carries this
        # request's channels and not those of a concurrent one.
        with proxy.transaction_lock:
            if self.proxy is not proxy:
                logger.warning(
                    "OpenDrop disconnected: ignoring electrode state change request."
                )
                return

            # Requests queue on the lock, which does not keep their order. Skip
            # one only when a newer one is through: while that still waits, a
            # clear-all here must be written and acked, and the newer request
            # may yet turn out invalid.
            if message.timestamp_dt < self._newest_handled_at:
                logger.debug(
                    "OpenDrop electrode update skipped: a newer one is applied"
                )
                return

            self._newest_handled_at = message.timestamp_dt
            app_globals[LAST_CHANNEL_STATES_REQUESTED_KEY] = str(message)
            proxy.selected_channels = channel_mask

            if model.channels and not self.realtime_mode:
                logger.info(
                    f"OpenDrop realtime mode is off: {active_channels} active "
                    f"channels remembered, not written"
                )
                return

            proxy.state_of_channels = channel_mask
            telemetry = self._push_state_to_device(force=True)

        if telemetry is None:
            logger.warning(
                f"OpenDrop electrode update not applied "
                f"({active_channels} active requested): the board did not answer"
            )
            return

        logger.info(
            f"OpenDrop electrode update applied: "
            f"{active_channels}/{NUM_ELECTRODES} active"
        )
        publish_message(topic=ELECTRODES_STATE_APPLIED, message=str(active_channels))
