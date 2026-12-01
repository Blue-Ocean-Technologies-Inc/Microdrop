# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A disconnected re-announce (the backend's answer to a joined frontend
resyncing) shows the status pane disconnected, like a real disconnect.
No Redis."""

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    DISCONNECTED_REANNOUNCE,
    PORTABLE_DROPBOT_DISCONNECTED,
)
from portable_dropbot_status_and_controls.message_handlers import (
    message_handler as handler_module,
)
from portable_dropbot_status_and_controls.models.model import (
    PortableDropbotStatusAndControlsModel,
)

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage


def test_frontend_shows_disconnected_on_a_reannounce(request):
    model = PortableDropbotStatusAndControlsModel(connected=True, realtime_mode=True)
    handler = handler_module.PortableDropbotStatusAndControlsMessageHandler(
        model=model, name=f"test_{request.node.name}"
    )

    try:
        handler.listener_actor_routine(
            TimestampedMessage(DISCONNECTED_REANNOUNCE, 1000.0),
            PORTABLE_DROPBOT_DISCONNECTED,
        )
    finally:
        handler.teardown()

    assert model.connected is False
    assert model.realtime_mode is False
