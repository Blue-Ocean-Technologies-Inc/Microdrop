# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the message-prompt column handler's guard logic.

These cover the two paths that don't touch Qt — the empty-message no-op
and the already-stopped skip — so they run headless without a running
event loop. The dialog path itself (QTimer.singleShot -> information()
-> event set -> ctx.wait returns) needs a Qt application and is exercised
by the StepContext.wait tests in test_step_context.py plus manual/demo
runs of run_widget.py.
"""

# Standard library imports.
import threading
import types

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
from pluggable_protocol_tree.builtins.message_prompt_column import (
    MsgPromptColumnHandler,
    make_message_prompt_column,
)
from pluggable_protocol_tree.consts import (
    MESSAGE_AFTER_GROUP,
    MESSAGE_AFTER_STEP,
    MESSAGE_BEFORE_GROUP,
    MESSAGE_BEFORE_STEP,
)
from pluggable_protocol_tree.execution.events import PauseEvent
from pluggable_protocol_tree.execution.exceptions import AbortError
from pluggable_protocol_tree.execution.step_context import ProtocolContext
from pluggable_protocol_tree.services.preferences import ProtocolPreferences


class _FakeCtx:
    """Minimal ctx exposing only what on_pre_step reads: ``protocol`` and
    ``wait``. Records the events passed to wait() so a no-op can be asserted
    by ``waited is None``."""

    def __init__(self, protocol):
        self.protocol = protocol
        self.waited = None

    def wait(self, events, timeout=float("inf"), prompt=""):
        self.waited = events


def _make_proto() -> ProtocolContext:
    return ProtocolContext(
        columns=[],
        stop_event=threading.Event(),
        pause_event=PauseEvent(),
    )


def test_empty_message_is_a_noop():
    handler = MsgPromptColumnHandler()
    proto = _make_proto()
    ctx = _FakeCtx(proto)
    row = types.SimpleNamespace(message_prompt="")

    handler.on_pre_step(row, ctx)

    # No dialog, no wait, no pause.
    assert ctx.waited is None
    assert proto.pause_event.is_set() is False


def test_skips_prompt_when_already_stopped():
    """A stopped protocol skips the prompt entirely (logged warning) —
    on_pre_step returns without showing a dialog or parking the worker;
    the executor's own stop handling aborts the run."""
    handler = MsgPromptColumnHandler()
    proto = _make_proto()
    proto.stop_event.set()
    ctx = _FakeCtx(proto)
    row = types.SimpleNamespace(message_prompt="Load 100uL")

    handler.on_pre_step(row, ctx)

    # No dialog, no wait — the guard returned before the prompt path.
    assert ctx.waited is None


def test_factory_wires_model_view_handler():
    col = make_message_prompt_column()
    assert col.model.col_id == "message_prompt"
    assert isinstance(col.handler, MsgPromptColumnHandler)
    # The handler's reusable dialog event is created in traits_init.
    assert isinstance(col.handler._wait_for_dialog_event, threading.Event)


@pytest.fixture
def prompting_handler(monkeypatch):
    """A handler on its own preferences, and the titles of the dialogs it
    shows, each answered Continue."""
    titles = []

    def _confirm(parent, **kwargs):
        titles.append(kwargs["title"])

        return module.YES

    from pluggable_protocol_tree.builtins import message_prompt_column as module

    monkeypatch.setattr(module, "confirm", _confirm)
    handler = MsgPromptColumnHandler(
        preferences=ProtocolPreferences(preferences=Preferences())
    )

    return handler, titles


def _run_every_hook(handler, protocol):
    row = types.SimpleNamespace(
        message_prompt="Load 100uL", name="Wash", dotted_path=lambda: "2"
    )
    step_ctx = _FakeCtx(protocol)

    handler.on_group_start(row, protocol)
    handler.on_pre_step(row, step_ctx)
    handler.on_post_step(row, step_ctx)
    handler.on_group_end(row, protocol)


@pytest.mark.parametrize(
    "step_timing, group_timing, expected",
    [
        (
            MESSAGE_BEFORE_STEP,
            MESSAGE_BEFORE_GROUP,
            ["Before Group 2: Wash", "Before Step 2: Wash"],
        ),
        (
            MESSAGE_AFTER_STEP,
            MESSAGE_AFTER_GROUP,
            ["After Step 2: Wash", "After Group 2: Wash"],
        ),
    ],
)
def test_preferences_choose_the_hook(
    prompting_handler, step_timing, group_timing, expected
):
    handler, titles = prompting_handler
    handler.preferences.step_message_timing = step_timing
    handler.preferences.group_message_timing = group_timing

    _run_every_hook(handler, _make_proto())

    assert titles == expected


def test_after_step_message_skipped_when_a_seek_left_the_step(prompting_handler):
    handler, titles = prompting_handler
    handler.preferences.step_message_timing = MESSAGE_AFTER_STEP
    protocol = _make_proto()
    protocol.cursor.request_seek((3,), 0)

    _run_every_hook(handler, protocol)

    assert "After Step 2: Wash" not in titles


@pytest.mark.parametrize("stopped", [False, True])
def test_the_dialog_closes_when_the_run_goes_on_without_it(qapp, monkeypatch, stopped):
    """Resumed or stopped from a joined computer, with the real dialog open."""
    from pyface.qt import QtCore

    from microdrop_application.dialogs.base_message_dialog import BaseMessageDialog
    from pluggable_protocol_tree.builtins import message_prompt_column as module

    queued = []
    monkeypatch.setattr(
        module, "GUI", types.SimpleNamespace(invoke_later=queued.append)
    )
    opened = []
    monkeypatch.setattr(
        BaseMessageDialog,
        "exec",
        lambda dialog: opened.append(dialog) or _exec_running(dialog, queued),
    )
    proto = _make_proto()
    proto.signals = types.SimpleNamespace()
    ctx = types.SimpleNamespace(protocol=proto, wait=lambda events, prompt: None)

    if stopped:

        def _abort(events, prompt):
            raise AbortError("stopped")

        ctx.wait = _abort

    row = types.SimpleNamespace(
        message_prompt="Load 100uL", name="Wash", dotted_path=lambda: "2"
    )
    handler = MsgPromptColumnHandler(
        preferences=ProtocolPreferences(preferences=Preferences())
    )

    if stopped:
        with pytest.raises(AbortError):
            handler.on_pre_step(row, ctx)
    else:
        handler.on_pre_step(row, ctx)

    # A dialog left open would block here: give up on it instead.
    QtCore.QTimer.singleShot(5000, lambda: [dialog.done(-99) for dialog in opened])
    queued.pop(0)()

    assert opened[0].result() == BaseMessageDialog.RESULT_CANCEL


def _exec_running(dialog, queued):
    """``dialog.exec()`` whose event loop runs the ``queued`` callables."""
    from pyface.qt import QtCore, QtWidgets

    for call in queued:
        QtCore.QTimer.singleShot(0, call)

    return QtWidgets.QDialog.exec(dialog)


@pytest.mark.parametrize("stays_paused", [True, False])
def test_stay_paused_ends_the_operator_wait(monkeypatch, stays_paused):
    """Answered "Stay Paused", the run is in an ordinary pause while it waits."""
    from pluggable_protocol_tree.builtins import message_prompt_column as module

    queued, finished_in_wait = [], []
    monkeypatch.setattr(
        module, "GUI", types.SimpleNamespace(invoke_later=queued.append)
    )
    monkeypatch.setattr(
        module, "confirm", lambda parent, **kwargs: None if stays_paused else module.YES
    )
    proto = _make_proto()
    proto.signals = types.SimpleNamespace(operator_wait_finished=None)

    def _wait(events, prompt):
        queued.pop(0)()
        finished_in_wait.append(proto.signals.operator_wait_finished == prompt)

    ctx = types.SimpleNamespace(protocol=proto, wait=_wait)
    row = types.SimpleNamespace(
        message_prompt="Load 100uL", name="Wash", dotted_path=lambda: "2"
    )
    handler = MsgPromptColumnHandler(
        preferences=ProtocolPreferences(preferences=Preferences())
    )

    handler.on_pre_step(row, ctx)

    assert finished_in_wait == [stays_paused]
