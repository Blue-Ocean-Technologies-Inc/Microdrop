# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The pre-run check: the tests waiting to run, and whether the latest
preflight reply came from a connected board."""

# Enthought library imports.
from traits.api import Bool, Button, Event, HasTraits, Str

# Local imports.
from ..consts import PREFLIGHT_BOARD_BUSY_ERROR


class BasePreflightModel(HasTraits):
    """Qt-free pre-flight state. A device adds its board state, taken from
    each reply in ``_take_device_state``."""

    #: The backend's refusal reason while disconnected; a reply whose error
    #: starts with it pauses the polling. Empty never matches.
    disconnected_error = Str()

    #: The tests the pending run will do, for the intro line.
    tests_text = Str()

    #: The reply's refusal or read failure.
    error = Str()

    #: False once a reply said the board is disconnected; polling pauses
    #: until a reply (Refresh, or reopening the panel) says otherwise.
    board_connected = Bool(True)

    #: Fires on every reply, busy ones included, so a poll can follow it.
    replied = Event()

    #: Start is allowed. A device with conditions overrides it with a
    #: Property.
    can_start = Bool(True)

    #: What Start is waiting for.
    start_hint = Str()

    refresh_button = Button("Refresh")
    start_button = Button("Start")
    cancel_button = Button("Cancel")

    def reset_for_run(self, rows, run_all):
        """Begin a pre-flight check for the tests of ``rows``. ``run_all``
        marks a Run all; it is for subclasses, whose device may treat one
        differently, and unused here."""
        titles = ", ".join(row.title for row in rows)
        self.tests_text = f"Run {len(rows)} test(s): {titles}."

    def run_request_fields(self):
        """The fields the operator's pre-flight choices add to the device's
        run request; none by default."""
        return {}

    def apply_reply(self, reply):
        """Take the board state of a preflight reply. A busy board is a
        passing state, not news: its reply keeps the last checklist."""
        self.replied = True

        if reply.error.startswith(PREFLIGHT_BOARD_BUSY_ERROR):
            return

        disconnected = bool(self.disconnected_error) and reply.error.startswith(
            self.disconnected_error
        )

        self.board_connected = not disconnected
        self._take_device_state(reply)
        self.error = reply.error

    def _take_device_state(self, reply):
        """Take the device's own fields of a reply; none by default."""
