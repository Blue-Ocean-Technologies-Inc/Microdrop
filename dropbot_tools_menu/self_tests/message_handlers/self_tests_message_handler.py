# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The DropBot hub's plugin-lifetime listener."""

# Enthought library imports.
from traits.api import Event, Instance, Str, Type

# Microdrop package imports.
from dropbot_controller.consts import (
    DropbotSelfTestFinished,
    DropbotSelfTestPreflight,
)
from self_test_hub.message_handlers.hub_message_handler import (
    BaseSelfTestsMessageHandler,
)

# Local imports.
from ...consts import SELF_TEST_LISTENER
from ..models.self_tests_model import DropbotSelfTestHubModel


class DropbotSelfTestsMessageHandler(BaseSelfTestsMessageHandler):
    """Feeds the self-test signals to the plugin's DropbotSelfTestHubModel."""

    model = Instance(DropbotSelfTestHubModel)

    name = Str(SELF_TEST_LISTENER)

    #: Carries the chip and the realtime mode.
    preflight_class = Type(DropbotSelfTestPreflight)

    #: Names the tests that raised instead of answering.
    finished_class = Type(DropbotSelfTestFinished)

    #: Fires on the GUI thread with the finished message of every run, also
    #: one that another frontend started and the model ignores.
    run_finished = Event()

    def _on_self_test_finished_triggered(self, body):
        self._apply_on_gui_thread(self.finished_class, body, self._finish_run)

    def _finish_run(self, finished):
        self.model.apply_finished(finished)
        self.run_finished = finished
