# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Portable DropBot hub's plugin-lifetime listener: the shared run
signals, plus the calibration-save and board-diagnostics replies."""

# Enthought library imports.
from traits.api import Instance, Str, Type

# Microdrop package imports.
from self_test_hub.message_handlers.hub_message_handler import (
    BaseSelfTestsMessageHandler,
)

# Local imports.
from ..consts import (
    SELF_TEST_LISTENER,
    SelfTestCalibrationSaved,
    SelfTestDiagInfo,
    SelfTestFinished,
    SelfTestPreflight,
)
from ..models.self_tests_model import SelfTestHubModel


class SelfTestsMessageHandler(BaseSelfTestsMessageHandler):
    """Feeds the self-test signals to the plugin's SelfTestHubModel."""

    model = Instance(SelfTestHubModel)

    name = Str(SELF_TEST_LISTENER)

    #: Carries the tray, pads and test board, and the unsaved parts.
    preflight_class = Type(SelfTestPreflight)

    #: Carries the unsaved parts.
    finished_class = Type(SelfTestFinished)

    def _on_self_test_calibration_saved_triggered(self, body):
        self._apply_on_gui_thread(
            SelfTestCalibrationSaved, body, self.model.apply_calibration_saved
        )

    def _on_self_test_diag_info_updated_triggered(self, body):
        self._apply_on_gui_thread(SelfTestDiagInfo, body, self.model.apply_diag_info)
