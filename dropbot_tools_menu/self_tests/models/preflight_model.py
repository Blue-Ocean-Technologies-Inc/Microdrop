# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The pre-run check of the DropBot: the state of the latest preflight reply,
the operator's word on the test board, and whether the run may start."""

# Enthought library imports.
from traits.api import Bool, Property, Str, Union

# Microdrop package imports.
from dropbot_controller.consts import (
    SELF_TEST_BOARD_TESTS,
    SELF_TEST_DISCONNECTED_ERROR,
)
from self_test_hub.models.preflight_model import BasePreflightModel


class DropbotPreflightModel(BasePreflightModel):
    """Qt-free pre-flight state. The DropBot cannot tell the test board from
    a chip, so a test that measures the board starts on the operator's word."""

    #: How the backend's refusal starts while disconnected.
    disconnected_error = SELF_TEST_DISCONNECTED_ERROR

    #: The latest reply's chip reading; None = not known.
    chip_inserted = Union(None, Bool)

    #: The latest reply's realtime mode; a run is refused while it is on.
    realtime_mode = Bool(False)

    #: A test of the pending run measures the test board.
    test_board_required = Bool(False)

    #: The operator confirmed the test board is inserted, for this run only.
    test_board_acknowledged = Bool(False)

    chip_text = Property(Str, observe="chip_inserted")

    can_start = Property(
        Bool,
        observe="board_connected, realtime_mode, test_board_required, "
        "test_board_acknowledged",
    )

    #: What Start is waiting for.
    start_hint = Property(
        Str,
        observe="board_connected, error, realtime_mode, test_board_required, "
        "test_board_acknowledged",
    )

    def reset_for_run(self, rows, run_all):
        """Begin a pre-flight check for the tests of ``rows``. The polling
        starts afresh, even if the last reply said disconnected."""
        super().reset_for_run(rows, run_all)

        self.test_board_acknowledged = False
        self.test_board_required = any(
            row.name in SELF_TEST_BOARD_TESTS for row in rows
        )
        self.board_connected = True
        self.error = ""

    def run_request_fields(self):
        return {"test_board_acknowledged": self.test_board_acknowledged}

    def _take_device_state(self, reply):
        """Take the state of a DropbotSelfTestPreflight reply."""
        self.chip_inserted = reply.chip_inserted
        self.realtime_mode = reply.realtime_mode

    def _get_chip_text(self):
        return {None: "not known", True: "inserted", False: "not inserted"}[
            self.chip_inserted
        ]

    def _get_can_start(self):
        return (
            self.board_connected
            and not self.realtime_mode
            and (self.test_board_acknowledged or not self.test_board_required)
        )

    def _get_start_hint(self):
        if not self.board_connected:
            return f"{self.disconnected_error}: connect it, then Refresh"

        if self.error:
            return f"DropBot state not read: {self.error}"

        if self.realtime_mode:
            return "Turn realtime mode off to start"

        if self.test_board_required and not self.test_board_acknowledged:
            return "Insert the test board and tick the box to start"

        return "Ready"
