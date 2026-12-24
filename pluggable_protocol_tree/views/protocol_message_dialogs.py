# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The dialogs of the protocol's own messages: the start message's while the
window is locked, and the end message's."""

# Enthought library imports.
from pyface.qt import QtCore
from traits.api import Any, HasTraits

# Microdrop package imports.
from microdrop_application.dialogs.message_dialog_types import InformationDialog
from microdrop_application.dialogs.pyface_wrapper import (
    escape_html_multiline,
    information,
)

#: Longest wait for the hardware to confirm the electrodes are off, s, and
#: how often that is looked at, ms. The window takes no input meanwhile.
ELECTRODE_CLEAR_MAX_WAIT_S = 6
ELECTRODE_CLEAR_POLL_MS = 50

ELECTRODES_UNCONFIRMED_WARNING = (
    "<b>The electrodes could not be confirmed off.</b> Check the DropBot before "
    "touching the chip."
)


class StartMessageDialog(HasTraits):
    """Asks for the start message's OK in a window of its own."""

    _dialog = Any()

    def ask(self, message, on_ok, parent=None):
        """Show ``message`` over ``parent`` unless it is up already; OK calls
        ``on_ok``."""

        if self._dialog is not None:
            return

        self._dialog = InformationDialog(
            parent=parent,
            title="Ready to Start",
            message=escape_html_multiline(message),
            exit=False,
        )
        self._dialog.setWindowModality(QtCore.Qt.WindowModality.NonModal)
        self._dialog.accepted.connect(on_ok)
        self._dialog.rejected.connect(self._show_again)
        self._dialog.show()

    def _show_again(self):
        # Closed without the OK the run is held for. Queued: the dialog is
        # still closing.
        QtCore.QTimer.singleShot(0, self._reopen)

    def _reopen(self):
        if self._dialog is not None:
            self._dialog.show()

    def dismiss(self):
        """Close the dialog, if it is up, without giving the OK."""
        dialog, self._dialog = self._dialog, None

        if dialog is not None:
            dialog.close()
            dialog.deleteLater()


def wait_for_electrode_clear(cleared, timeout_s):
    """Return whether the Event ``cleared`` is set within ``timeout_s``.

    The window keeps painting meanwhile but takes no input, so no run starts
    before the end-of-run dialogs."""
    loop = QtCore.QEventLoop()
    poll = QtCore.QTimer()
    poll.setInterval(ELECTRODE_CLEAR_POLL_MS)
    poll.timeout.connect(lambda: loop.quit() if cleared.is_set() else None)

    if not cleared.is_set():
        timeout_ms = int(min(timeout_s, ELECTRODE_CLEAR_MAX_WAIT_S) * 1000)
        poll.start()
        QtCore.QTimer.singleShot(timeout_ms, loop.quit)
        loop.exec(QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        poll.stop()

    return cleared.is_set()


def show_end_message(message, electrodes_off, parent=None):
    """Show the protocol's end message over ``parent``, with a warning unless
    ``electrodes_off``."""
    text = escape_html_multiline(message)

    if not electrodes_off:
        text = f"{text}<br><br>{ELECTRODES_UNCONFIRMED_WARNING}"

    information(parent=parent, message=text, title="Protocol Finished", cancel=False)
