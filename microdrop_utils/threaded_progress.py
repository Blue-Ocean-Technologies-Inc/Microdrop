# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Run a slow blocking callable on a worker thread behind a modal, indeterminate
"please wait" dialog, marshalling the result back to the GUI thread.

Qt is allowed here (this is a UI helper, not a model). The worker callable must
NOT touch Qt or Traits models — only the on_success/on_error callbacks (which run
on the GUI thread) may."""

# Standard library imports.
import threading

# Enthought library imports.
from pyface.api import GUI, ProgressDialog
from pyface.qt.QtCore import Qt

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class CancelHandle:
    """Thread-safe cancellation flag that runs registered cleanup callbacks
    (such as terminating a subprocess) the moment cancellation is requested."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = False
        self._callbacks = []

    @property
    def cancelled(self):
        with self._lock:
            return self._cancelled

    def add_callback(self, callback):
        """Run ``callback`` on cancel, or immediately if already cancelled."""
        with self._lock:
            if not self._cancelled:
                self._callbacks.append(callback)

                return

        callback()

    def cancel(self):
        """Mark cancelled and invoke every registered callback once."""
        with self._lock:
            if self._cancelled:
                return

            self._cancelled = True
            callbacks = list(self._callbacks)
            self._callbacks.clear()

        for callback in callbacks:
            try:
                callback()
            except Exception:
                logger.exception("cancel callback failed")


def run_with_wait(
    work,
    *,
    title="Please wait",
    message="Working…",
    on_success=None,
    on_error=None,
):
    """Show an indeterminate ProgressDialog, run ``work()`` on a worker thread,
    then (on the GUI thread) close the dialog and call ``on_success(result)`` or
    ``on_error(exc)``. Non-cancellable."""
    dialog = ProgressDialog(title=title, message=message, can_cancel=False)
    dialog.open()
    dialog.change_message(message)

    # Raise the dialog to the front so it isn't hidden behind the app window
    # (it has no parent, so Qt won't stack it above the main window for us),
    # and make it application-modal so the rest of the UI is blocked while the
    # worker runs. The event loop keeps running, so the worker callback and the
    # dialog still update — only user input to other windows is blocked.
    control = dialog.control

    if control is not None:
        control.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        control.setWindowModality(Qt.ApplicationModal)
        control.show()
        control.raise_()
        control.activateWindow()

    def _finish(success, payload):
        try:
            dialog.close()
        except Exception:
            # Dialog may already have been closed with the parent window.
            pass

        if success:
            if on_success is not None:
                on_success(payload)
        else:
            logger.exception("threaded work failed", exc_info=payload)

            if on_error is not None:
                on_error(payload)

    def _worker():
        try:
            result = work()
        except Exception as e:
            GUI.invoke_later(_finish, False, e)
        else:
            GUI.invoke_later(_finish, True, result)

    threading.Thread(target=_worker, daemon=True).start()


def run_with_cancellable_wait(
    work,
    *,
    title="Please wait",
    message="Working…",
    on_success=None,
    on_error=None,
    on_cancel=None,
    on_late_success=None,
):
    """Show a cancellable ProgressDialog (without stay-on-top so external
    windows such as a browser can sit in front), run ``work(cancel_handle)`` on
    a worker thread, and marshal the result to the GUI thread.

    Clicking Cancel (or closing the dialog) calls ``cancel_handle.cancel()``
    and suppresses ``on_success`` / ``on_error`` when the worker exits. If
    ``on_late_success`` is given and the worker still succeeded after a cancel,
    it is called quietly on the GUI thread with the result; late failures are
    always discarded.
    """
    handle = CancelHandle()
    dialog = ProgressDialog(title=title, message=message, can_cancel=True)
    dialog.open()
    dialog.change_message(message)

    finished = False

    def _on_rejected():
        if finished:
            return

        handle.cancel()

        if on_cancel is not None:
            on_cancel()

    control = dialog.control

    if control is not None:
        control.setWindowModality(Qt.ApplicationModal)
        control.rejected.connect(_on_rejected)
        control.show()
        control.raise_()
        control.activateWindow()

    def _finish(success, payload):
        nonlocal finished
        finished = True

        try:
            dialog.close()
        except Exception:
            # Dialog may already have been closed by cancel or window close.
            pass

        if handle.cancelled:
            if success and on_late_success is not None:
                on_late_success(payload)

            return

        if success:
            if on_success is not None:
                on_success(payload)
        else:
            logger.exception("threaded work failed", exc_info=payload)

            if on_error is not None:
                on_error(payload)

    def _worker():
        try:
            result = work(handle)
        except Exception as e:
            GUI.invoke_later(_finish, False, e)
        else:
            GUI.invoke_later(_finish, True, result)

    threading.Thread(target=_worker, daemon=True).start()

    return handle
