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
from unittest.mock import patch

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import YES
from pluggable_protocol_tree.builtins.message_prompt_column import (
    EndMsgPromptColumnHandler,
    MsgPromptColumnHandler,
    make_end_message_prompt_column,
    make_message_prompt_column,
)
from pluggable_protocol_tree.execution.events import PauseEvent
from pluggable_protocol_tree.execution.executor import ProtocolExecutor
from pluggable_protocol_tree.execution.step_context import ProtocolContext
from pluggable_protocol_tree.models.column import (
    BaseColumnHandler,
    BaseColumnModel,
    Column,
)
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.views.columns.readonly_label import (
    ReadOnlyLabelColumnView,
)


class _FakeCtx:
    """Minimal ctx exposing only what on_pre_step reads: ``protocol`` and
    ``wait``. Records the events passed to wait() so a no-op can be asserted
    by ``waited is None``."""

    def __init__(self, protocol):
        self.protocol = protocol
        self.waited = None

    def wait(self, events, timeout=float("inf")):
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
    assert col.model.col_name == "Start Message"
    assert isinstance(col.handler, MsgPromptColumnHandler)
    # The handler's reusable dialog event is created in traits_init.
    assert isinstance(col.handler._wait_for_dialog_event, threading.Event)


def test_end_factory_wires_model_view_handler():
    col = make_end_message_prompt_column()
    assert col.model.col_id == "end_message_prompt"
    assert col.model.col_name == "End Message"
    assert isinstance(col.handler, EndMsgPromptColumnHandler)
    assert isinstance(col.handler._wait_for_dialog_event, threading.Event)


def test_end_empty_message_is_a_noop():
    handler = EndMsgPromptColumnHandler()
    proto = _make_proto()
    ctx = _FakeCtx(proto)
    row = types.SimpleNamespace(end_message_prompt="")

    handler.on_post_step(row, ctx)

    assert ctx.waited is None
    assert proto.pause_event.is_set() is False


def test_end_skips_prompt_when_already_stopped():
    handler = EndMsgPromptColumnHandler()
    proto = _make_proto()
    proto.stop_event.set()
    ctx = _FakeCtx(proto)
    row = types.SimpleNamespace(end_message_prompt="Inspect droplet")

    handler.on_post_step(row, ctx)

    assert ctx.waited is None


def test_end_handler_is_noop_on_pre_step():
    handler = EndMsgPromptColumnHandler()
    proto = _make_proto()
    ctx = _FakeCtx(proto)
    row = types.SimpleNamespace(message_prompt="Start", end_message_prompt="End")

    with patch(
        "pluggable_protocol_tree.builtins.message_prompt_column.confirm",
        return_value=YES,
    ) as mock_confirm:
        handler.on_pre_step(row, ctx)

    assert ctx.waited is None
    mock_confirm.assert_not_called()


def test_executor_runs_start_and_end_messages_around_step():
    events = []

    class _StepRecorder(BaseColumnHandler):
        def on_step(self, row, ctx):
            events.append("step")

    start_col = make_message_prompt_column()
    end_col = make_end_message_prompt_column()
    rec_col = Column(
        model=BaseColumnModel(col_id="rec", col_name="Rec", default_value=""),
        handler=_StepRecorder(),
        view=ReadOnlyLabelColumnView(),
    )

    rm = RowManager(columns=[start_col, end_col, rec_col])
    rm.add_step(
        values={
            "message_prompt": "Before step",
            "end_message_prompt": "After step",
        }
    )

    def _fake_confirm(*args, message="", **kwargs):
        events.append(("prompt", message))
        return YES

    executor = ProtocolExecutor(row_manager=rm)
    with (
        patch(
            "pluggable_protocol_tree.builtins.message_prompt_column.GUI.invoke_later",
            side_effect=lambda fn: fn(),
        ),
        patch(
            "pluggable_protocol_tree.builtins.message_prompt_column.confirm",
            side_effect=_fake_confirm,
        ),
    ):
        executor.run()

    assert events == [
        ("prompt", "Before step"),
        "step",
        ("prompt", "After step"),
    ]
