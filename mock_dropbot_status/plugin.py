# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Enthought library imports.
from traits.api import Any, List

# Microdrop package imports.
from template_status_and_controls.base_plugin import BaseStatusPlugin
from user_help_plugin.consts import TUTORIAL_ORDER_START, TUTORIALS, TutorialEntry

# Local imports.
from .consts import (
    ACTOR_TOPIC_DICT,
    PKG,
    PRACTISE_WITHOUT_DROPBOT_TUTORIAL_HTML_PATH,
    PKG_name,
    listener_name,
)


class MockDropbotStatusPlugin(BaseStatusPlugin):
    """Envisage plugin for MockDropBot status dock pane."""

    id = PKG + ".plugin"
    name = f"{PKG_name} Plugin"

    tutorials = List(contributes_to=TUTORIALS)

    def _get_dock_pane_class(self):
        from .dock_pane import MockDropbotStatusDockPane

        return MockDropbotStatusDockPane

    def _get_actor_topic_dict(self) -> dict:
        return ACTOR_TOPIC_DICT

    def _tutorials_default(self):
        return [
            TutorialEntry(
                title="Practise without a DropBot",
                path=PRACTISE_WITHOUT_DROPBOT_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_START + 20,
            )
        ]

    #: The status model and its message listener, made at start: the
    #: listener's routes are registered at launch, so it must exist before
    #: any routed message arrives, not wait for the pane, which shows them.
    status_model = Any()
    message_handler = Any()

    def start(self):
        """Make the Qt-free status model and its message listener."""
        from .message_handler import MockDropbotMessageHandler
        from .model import MockDropbotStatusModel

        self.status_model = MockDropbotStatusModel()
        self.message_handler = MockDropbotMessageHandler(
            model=self.status_model,
            name=listener_name,
        )

    def stop(self):
        """Release the message listener, so a restart can register it anew."""

        if self.message_handler is not None:
            self.message_handler.teardown()
            self.message_handler = None
