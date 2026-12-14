# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for CancelHandle and run_with_cancellable_wait."""

# Standard library imports.
import threading

# Enthought library imports.
from pyface.qt.QtCore import Qt

# Microdrop utils imports.
from microdrop_utils import threaded_progress


def test_cancel_handle_runs_callbacks_once_and_immediately_if_late():
    handle = threaded_progress.CancelHandle()
    ran = []

    handle.add_callback(lambda: ran.append("early"))
    handle.cancel()
    handle.cancel()
    handle.add_callback(lambda: ran.append("late"))

    assert handle.cancelled
    assert ran == ["early", "late"]


def test_cancellable_wait_has_no_stay_on_top_and_cancels_on_reject(monkeypatch):
    created = {}
    callbacks = []

    class FakeSignal:
        def __init__(self):
            self._slots = []

        def connect(self, slot):
            self._slots.append(slot)

        def emit(self):
            for slot in list(self._slots):
                slot()

    class FakeControl:
        def __init__(self):
            self.rejected = FakeSignal()
            self.flags = []
            self.modality = None

        def setWindowFlag(self, flag, on):
            self.flags.append((flag, on))

        def setWindowModality(self, modality):
            self.modality = modality

        def show(self):
            pass

        def raise_(self):
            pass

        def activateWindow(self):
            pass

    class FakeProgressDialog:
        def __init__(self, *, title, message, can_cancel):
            self.can_cancel = can_cancel
            self.control = FakeControl()
            self.closed = False
            created["dialog"] = self

        def open(self):
            pass

        def change_message(self, message):
            pass

        def close(self):
            self.closed = True

    monkeypatch.setattr(threaded_progress, "ProgressDialog", FakeProgressDialog)
    monkeypatch.setattr(
        threaded_progress.GUI,
        "invoke_later",
        lambda fn, *args: callbacks.append((fn, args)),
    )

    started = threading.Event()
    done = threading.Event()
    cancelled_in_work = []
    outcomes = []

    def work(handle):
        handle.add_callback(lambda: (cancelled_in_work.append(True), done.set()))
        started.set()
        done.wait(timeout=2)

        raise RuntimeError("terminated")

    handle = threaded_progress.run_with_cancellable_wait(
        work,
        title="Signing in",
        message="Finish in browser…",
        on_success=lambda r: outcomes.append(("ok", r)),
        on_error=lambda e: outcomes.append(("err", e)),
    )

    assert started.wait(timeout=2)
    dialog = created["dialog"]
    assert dialog.can_cancel is True
    assert all(flag != Qt.WindowStaysOnTopHint for flag, _ in dialog.control.flags)

    dialog.control.rejected.emit()
    assert handle.cancelled
    assert cancelled_in_work == [True]

    # Wait briefly for worker thread to queue _finish.
    deadline = threading.Event()
    for _ in range(50):
        if callbacks:
            break
        deadline.wait(0.02)

    assert callbacks
    for fn, args in callbacks:
        fn(*args)

    assert dialog.closed
    assert outcomes == []


def test_cancellable_wait_delivers_late_success_quietly_on_gui_thread(monkeypatch):
    created = {}
    callbacks = []

    class FakeSignal:
        def __init__(self):
            self._slots = []

        def connect(self, slot):
            self._slots.append(slot)

        def emit(self):
            for slot in list(self._slots):
                slot()

    class FakeControl:
        def __init__(self):
            self.rejected = FakeSignal()

        def setWindowModality(self, modality):
            pass

        def show(self):
            pass

        def raise_(self):
            pass

        def activateWindow(self):
            pass

    class FakeProgressDialog:
        def __init__(self, *, title, message, can_cancel):
            self.control = FakeControl()
            self.closed = False
            created["dialog"] = self

        def open(self):
            pass

        def change_message(self, message):
            pass

        def close(self):
            self.closed = True

    monkeypatch.setattr(threaded_progress, "ProgressDialog", FakeProgressDialog)
    monkeypatch.setattr(
        threaded_progress.GUI,
        "invoke_later",
        lambda fn, *args: callbacks.append((fn, args)),
    )

    started = threading.Event()
    release = threading.Event()
    outcomes = []

    def work(handle):
        handle.add_callback(release.set)
        started.set()
        release.wait(timeout=2)

        return "signed-in"

    threaded_progress.run_with_cancellable_wait(
        work,
        on_success=lambda r: outcomes.append(("ok", r)),
        on_error=lambda e: outcomes.append(("err", e)),
        on_late_success=lambda r: outcomes.append(("late", r)),
    )

    assert started.wait(timeout=2)
    created["dialog"].control.rejected.emit()

    deadline = threading.Event()

    for _ in range(50):
        if callbacks:
            break
        deadline.wait(0.02)

    assert callbacks

    for fn, args in callbacks:
        fn(*args)

    assert outcomes == [("late", "signed-in")]
