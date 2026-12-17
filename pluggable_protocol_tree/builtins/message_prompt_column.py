# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Per-step user message-prompt columns (Start Message and End Message).

Each column stores a free-text message on each row (Str trait). When a step
carries a non-empty message, the handler pauses the protocol — at the *start*
of that step (``on_pre_step`` for ``Start Message``) or at the *end*
(``on_post_step`` for ``End Message``) — and shows a modal confirm dialog with
the message and two choices, "Continue" and "Stay Paused". The protocol stays
paused — its step/phase timers frozen via ``protocol_paused`` — until the
operator picks Continue, then resumes. Choosing Stay Paused (or dismissing the
dialog) leaves the step parked; from there the run can only be cleared with
the toolbar Stop. An empty message is a no-op, so the columns are free on
steps that don't need an operator gate.

``Start Message`` (``col_id="message_prompt"``) mirrors the legacy
``user_prompt_plugin`` "message" step setting: a manual checkpoint the
operator must clear before the run continues (e.g. "Load 100uL", "Place chip",
"Inspect droplet"). ``End Message`` (``col_id="end_message_prompt"``) provides
the same checkpoint after ``on_step`` completes, allowing a step to prompt at
start, end, or both.

Threading: the handler runs on the executor's worker thread, but Qt
dialogs must be created on the GUI thread. The confirm() call is therefore
marshaled onto the GUI thread with ``GUI.invoke_later`` (pyface posts it to
the toolkit event loop), while the worker thread blocks in ``ctx.wait`` on
a ``threading.Event`` the dialog callback sets. Priority is the default
(50); ordering relative to other pre/post hooks doesn't matter because
the prompt gates the step boundary.
"""

# Standard library imports.
import threading

# Enthought library imports.
from pyface.api import GUI
from traits.api import Str

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import YES, confirm
from pluggable_protocol_tree.models.column import (
    BaseColumnHandler,
    BaseColumnModel,
    Column,
)
from pluggable_protocol_tree.views.columns.string_edit import StringEditColumnView

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class MsgPromptColumnModel(BaseColumnModel):
    """Free-text message shown to the operator when the step starts.

    Empty string (the default) means "no prompt" — the handler skips the
    pause entirely.
    """

    def trait_for_row(self):
        return Str()


class MsgPromptColumnHandler(BaseColumnHandler):
    """Pauses the protocol and prompts the operator at step start.

    Holds a single reusable ``_wait_for_dialog_event`` (one handler
    instance is shared across all steps, since execution is serial) that
    the dialog callback sets once the operator acknowledges.
    """

    def traits_init(self):
        # Reused across steps; cleared at the start of every prompting
        # step before the dialog is shown.
        self._wait_for_dialog_event = threading.Event()

    def _show_prompt(self, val, ctx):
        """Block behind an operator-acknowledged dialog when ``val`` is set.

        No-op when ``val`` is empty. Otherwise the worker thread parks until
        the operator picks Continue (resume) or the run is stopped; the
        step/phase timers stay frozen while parked.
        """
        signals = ctx.protocol.signals

        if ctx.protocol.stop_event.is_set():
            logger.warning("Message prompt skipped since protocol stopped")
            return

        if val:
            self._wait_for_dialog_event.clear()

            def _user_prompt():
                # Runs on the GUI thread (see module docstring). The worker
                # thread is parked in ctx.wait below; only "Continue" sets
                # the dialog event and releases it. "Stay Paused" (or any
                # dismissal, which confirm() reports as NO/CANCEL) leaves the
                # step parked until the toolbar Stop trips stop_event.
                usr_choice = confirm(
                    None,
                    message=val,
                    yes_label="Continue",
                    no_label="Stay Paused",
                    title="Message Prompt",
                )

                if usr_choice == YES:
                    logger.info("Message prompt: operator chose Continue; resuming")
                    self._wait_for_dialog_event.set()
                else:
                    logger.info(
                        "Message prompt: operator left the step paused "
                        f"(choice={usr_choice})"
                    )

            # Marshal onto the GUI thread (headless/test runs have no event
            # loop -> run inline, matching ProtocolContext.prompt_gui).
            if signals is None:
                _user_prompt()
            else:
                GUI.invoke_later(_user_prompt)
            # Park the worker thread until the operator acknowledges
            # (event set) or the run is stopped (stop_event).
            ctx.wait(events=[self._wait_for_dialog_event, ctx.protocol.stop_event])

    def on_pre_step(self, row, ctx):
        """Block this step at start behind an operator-acknowledged dialog."""
        self._show_prompt(row.message_prompt, ctx)


class EndMsgPromptColumnHandler(MsgPromptColumnHandler):
    """Pauses the protocol and prompts the operator at step end."""

    def on_pre_step(self, row, ctx):
        pass

    def on_post_step(self, row, ctx):
        """Block this step at end behind an operator-acknowledged dialog."""
        self._show_prompt(row.end_message_prompt, ctx)


def make_message_prompt_column():
    return Column(
        model=MsgPromptColumnModel(
            col_id="message_prompt",
            col_name="Start Message",
            default_value="",
        ),
        handler=MsgPromptColumnHandler(),
        view=StringEditColumnView(),
    )


def make_end_message_prompt_column():
    return Column(
        model=MsgPromptColumnModel(
            col_id="end_message_prompt",
            col_name="End Message",
            default_value="",
        ),
        handler=EndMsgPromptColumnHandler(),
        view=StringEditColumnView(),
    )
