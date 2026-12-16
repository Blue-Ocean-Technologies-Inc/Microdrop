# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# library imports

# Third-party imports.
import numpy as np
from pydantic import ValidationError

# Enthought library imports.
from traits.api import Dict, HasTraits, Int, Str, provides

# Microdrop package imports.
from dropbot_controller.interfaces.i_dropbot_control_mixin_service import (
    IDropbotControlMixinService,
)

# Local imports.
from ..consts import disabled_channels_changed_publisher
from ..models import ElectrodeChannelsRequest

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


@provides(IDropbotControlMixinService)
class ElectrodeDisableMixinService(HasTraits):
    """
    A mixin class that adds methods to disable/enable electrode channels on a dropbot.

    When channels are disabled, the dropbot will refuse to actuate them. This is useful
    for marking bad electrodes that should never be actuated.

    We assume that the base dropbot_controller plugin has been loaded with all of its
    services. So we should have access to the dropbot proxy object here, per the
    IDropbotControllerBase.
    """

    id = Str("electrode_disable_mixin_service")
    name = Str("Electrode disable Mixin")
    message_context = Dict(
        Str, Int, desc="Context for message validation. Max channels index for instance"
    )

    ###################### Methods to Expose #########################

    def on_electrodes_disable_request(self, message: str):
        try:
            if not hasattr(self, "proxy") or self.proxy is None:
                logger.error("Proxy not available for electrode disable request")
                return

            with self.proxy.transaction_lock:
                if not self.message_context:
                    self.message_context = {
                        "max_channels": self.proxy.number_of_channels
                    }

                # Validate message
                model = ElectrodeChannelsRequest.model_validate_json(
                    message,
                    context=self.message_context,
                )

                disabled_channels = list(model.channels)

                # Build the mask as a numpy array of the proxy's channel count
                num_channels = self.proxy.number_of_channels
                mask = np.zeros(num_channels, dtype=int)
                mask[disabled_channels] = 1

                self.proxy.disabled_channels_mask = mask
                disabled_channels_changed_publisher.publish(set(disabled_channels))

                logger.info(
                    f"Disabled channels mask updated: {len(disabled_channels)} "
                    f"channels disabled: {disabled_channels}"
                )

        except ValidationError as e:
            logger.error(
                "Disabled channels message should be list of int between 0 and "
                f"{self.message_context.get('max_channels', '?')}: {e}",
                exc_info=True,
            )
        except Exception as e:
            logger.error(
                f"Error processing electrode disable request: {e}", exc_info=True
            )
