# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The DropBot hub's state: the shared run tracking, and the shorted channels
the tests found."""

# Enthought library imports.
from traits.api import Bool, Button, Instance, Int, List, Property, Str

# Microdrop package imports.
from self_test_hub.models.hub_model import BaseSelfTestHubModel

# Local imports.
from .consts import SHORTS_RESULT_KEY, SHORTS_RESULT_TESTS
from .preflight_model import DropbotPreflightModel
from .self_test_provider import DropbotSelfTestProvider


class DropbotSelfTestHubModel(BaseSelfTestHubModel):
    """The hub state with what only the DropBot has: shorted channels that
    can be disabled. They are kept across runs until a test looks again or
    the DropBot disconnects."""

    #: The pre-run checklist, with the chip, realtime mode and test board.
    preflight = Instance(DropbotPreflightModel, ())

    #: The summary while an acknowledged run is stopping.
    stopping_text = "Stopping: the running test finishes first"

    #: What the restore did, when the finished message does not say.
    default_restore_note = "DropBot settings restored"

    disable_shorts_button = Button("Disable shorted channels")

    #: Opens the steps of inserting the test board.
    test_board_steps_button = Button()

    #: The shorted channels of the last result that lists them.
    shorted_channels = List(Int)

    #: A result has listed the shorted channels, be it none.
    shorts_tested = Bool(False)

    shorts_text = Property(Str, observe="shorted_channels.items, shorts_tested")

    can_disable_shorts = Property(Bool, observe="shorted_channels.items, running")

    def _provider_default(self):
        return DropbotSelfTestProvider()

    def _get_shorts_text(self):
        if not self.shorts_tested:
            return "Not tested yet"

        return ", ".join(str(ch) for ch in self.shorted_channels) or "None found"

    def _get_can_disable_shorts(self):
        return bool(self.shorted_channels) and not self.running

    def forget_shorts(self):
        """Drop the shorts found: the next DropBot may be another one."""
        self.shorted_channels = []
        self.shorts_tested = False

    def apply_result(self, result):
        """Keep a SelfTestResult of the tracked run, and the shorts it
        lists."""
        super().apply_result(result)

        if not self.run_id or result.run_id != self.run_id or result.error:
            return

        shorts = result.result.get(SHORTS_RESULT_KEY)

        if result.name in SHORTS_RESULT_TESTS and shorts is not None:
            self.shorted_channels = shorts
            self.shorts_tested = True
