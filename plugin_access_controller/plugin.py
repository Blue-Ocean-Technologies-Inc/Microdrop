# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Envisage plugin for local private-channel access verification.

Runs alongside every plugin-management GUI so frontend-only launches can verify
local channel credentials independently. Remote-join enforcement is out of
scope for this version: foreign ``environment_id`` requests and snapshots are
ignored, and join mode shares no access state between installations.
"""

# Enthought library imports.
from envisage.api import Plugin
from traits.api import Instance, List

# Microdrop package imports.
from message_router.consts import ACTOR_TOPIC_ROUTES

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    generate_class_method_dramatiq_listener_actor,
    unregister_dramatiq_listener_actor,
)
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

# Local imports.
from .consts import ACTOR_TOPIC_DICT, LISTENER_ACTOR_NAME, PLUGIN_ID, PKG_name
from .controller import PluginAccessController

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class PluginAccessControllerPlugin(Plugin):
    """Host-bound backend plugin verifying private-channel plugin access."""

    id = PLUGIN_ID
    name = f"{PKG_name} Plugin"

    #: Contributes access request/signal topic routes to the message router.
    actor_topic_routing = List([ACTOR_TOPIC_DICT], contributes_to=ACTOR_TOPIC_ROUTES)

    #: Controller handling Dramatiq messages, probing, and periodic re-checks.
    controller = Instance(PluginAccessController)

    def _controller_default(self):
        return PluginAccessController()

    def start(self):
        """Register the Dramatiq listener actor and start access monitoring."""
        super().start()
        unregister_dramatiq_listener_actor(LISTENER_ACTOR_NAME)
        generate_class_method_dramatiq_listener_actor(
            listener_name=LISTENER_ACTOR_NAME,
            class_method=self.controller.handle_message,
            listener_queue=SESSION_LISTENER_QUEUE,
        )
        self.controller.start()

    def stop(self):
        """Stop periodic re-checks and unregister the Dramatiq listener actor."""
        self.controller.stop()
        unregister_dramatiq_listener_actor(LISTENER_ACTOR_NAME)
        super().stop()
